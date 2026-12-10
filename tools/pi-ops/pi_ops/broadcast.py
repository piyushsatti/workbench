"""broadcast: give a set of chats the same new rule, one message each, and tick each off.

Each chat that is idle, with an empty box and no form showing, gets one message:
the configured speaker sentence, the user's rule with the time it was given, and
"change nothing else".
A chat that is busy or holds a form is reported, never Esc'd, unless --close-forms
is given. A chat is ticked only when it starts working on the message (received).
A chat is named by its pane id (in the addressed Rex session) or by its title; a
title is looked up in every Rex session and must name exactly one running chat.
"""

import time

from . import config, core

RECEIVE_WAIT = 90  # seconds for a chat to start working on the message


def message(rule_text, given_at):
    """Build the one message a chat receives."""
    return config.say(core.cfg(), f"New rule from the user (given {given_at}): \"{rule_text}\" "
                      "Apply it from now on; change nothing else.")


def locate(target, titles):
    """Return (session, block, why) for one ``--to`` value; ``why`` says why it names no single chat.

    A value starting ``block:`` is a pane id in the addressed session. Any other value is tried as a chat
    title first (``titles`` is a function returning ``core.panes_by_title()``); one that is no running
    chat's title is passed on as a pane id when a chat runs in that pane, as Rex also takes short ids.
    """
    if target.startswith("block:"):
        return core.SESSION, target, ""
    hits = titles().get(target, [])
    if len(hits) > 1:
        return "", "", f"{len(hits)} running chats are titled {target!r}; name the pane id instead"
    if hits:
        return hits[0][0], hits[0][1], ""
    if core.state_of(target) == "none":
        return "", "", f"no running chat is titled {target!r}, and it is no pane id of a chat in this Rex session"
    return core.SESSION, target, ""


def run(targets, rule_text, given_at, close_forms, log):
    """Send the rule to each target (a pane id or a chat title); return a list of (name, ticked, outcome)."""
    results, cache, addressed = [], {}, core.SESSION

    def titles():
        if "all" not in cache:
            cache["all"] = core.panes_by_title()
        return cache["all"]

    try:
        for target in targets:
            session, block, why = locate(target, titles)
            if why:
                results.append((target, False, f"held: {why}"))
                continue
            core.SESSION = session
            name = target if target == block else f"{target} ({block})"
            results.append((name, *_one(block, rule_text, given_at, close_forms, log)))
    finally:
        core.SESSION = addressed
    return results


def _one(block, rule_text, given_at, close_forms, log):
    """Send the rule to one pane of the session ``core.SESSION`` names; return (ticked, outcome)."""
    try:
        core.protect(block)
    except core.Held as why:
        return False, str(why)
    if close_forms and core.prompt_showing(block) == "a question form is showing":
        core.rex("send-key", *core.session_args(), "-b", block, "Escape")
        time.sleep(1)  # a short settle for the key to land; the check below re-reads the screen
    ev = core.Events()  # opened before the send, so a short reply is not missed
    try:
        ok, why = core.send(block, message(rule_text, given_at), log=log)
        if not ok:
            return False, f"held: {why}"
        got = core.own_state_events(ev, block, RECEIVE_WAIT, core.is_state("working", "done", "idle"))
    finally:
        ev.close()
    return got is not None, "received" if got else f"no reply start in {RECEIVE_WAIT} s"
