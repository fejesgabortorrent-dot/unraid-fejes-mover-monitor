# Selective mover profile

The selective mover remains Observer by default. Advanced movement is opt-in and
still requires every existing preflight guard. A profile only describes the
reviewed environment; it does not grant permission to move files.

The optional file is:

`/boot/config/plugins/fejes.mover.monitor/selective-profile.json`

It must be a regular, non-symlink JSON file with this shape:

```json
{
  "version": 1,
  "pool": "cache",
  "share": "Filmek",
  "torrent_container": "binhex-qbittorrentvpn",
  "launcher_script": "Filmek_Mover_Threshold"
}
```

Pool, share, container, and script names are single Unraid names matching
`[A-Za-z0-9][A-Za-z0-9_-]{0,63}`. The mover derives the physical source,
`/mnt/user` canonical path, share configuration, and User Scripts launcher from
these names. Missing, malformed, unreadable, symlinked, or path-traversal
profiles fail closed. If the file is absent, the owner-tested compatibility
profile is used and the UI remains Observer by default.

Before publication, a profile must be reviewed on the target NAS in Observer
mode. The profile is not a replacement for the release gate, live read-back,
or an explicit Advanced-mode acknowledgement.

### Completed downloads on another Unraid 7 host

For a cache pool named `cache`, set the actual share, compatible qBittorrent
container and existing launcher in the local profile. Add `"backup_disk": "disk1"`
with the assigned array data disk chosen by the administrator. Create
`.fejes-mover-backups` directly on that mounted disk, owned by root, mode 0700.
The worker verifies disk assignment, health, mount and private directory before
preparing the rollback archive and again before accepting the authorization.
The existing Advanced mode, share direction, maintenance, launcher, torrent
inventory and verification checks still apply. Other pool names are unsupported.
