#!/usr/bin/env python3
"""Explicit owner opt-in: one backed-up completed-seed unit per worker run.

Completion replaces age and ratio. Existing maintenance, capacity, cooldown,
ownership, locking, inspection and per-file native verification remain required.
The existing scheduler is the only scheduler; this module creates no cron job.
"""
import fcntl
import re
import subprocess
from collections import Counter
import time
import shutil
from cache_hysteresis import evaluate, limits

import completed_seed_pilot as pilot
import selective_recovery as recovery

n = pilot.n


def configured(settings):
    value = settings.get('completed_seed_mode', False)
    if type(value) is not bool:
        raise ValueError('Completed seed mode must be explicitly boolean')
    return value


def sync_cycle(settings):
    usage = shutil.disk_usage(n.POOL_ROOT)
    path = n.BASE / 'completed-cache-cycle.json'
    scope = {k: getattr(n.PROFILE, k) for k in ('pool', 'share', 'torrent_container')}
    state = evaluate(settings, n.read_json(path, {}), usage.total, usage.free, scope)
    n.atomic_json(path, state)
    return state


def run(origin='manual'):
    settings = n.read_json(n.CONFIG, {})
    if not configured(settings):
        return {'state': 'blocked', 'reason': 'completed_seed_mode_not_enabled'}
    evidence_root = pilot.environment()
    limit = min(n.batch_bytes(settings.get('batch_gib', 16)), pilot.LIMIT)
    with open('/var/run/fejes-completed-service.lock', 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {'state': 'deferred', 'reason': 'another_operation_active', 'moved_files': 0}
        if n.PID.exists():
            return {'state': 'blocked', 'reason': 'mover_or_inspection'}
        prior = n.read_json(n.LAST, {})
        if n.needs_inspection(prior):
            event_summary = n.read_json(n.BASE / 'completed-seed-events.json', {})
            run_id = event_summary.get('run_id') if isinstance(event_summary, dict) else None
            if isinstance(run_id, str) and re.fullmatch(r'fejes-completed-seed-pilot-[0-9]+', run_id):
                try:
                    recovery.run('recover_completed_seed', pilot_directory=evidence_root / run_id)
                except (ValueError, OSError, TypeError, KeyError, subprocess.SubprocessError):
                    return {'state': 'blocked', 'reason': 'completed_seed_recovery_unverified'}
                # A later ordinary cycle applies the configured thresholds
                # and independently selects the cache files still eligible.
                return {'state': 'deferred', 'reason': 'completed_seed_inspection_recovered'}
            return {'state': 'blocked', 'reason': 'mover_or_inspection'}
        cycle = sync_cycle(settings)
        if not cycle['active']:
            return {'state': 'deferred', 'reason': 'cache_cycle_inactive', 'cache_cycle': cycle}
        guards = n.guards()
        if any(state != 'pass' for state in guards.values()):
            return {'state': 'deferred', 'reason': 'native_guard_not_passed'}
        # Real first and second observations; no synthetic age or ratio values.
        n.collect(update=True)
        units = [unit for unit in pilot.plan() if unit['bytes'] <= limit]
        if not units:
            return {'state': 'nothing_eligible', 'reason': 'no_bounded_complete_unit'}
        chosen = units[0]
        if prior.get('reason') == 'automatically_verified_inspection_recovery':
            remaining = set(prior['scope_paths']) - {row['source'] for row in prior['verified_files']}
            chosen = next((unit for unit in units if set(unit['paths']) == remaining), chosen)
        prepared = pilot.prepare(chosen['unit_digest'], service_settings=settings, origin=origin)
        # Record cooldown before taking native intent. The host then repeats all
        # guards under the normal mover/integrity/configuration locks.
        n.atomic_json(n.ATTEMPT, int(time.time()))
        result = pilot.run(prepared['authorization'])
        result['cache_cycle'] = sync_cycle(settings)
        return result


def preview(report, update=False):
    """Replace age/ratio eligibility with a fresh read-only completion plan."""
    settings = n.read_json(n.CONFIG, {})
    if not configured(settings):
        return report
    limit = min(n.batch_bytes(settings.get('batch_gib', 16)), pilot.LIMIT)
    units = [unit for unit in pilot.plan() if unit['bytes'] <= limit]
    members = {key: unit for unit in units for key in unit['paths']}
    forecast = report['forecast']
    forecast['completed_seed_mode'] = True
    forecast['completed_seed_limit_bytes'] = limit
    forecast['cache_start_percent'], forecast['cache_stop_percent'] = limits(settings)
    for row in forecast['rows']:
        row.update(age_ready_at=None, ratio_target_met=False, unit_blockers=[], unit_blocker_count=0)
        unit = members.get(n.ROOT + '/' + row['file'])
        if unit:
            row.update(reason='ready', unit_files=unit['files'], unit_bytes=unit['bytes'])
        elif row.get('unit_bytes', 0) > limit and row.get('unit_files', 0) > pilot.MAX_FILES:
            row['reason'] = 'completed_seed_over_both_limits'
        elif row.get('unit_bytes', 0) > limit:
            row['reason'] = 'completed_seed_over_byte_limit'
        elif row.get('unit_files', 0) > pilot.MAX_FILES:
            row['reason'] = 'completed_seed_over_file_limit'
        else:
            row['reason'] = 'completed_seed_unverified'
    report.update(completed_seed_mode=True, candidate_count=len(members),
                  skipped_counts=dict(Counter(row['reason'] for row in forecast['rows'] if row['reason'] != 'ready')))
    if update:
        n.atomic_json(n.FORECAST, forecast)
    return report
