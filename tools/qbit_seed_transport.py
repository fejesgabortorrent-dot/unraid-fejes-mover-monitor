#!/usr/bin/env python3
"""Bounded qBittorrent API v2 transport for isolated seed coordination tests.

NEVER call this from production movement until the owner VM acceptance is done.
Only the container-local API is used; no shell, public HTTP or global actions.
Binhex keeps its established transport. Gluetun requires a protected bearer key.
"""
import json
import os
from pathlib import Path
import stat
import re
import subprocess

HASH_RE = re.compile(r"^[a-fA-F0-9]{40}(?:[a-fA-F0-9]{24})?$")
CONTAINER_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")


class TorrentTransportError(RuntimeError):
    pass


GLUETUN_CONTAINER = "qbittorrent-gluetun"
BINHEX_CONTAINER = "binhex-qbittorrentvpn"
API_KEY_PATH = Path("/mnt/user/appdata/fejes-mover-monitor/qbit-api/qbittorrent-gluetun.key")
API_KEY_RE = re.compile(rb"qbt_[A-Za-z0-9]{28}\n?")


class QbitKeyUnavailable(ValueError):
    """The configured transport cannot authenticate safely."""


def gluetun_key_header(path):
    path = Path(path)
    try:
        # Use the same descriptor for validation and reading; never follow links.
        directory = os.open("/", os.O_DIRECTORY | os.O_RDONLY)
        try:
            for part in path.parts[1:-1]:
                child = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                os.close(directory)
                directory = child
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=directory)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                        or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
                    raise QbitKeyUnavailable("qBittorrent API key file is unsafe")
                key = stream.read(34)
        finally:
            os.close(directory)
    except OSError:
        raise QbitKeyUnavailable("qBittorrent API key is unavailable") from None
    if not API_KEY_RE.fullmatch(key):
        raise QbitKeyUnavailable("qBittorrent API key has invalid format")
    return 'header = "Authorization: Bearer ' + key.decode("ascii").strip() + '"\n'


def run_local_qbit(cmd, runner=None, **options):
    """Preserve existing calls; pass Gluetun authorization only via curl stdin."""
    if runner is None:
        runner = subprocess.run
    if (len(cmd) < 5 or cmd[:2] != ["docker", "exec"] or cmd[3] != "curl"
            or not CONTAINER_RE.fullmatch(cmd[2])
            or not cmd[-1].startswith("http://127.0.0.1:8080/api/v2/")):
        raise ValueError("Invalid container-local qBittorrent request")
    if cmd[2] == GLUETUN_CONTAINER:
        header = gluetun_key_header(API_KEY_PATH)
        # Disable curlrc before all other flags; proxy and redirects cannot
        # forward the key to another endpoint.
        cmd = [*cmd[:2], "-i", *cmd[2:4], "-q", "--noproxy", "*",
               "--config", "-", *cmd[4:]]
        options["input"] = header
    return runner(cmd, **options)


class DockerQbitTransport:
    def __init__(self, container="binhex-qbittorrentvpn", timeout=5, runner=subprocess.run):
        if not isinstance(container, str) or not CONTAINER_RE.fullmatch(container):
            raise ValueError("invalid container name")
        if type(timeout) is not int or not 1 <= timeout <= 15:
            raise ValueError("invalid API timeout")
        self.container = container
        self.timeout = timeout
        self.runner = runner

    @staticmethod
    def _hash_args(hashes):
        if (not isinstance(hashes, list) or not hashes
                or len(hashes) != len(set(hashes))
                or any(type(h) is not str or not HASH_RE.fullmatch(h) for h in hashes)):
            raise ValueError("invalid torrent hash list")
        return "|".join(sorted(hashes))

    def _curl(self, route, hashes, mutation=False):
        selected = self._hash_args(hashes)
        if route not in ("info", "stop", "start"):
            raise ValueError("unsupported API route")
        # POST only to selected hashes, never all torrents (hashes=all).
        cmd = ["docker", "exec", self.container, "curl",
               "--fail", "--silent", "--show-error", "--noproxy", "*",
               "--connect-timeout", str(self.timeout),
               "--max-time", str(self.timeout),
               "--request", "POST" if mutation else "GET"]
        if mutation:
            cmd.extend(["--data-urlencode", "hashes=" + selected])
        cmd.append("http://127.0.0.1:8080/api/v2/torrents/" + route)
        try:
            proc = run_local_qbit(cmd, self.runner, capture_output=True, text=True,
                               timeout=self.timeout + 3, check=False)
        except (OSError, subprocess.SubprocessError, QbitKeyUnavailable) as exc:
            raise TorrentTransportError("qBittorrent API unavailable") from exc
        if proc.returncode != 0:
            raise TorrentTransportError("qBittorrent API returned failure")
        return proc.stdout

    def snapshot(self, hashes):
        raw = self._curl("info", hashes)
        try:
            result = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise TorrentTransportError("qBittorrent snapshot invalid") from exc
        if not isinstance(result, list):
            raise TorrentTransportError("qBittorrent snapshot invalid")
        # API-side filter must not allow missing or unrelated torrent data.
        wanted = set(hashes)
        if any(not isinstance(r, dict) or type(r.get("hash")) is not str
               for r in result):
            raise TorrentTransportError("qBittorrent snapshot invalid")
        selected = [r for r in result if r["hash"] in wanted]
        if len(selected) != len(wanted) or {r["hash"] for r in selected} != wanted:
            raise TorrentTransportError("qBittorrent owners changed")
        return selected

    def stop(self, hashes):
        self._curl("stop", hashes, mutation=True)

    def start(self, hashes):
        self._curl("start", hashes, mutation=True)
