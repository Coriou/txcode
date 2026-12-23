# Updating Tx Code

## Tx Code updates are manual

This fork currently supports manual updates only. **Settings → Environments**
shows the installed server version and manual update guidance. Unsupported server
updates are excluded from **Update everything**; provider updates remain available.
Older environments whose distribution is unknown also need manual guidance from
their maintainer. Protocol incompatibility notices still require updating the
side named in the notice.

On macOS, install fork nightlies from the [fork releases](https://github.com/Coriou/txcode/releases)
with your local copy of the [manual updater](https://github.com/Coriou/txcode/blob/main/scripts/fork/update-txcode-macos.sh).
Finish active work on the desktop and its remote clients, then run it from
Terminal with no arguments. It shows the installed and available versions, the
download size and the backup size, and asks once. It then downloads with a
progress bar, verifies the checksum and the app's identity, quits Tx Code,
backs up your app data, installs the new app, and reopens it. If you are already
on the newest build it says so and changes nothing. Use `--dry-run` to preview,
`--yes` to skip the question, `--version <tag>` for a specific build, `status`
to see versions and backups, and `--help` for everything else. Stop a separately
running service through its normal service controls first. Started from Tx
Code's integrated terminal, it offers to continue in a new Terminal window,
because quitting the app would stop it.

Each backup holds the databases, settings, secrets, keybindings, attachments,
the desktop app's local storage, and the previous app. Worktrees, logs, caches
and browser artifacts are never copied or changed. Backups are
full copies made slowly on purpose, then read back and compared, so a large
database takes a while: the size and the shortest time are shown before you
confirm. You need free space for about twice your app data. If the disk stops
answering, the updater stops before replacing anything. The newest three backups
are kept, and an incomplete one is removed on the next run, but the updater never
deletes a backup of 2 GB or more. Remove those yourself when you no longer need them.

`rollback` restores an earlier backup's app and data. It keeps the current
state as a new backup, so you can undo a rollback by rolling back to that new backup.
The restored settings turn automatic worktree cleanup off, including project
overrides, until you re-enable it. If the backup has enabled schedules or
pending work, rollback lists them and asks you to confirm separately; `--yes`
does not cover this, so non-interactive runs need `--accept-pending`. Tx Code
stays closed afterwards so you can reconcile worktrees, schedules and pending
work first. Worktree files keep their current contents, and conversations newer
than the backup are only in the safety backup.

Backups made by older versions of the updater cannot be restored by it. Run
`prune-legacy` to see their sizes and delete those under 2 GB.

Do not use `t3 update`, `t3 service install`, or an upstream npm command to update
this fork. An unchanged upstream client may still display its own npm commands;
the fork rejects unsupported RPC updates, but cannot prevent someone from running
an external command. Existing installations need a manual update to receive this
guidance.

## Supported upstream environments

The rest of this page describes upstream T3 Code builds. Tx Code never downloads, installs or
switches update tracks on its own.

T3 Code clients and servers can run on different machines and must share a compatible orchestration protocol. When a server or provider is behind, the sidebar update button and **Settings → Environments** handle updates.

## Update everything at once

On a machine that is always on (up about 22 hours a day for two of the last three days), the desktop app and the T3 Code background service download updates for their current track in advance. On other machines, such as laptops and new installs, updates download when you choose to update. Preparing an update leaves the app and server running. Choose when to install it, since restarting can interrupt work. Nightly builds can download several times a day. The desktop app also waits for you when Windows or NetworkManager marks the connection as metered.

Click the **Update** button at the bottom of the sidebar (web or desktop) to update outdated providers, behind servers, and the desktop app in one step.

- Hover to preview what will update; click while running to view per-machine progress or retry failures.
- Confirmation dialogs show which machines are skipped (offline or manual-only) and how many active threads will pause/resume.
- Choose **Later** on the desktop restart countdown to restart when ready.

## Switch between Stable and Nightly

In the desktop app, change **Settings → About → Update track** to switch connected machines together.

- Moving a background service to an older Stable release requires running `t3 update --channel stable --allow-downgrade` on that host.
- A switch is blocked if the machine's database has schema changes the target track doesn't support yet. macOS desktop apps must switch on that Mac.

## Continue threads after restarts

**Settings → Maintenance → Continue threads after restarts** is enabled by default. After an update, crash, or reboot (once T3 Code starts again), supported active threads automatically resume—and threads waiting on subagents or monitors are woken and notified that background work stopped.

- Threads waiting for your approval/answer/secret—or archived, snoozed, or settled—are not auto-resumed.
- After 3 consecutive crash recoveries of an unfinished turn, the thread waits for your next message.
- Updating from V1? Read [Threads from older T3 Code versions](./thread-migration.md).

## Update a connected server manually

| Situation                           | Action                                                                                                |
| ----------------------------------- | ----------------------------------------------------------------------------------------------------- |
| Background service / desktop server | Click **Update server** in **Settings → Environments** (desktop hosts relaunch automatically).        |
| Installed `t3` CLI                  | Run `t3 update <version>` on the host (then `t3 service restart` if you declined the restart prompt). |
| `npx` server                        | Stop the server and relaunch with `npx t3@<version>` and your usual flags.                            |
| Package manager (Nix, AUR)          | Update via your package manager.                                                                      |

Each server checks npm/Homebrew/pnpm using its own local registry and proxy settings.

## Update providers

Open **Settings → Providers** and click **Update now** on individual providers or **Update all** across connected environments. Running chats keep using their current CLI until they end; new sessions and model catalogs refresh automatically. (Provider update checks in **Settings → Maintenance** must be enabled to fetch model catalog updates.)

Turn on **Automatically update provider CLIs** in **Settings → Providers → Advanced** to install compatible updates per environment when no agent is working or waiting for your approval. A new release is installed once it has been out for a day, and a failed update is retried once a day later (requires provider update checks).

## Mobile updates

- Update connected environments and providers from **Settings → Environments** on mobile.
- Update the mobile app via the App Store or Google Play (background over-the-air updates apply on next app switch and preserve drafts/queued messages).

## Troubleshooting

- **Version mismatch**: Update whichever side (app or server) the connection notice names.
- **Failed update**: Retry once; confirm you updated the host machine (not just the client) and that only one server owns the T3 home directory.
- **Update refused: run the command from the refusal on the server machine**: A background service last started by an older version may roll an update back when its database upgrade takes long. After an earlier timeout, or with a large database, the server refuses the update from the app and keeps running. Update on the host once instead, in a terminal outside T3 Code, since stopping the service closes T3 Code's terminals. It has no time limit but makes no backup, and the server is down until the upgrade ends. On Linux:
  1. Stop the service: `systemctl --user stop t3code`.
  2. Copy the database file that the message names, with any `-wal` and `-shm` files beside it. For the default T3 home: `mkdir -m 700 ~/t3-backup && cp ~/.t3/userdata/statev2.sqlite* ~/t3-backup/`. Versions before 0.1.0 use `state.sqlite` instead of `statev2.sqlite`.
  3. Run the command from the message (`t3 update --yes --base-dir <T3 home>`). It returns right away and the service finishes the upgrade; follow "Upgrading database (N of M)" in `userdata/logs/boot-service.log` in that T3 home. If the upgrade is interrupted, finished steps are kept and only the interrupted one starts over. Later updates can run from the app again, however long the database upgrade takes.
- **macOS Alpha → Beta**: Open `/Applications/T3 Code (Beta).app` manually and re-pin it to the Dock.
- **Desktop won't start?** If the recovery window reports an incompatible migration history, use the build that last wrote to the database or install a compatible update. Select **Update** if available or **Copy details** for a bug report.
