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

Not run live here: `resume` launching a chat, `broadcast`, `sweep rename`, `watch`, `quotes`. They were run live on an earlier copy of these tools before the move into workbench (same logic, machine paths since moved into the config); the unit tests cover the changed parts.
