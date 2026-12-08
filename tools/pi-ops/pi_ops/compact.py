"""compact-continue: compact a chat and have it carry on from a continuation message.

Steps: wait for the chat's turn to end (deadline 900 s); refuse when its box holds
typed text or a form shows; optionally ask it to write its handoff first; send
``/compact <focus>``; wait for the compact to start (Rex status event); send the
continuation right after, where Claude Code queues it to run once the compact ends;
then wait for the compact to finish and for the
continuation to show in the transcript and the chat to be idle again.

Why the last step is a poll and not only events: a queued message can run straight
after the compact with no idle status in between, so the continuation's own working
event can fall before the compact's done event was read (seen live on a test
chat). The transcript check is the evidence that it ran.
"""

import time

from . import core

FOCUS_LIMIT = 400  # Claude Code takes a longer pasted /compact as a message, not a command
WORKING = core.is_state("working")
READY = core.is_state("done", "idle")


def _transcript_has(block, text):
    """True when the chat's transcript (scrollback included) shows ``text``."""
    flat = " ".join(core.rex("capture", *core.session_args(), "-b", block).stdout.split())
    return " ".join(text.split()) in flat


def run(block, focus, continuation, handoff, log):
    """Compact one chat; return (ok, one-line outcome)."""
    core.protect(block)
    st = core.chat_status(block)
    if st and st["harness"] != "claude":
        # queuing a continuation behind /compact is checked on Claude Code only
        return False, f"{block}: compact supports Claude Code chats only; this one runs {st['harness']}"
    if len(focus) > FOCUS_LIMIT:
        return False, f"focus is {len(focus)} characters; limit is {FOCUS_LIMIT}"
    if not core.wait_for(block, core.turn_ended(block), 900):
        return False, "turn did not end in 900 s"
    ev = core.Events()
    try:
        if handoff:
            ok, why = core.send(block, handoff, log=log)
            if not ok:
                return False, f"handoff not sent: {why}"
            if not core.own_state_events(ev, block, 60, WORKING) or not core.own_state_events(ev, block, 900, READY):
                return False, "handoff did not finish in 900 s"
        ok, why = core.send(block, f"/compact {focus}", log=log)
        if not ok:
            return False, f"/compact not sent: {why}"
        if not core.own_state_events(ev, block, 60, WORKING):
            return False, "/compact did not start in 60 s"
        ok, why = core.send(block, continuation, log=log, need_idle=False)
        if not ok:
            return False, f"continuation not sent: {why}"
        log("step: compact running; continuation queued behind it")
        end = time.monotonic() + 900 + 180
        seen_ready = False
        while time.monotonic() < end:
            if core.state_of(block) in core.READY:
                seen_ready = True
                if _transcript_has(block, continuation[:60]):
                    break
            core.own_state_events(ev, block, 15, READY)
        else:
            return False, "compact and continuation did not finish in time"
        if not seen_ready:
            return False, "chat never reported idle after the continuation"
    finally:
        ev.close()
    return True, f"{block}: compacted; continuation ran (transcript shows it) and the chat is idle"
