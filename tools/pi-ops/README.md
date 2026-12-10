# pi-ops

Chat tools for coding-agent chats that run in [Rex](https://superlogical.com) panes: Claude Code, the Grok CLI (`grok`) and the Antigravity CLI (`agy`) ([decisions](../../docs/decisions.md#what-each-piece-is)). Every command that types into a chat goes through one check first, in `pi_ops/core.py`: the chat's turn has ended, its input box holds nothing typed, and no permission, trust or question form is showing. A chat listed as protected is never sent to, exited, restarted, compacted or renamed.

Standard library only (Python 3.9 or later). Rex 1.0.2-preview.1 was the version checked.

## Harnesses

`pi_ops/harness.py` holds what differs between the three CLIs. Rex reports each one's turn state (working, blocked, done, idle) under its own app name, so the check before a send works the same for all three; only the input box is read differently.

| | Claude Code | grok | agy |
|---|---|---|---|
| Rex app name | `claude-code` | `grok` | `antigravity` |
| Input box | `❯` line, dim placeholder | `❯` inside a `│ … │` box | `>` line between two rules, grey placeholder |
| Session id of a running chat | `~/.claude/sessions/<pid>.json` | `~/.grok/active_sessions.json` (by pid) | the `presence/<id>.lock` it holds open (only after its first message) |
| Resume | `--resume ID` | `-r ID` | `--conversation ID` |
| Title | `-n` | none | none |

A grok or agy chat started by `helper start` gets `WORKDB_WORK=<work>` in its environment, which a work board can use to bind it, because neither CLI takes a title. `restart`, `snapshot` and `resume` keep that variable. `compact` is Claude Code only.

## Install

```bash
workbench install --pick pi-ops         # ~/.local/bin/pi-ops and ~/.local/share/pi-ops/pi_ops
workbench install --pick pi-ops-boot    # Linux: also the snapshot timer and the resume-at-boot service
```

`workbench deploy --apply` copies the same files (from `install.json`). The installed copy runs outside the checkout, so an agent working in this repo can't change what runs.

## Commands

| Command | What it does |
|---|---|
| `pi-ops helper start --work W --brief FILE [--harness claude\|grok\|agy] [--model M] [--effort E] [--main]` | Opens a window titled `host:W` in the caller's Rex session, starts the chat (Claude Code by default) in `workdir`, waits until it is ready, then sends it the brief's path. A form that stays 30 s stops the start; a start that fails closes the window it opened and says so (or says the window could not be closed). `--main` turns Remote Control on (Claude Code and agy). |
| `pi-ops helper read BLOCK [--work W]` | The chat's state, input box, any form, the last lines of its pane, and the "Waiting on the user" part of `<status_dir>/W-status.md`. |
| `pi-ops helper close BLOCK --work W [--path P ...]` | Refuses unless the chat is done, its status file records the fold, and its folder is not a linked git worktree with uncommitted work in its own paths. Copies the status file to the state folder, then sends `/exit`. |
| `pi-ops restart BLOCK ... [--model M] [--effort E] [--note TEXT]` | Exits the chat, resumes the same session with the same flags in the same folder, waits for it, and sends the note. A chat started as a fork (`--fork-session`) resumes as itself, not as a new fork of its parent. |
| `pi-ops compact BLOCK --focus TEXT --continue TEXT [--handoff TEXT]` | Claude Code only. Sends `/compact <focus>` (400 characters at most), queues the continuation behind it, and checks the transcript shows the continuation ran. |
| `pi-ops sweep rename --map FILE` | Sends `/rename` to each chat in a `{block: title}` file. |
| `pi-ops sweep stale [--days N]` | Lists transcripts under `~/.claude/projects` untouched for N days. Read-only. |
| `pi-ops broadcast --rule FILE --given-at TIME --to BLOCK\|TITLE ... [--close-forms] [--record]` | Sends one rule to each chat and ticks each one that starts working on it. A chat is named by its pane id, or by its title, which is looked up in every Rex session and must name one running chat. |
| `pi-ops status` | The "Waiting on the user" section of every `<status_dir>/*-status.md`. |
| `pi-ops watch BLOCK [--expect TEXT] [--stall 20m] [--deadline 6h]` | Reports when a pane's job finishes, or when its screen stops changing. |
| `pi-ops quotes [--work W] [--rec R]` | Runs a configured quote checker with this machine's paths. |
| `pi-ops snapshot [--out FILE]` | Records the running interactive chats of all three harnesses (session, title, folder, flags, harness, `WORKDB_WORK`). Never writes an empty list. |
| `pi-ops resume [--snapshot FILE] [--into BLOCK] [--only T ...] [--skip T ...]` | Resumes each chat in the snapshot that isn't running, one Rex session per work, each in a new window in its own folder. |

`--session S` before the command addresses another Rex session; the default is the one holding `$REX_BLOCK`. `--config FILE` reads another settings file. Each run prints one line per outcome and logs to `~/.local/state/pi-ops/logs/` (not `snapshot`, which runs every 2 minutes). The exit status is 0 when every outcome is ok.

## Settings

`~/.config/pi-ops/config.json` (or `$PI_OPS_CONFIG`); every key is optional. [`config.example.json`](config.example.json) shows them all:

- `workdir`: where helper chats start; `status_dir`: where `<work>-status.md` files live (default `{workdir}/sessions`).
- `host`: the host part of titles (default: the machine's short name).
- `protected`: blocks never touched; `PI_OPS_PROTECTED` (comma-separated) adds to it.
- `pane_check`: a pane guard script with `screen` and `guard` modes, used when the file exists. Without one, sends use plain `rex send` and the screen check is pi-ops's own form markers.
- `speaker`: a first sentence for every message pi-ops writes to a chat.
- `commands`: the program for each harness, a name on PATH or a path (default `claude`, `grok`, `agy`).
- `state_dir` (default `~/.local/state/pi-ops`) and `record_file` (default `<state_dir>/pending-records.jsonl`), where helper and broadcast record lines go.
- `resume`: `base_flags` every resumed Claude Code chat gets, titles resumed `first`, a `layout` of title → [Rex session, window label], and commands to run `before` resuming.
- `quotes`: the checker, its graph and inventory, and `remap_from`, a transcript folder prefix from another machine mapped here by session id.

## Boot units

`systemd/` holds the units `pi-ops-boot` writes to `~/.config/systemd/user`: `pi-ops-snapshot.timer` runs `pi-ops snapshot` every 2 minutes, and `pi-ops-resume.service` runs `pi-ops resume` a minute after the user manager starts. Both call `%h/.local/bin/pi-ops`. They start at boot without a login only with lingering on (`sudo loginctl enable-linger $USER`). Output goes to the journal: `journalctl --user -u pi-ops-resume`.

## Tests

```bash
uv run python -B -m unittest discover -s tools/pi-ops/tests
```

They replace Rex with fakes. The live checks are in [VERIFIED.md](VERIFIED.md).
