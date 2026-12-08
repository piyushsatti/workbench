"""broadcast: give a set of chats the same new rule, one message each, and tick each off.

Each chat that is idle, with an empty box and no form showing, gets one message:
the configured speaker sentence, the user's rule with the time it was given, and
"change nothing else".
A chat that is busy or holds a form is reported, never Esc'd, unless --close-forms
is given. A chat is ticked only when it starts working on the message (received).
"""

import time

from . import config, core

RECEIVE_WAIT = 90  # seconds for a chat to start working on the message


def message(rule_text, given_at):
    """Build the one message a chat receives."""
    return config.say(core.cfg(), f"New rule from the user (given {given_at}): \"{rule_text}\" "
                      "Apply it from now on; change nothing else.")


def run(blocks, rule_text, given_at, close_forms, log):
    """Send the rule to each block; return a list of (block, ticked, outcome)."""
    results = []
    for block in blocks:
        try:
            core.protect(block)
        except core.Held as why:
            results.append((block, False, str(why)))
            continue
        if close_forms and core.prompt_showing(block) == "a question form is showing":
            core.rex("send-key", *core.session_args(), "-b", block, "Escape")
            time.sleep(1)  # a short settle for the key to land; the check below re-reads the screen
        ev = core.Events()  # opened before the send, so a short reply is not missed
        try:
            ok, why = core.send(block, message(rule_text, given_at), log=log)
            if not ok:
                results.append((block, False, f"held: {why}"))
                continue
            got = core.own_state_events(ev, block, RECEIVE_WAIT, core.is_state("working", "done", "idle"))
        finally:
            ev.close()
        results.append((block, got is not None, "received" if got else f"no reply start in {RECEIVE_WAIT} s"))
    return results
