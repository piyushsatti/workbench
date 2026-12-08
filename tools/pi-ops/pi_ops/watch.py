"""watch: report when a pane's job finishes, or when the pane stops moving.

Watches one chat (block id). Done: the chat's state reaches done or idle after
it was working, or the expected text appears on the screen. Stalled: the screen
has not changed for --stall seconds. Always bounded by --deadline seconds.
"""

import time

from . import core


def run(block, expect, stall, deadline, log):
    """Watch one block; return (verdict, detail)."""
    core.protect(block)
    end = time.monotonic() + deadline
    last_shot = None
    last_change = time.monotonic()
    ev = core.Events()
    seen_working = False
    try:
        while time.monotonic() < end:
            shot = core.rex("capture", *core.session_args(), "-b", block).stdout
            if shot != last_shot:
                last_shot, last_change = shot, time.monotonic()
            if expect and expect in shot:
                return "done", f"expected text seen in {block}"
            if time.monotonic() - last_change > stall:
                return "stalled", f"no screen change for {stall:.0f} s in {block}"
            # Events wake this loop; a short turn between two polls still shows as working.
            got = ev.next_block_event(block, min(30, max(1, end - time.monotonic())))
            if got and got[0] == "program_status_changed":
                rec = (got[1].get("record") or {})
                if rec.get("app") == "claude-code" and "id" not in rec:
                    seen_working = seen_working or rec.get("state") == "working"
                    if not expect and seen_working and rec.get("state") in core.READY:
                        return "done", f"{block} went from working to {rec.get('state')}"
    finally:
        ev.close()
    return "deadline", f"no verdict within {deadline:.0f} s"
