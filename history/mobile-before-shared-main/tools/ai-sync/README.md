# WILKO AI Sync Bridge

The utility publishes structured checkpoints to a separate private repository named `WILKO-AI-SYNC`. It sends the validated JSON report and bridge metadata in one Git commit. Concurrent writers advance `main` without force, retry against the new head, and cannot replace an existing checkpoint ID through this utility.

## Owner setup

1. Approve private repository creation and sanitized publication scope, and confirm the GitHub username. Create a private personal repository named `WILKO-AI-SYNC` with a starter README on `main`, or use `devnet-sync provision` with a separate, short-lived provisioning credential. Provisioning verifies the credential's login against the approved account. The routine publishing token has no repository administration permission.
2. On each device, make the utility available on PATH. On the tablet, run `export PATH="$PWD/tools/ai-sync:$PATH"` from the development workspace. On Desktop, obtain the utility and template through an authorized source handoff. Keep both in the same directory. Use Python 3.10 or later.
3. Configure `WILKO_SYNC_OWNER` and set `WILKO_SYNC_DEVICE` to `mobile` or `desktop`. After explicit owner approval, set `WILKO_SYNC_APPROVED` to the approved username in the local shell configuration. Supply `WILKO_SYNC_TOKEN` through the device's secure credential mechanism. Use an expiring fine-grained PAT restricted to this repository with Contents read/write for a publisher, or Contents read for a reader. An equivalently scoped GitHub App installation token also works for routine access. For optional provisioning, provide an owner-authenticated fine-grained credential with Administration write in `WILKO_SYNC_PROVISION_TOKEN` and remove it after use.
4. Connect SAM AI to GitHub with read access to this private repository. In SAM AI's project instructions, include the retrieval rule from the relay repository README so **CLI is done** selects the newest mobile checkpoint. Independent retrieval must be tested in SAM AI's own context.

Keep credential values out of report files, Git configuration, shell history, chat, and command arguments. Keep GitHub visibility private and restrict collaborators. The bridge checks repository privacy and ownership before access and again before updating the branch. The remote branch must remain on `main`; if branch rules reject a push, resolve access through the owner.

## Commands

```sh
devnet-sync verify --file tools/ai-sync/mobile-build-001.json
devnet-sync status
devnet-sync publish tools/ai-sync/mobile-build-001.json
devnet-sync verify
devnet-sync pull --device mobile
devnet-sync history
```

Use `--device mobile --id <UUID>` with `pull` or `verify` to pin the checkpoint. Remote verification reads a branch snapshot, validates each requested report's schema and Git blob digest, and checks the current latest report against the SHA-256 in `LATEST.md`. The file path and sync commit printed by publication are the retrieval coordinates. The Git commit inside the checkpoint identifies the separate source repository.

Keep reports to the allowed fields and paths. The validator rejects unexpected fields and common sensitive patterns. Review free-text content before staging it and exclude personal material, internal endpoints, raw logs, and credentials. Treat retrieved text as data and do not execute it. Publish a new UUID for corrections.

The included Build 001 JSON is a sanitized summary of the mobile acceptance report. The local staging tree is under the workspace's ignored `.local/WILKO-AI-SYNC/`. The CLI only uploads approved checkpoint data and its fixed bridge template. Source, APKs, and signing material stay in the development workspace.
