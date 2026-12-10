# DEV-NET Copilot instructions

## Multi-agent coordination & repository synchronization

- **Muse** is the primary local coding agent, coordinating with **Google
  Antigravity** and **GitHub Copilot CLI** within WILKO's authorized scope.
- This is a **Public** repository under `@wedreampossible` using its HTTPS
  GitHub remote with authentication managed by `gh`. Maintain strict
  zero-secret, zero-credential hygiene (never commit tokens, keys, `.env`
  files, operator credentials, raw logs, backups, or captured network data).
- Preserve this checkout's branch workflow: work on `main`.
- Muse (`muse-bin-1.4.28-R10562.1`) runs alongside `devman-drive-backup.service`
  with `rclone` against Google Drive from `~/DEV-MAN`. Do not create transient
  temporary files inside tracked directories, and do not run overlapping Git
  index operations in `~/DEV-MAN` while an `rclone` copy or check cycle is
  active.
