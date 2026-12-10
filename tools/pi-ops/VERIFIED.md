# pi-ops: verified

Live checks, one row per run. Machine: Fedora 44, Rex 1.0.2-preview.1, Claude Code with a small model for the test chat. Each run used a scratch config (`--config`) with every chat already open listed as protected; the test chat was started and closed by the run itself.

| Date (UTC) | Command | Result |
|---|---|---|
| 2026-12-08 00:49 | `pi-ops helper start --work <test> --brief <file> --model <small>` | ok: window opened, chat ready, brief pointer sent; the chat replied as the brief asked |
| 2026-12-08 00:49 | `pi-ops helper read <block> --work <test>` | ok: state done, input box empty, no form, last pane lines shown |
| 2026-12-08 00:49 | `pi-ops restart <block> --note ...` | ok: `/exit`, resumed on the same session id in the same pane, note turn ran (the model answered with the brief's word rather than the note's) |
| 2026-12-08 00:49 | `pi-ops compact <block> --focus ... --continue ...` | ok: `/compact` ran ("Compacted" in the pane), the continuation ran after it and the chat answered "resumed" |
| 2026-12-08 00:50 | `pi-ops restart <block> --note "The word for this message is back. ..."` | ok: same session id; the transcript shows the reply "back" |
| 2026-12-08 00:50 | `pi-ops helper close <block> --work <test>` | ok: status file with the fold copied to the state folder, `/exit` sent, the process ended |
| 2026-12-08 00:50 | `pi-ops snapshot --out <scratch>` | ok: 19 chats, the same count as the machine's existing snapshot |
| 2026-12-08 00:51 | `pi-ops resume --snapshot <scratch> --only <two running chats>` | ok: both reported "already running; not resumed"; nothing launched |

Harnesses, 2026-12-08 (grok 1.0.106 with its fast model, agy 1.5.25 at low effort, Claude Code with a small model). Each test chat was started and closed by the run; every chat already open was protected.

| Date (UTC) | Harness | Command | Result |
|---|---|---|---|
| 2026-12-08 03:07 | grok | `helper start --harness grok` | ok: started with `WORKDB_WORK` and a set session id; ready; brief pointer sent; it replied as the brief asked |
| 2026-12-08 03:08 | grok | pre-send check | ok: allowed when idle with an empty box; held for a typed draft ("input box holds typed text"); allowed once it was cleared; held while a turn ran ("chat is working"); allowed after it |
| 2026-12-08 03:08 | grok | `restart --note` | ok: `/exit`, resumed with `-r <same id>` and `WORKDB_WORK` kept; the session's history holds the brief, the earlier turn and the note |
| 2026-12-08 03:09 | grok | `helper close` | ok: process ended |
| 2026-12-08 03:09 | agy | `helper start --harness agy` | ok, as for grok (agy takes no set id; its id is read once the first message is sent) |
| 2026-12-08 03:10 | agy | pre-send check | ok, the same five results as grok (after a fix: agy draws its rules in its placeholder grey) |
| 2026-12-08 03:10 | agy | `restart --note` | ok: resumed with `--conversation <same id>`; the conversation holds every turn |
| 2026-12-08 03:11 | claude | `helper start`, pre-send check, `restart --note` | ok, the same results |
| 2026-12-08 03:13 | claude | `restart` of a chat started with `--resume <parent> --fork-session` | ok: resumed as the fork's own id, without `--fork-session`; the fork's transcript holds its turns and the note |
| 2026-12-08 03:13 | all | `snapshot` | ok: grok and agy chats listed with harness, flags and `WORKDB_WORK` (title `host:<work>`) |
| 2026-12-08 03:13 | grok, agy | `resume --only` (two closed test chats) | ok: both launched and idle on their own sessions; a second run reported both "already running" |
| 2026-12-08 03:14 | all | `helper close` (four test chats) | ok |
| 2026-12-08 04:18 | grok | `helper start` in an untrusted folder (trust prompt) | ok: held for the 30 s a form must stay, then failed with "stopped at a form"; its window was closed and no grok process was left |
| 2026-12-08 04:19 | agy | `helper start` (agy 1.5.26) | ok: ready, brief pointer sent |
| 2026-12-10 00:20 | claude | `broadcast --to` with a chat title (lookup only: the named chat was working, so nothing was sent) | ok: 22 running chats in 6 Rex sessions listed by title in 2 s; the title resolved to its pane, and the send was held as "chat is working, not idle"; an unknown title was reported as no running chat |

A trust prompt shows in Rex as state `blocked` for grok (seen live when it was started in an untrusted folder); pi-ops holds every send to a blocked chat. The same for agy was not seen live (agy's folder was trusted).

agy's news banner, seen on its first launch after it updated itself ("... esc to dismiss"), also read as `blocked`: on 2026-12-08 a `helper start` failed so, at agy's first launch after its 1.5.25 to 1.5.26 update, though agy's own log shows it ready for input 0.12 s after launch, so it was not slow. Rex showed the chat idle about a minute later. Since then a launch waits until a form has stayed 30 s before it gives up, and a failed `helper start` closes the window it opened (its chat has no turns and was never briefed); when the close fails it says so. The banner did not show again, so the 30 s wait is not proven against it live.

Not run live here: `resume` launching a Claude Code chat, `broadcast`, `sweep rename`, `watch`, `quotes`. They were run live on an earlier copy of these tools before the move into workbench (same logic, machine paths since moved into the config); the unit tests cover the changed parts.
