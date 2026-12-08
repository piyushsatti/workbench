"""restart: exit a chat, resume it on the same session, and prove it came back.

Steps per chat: wait for its turn to end; refuse when its box holds typed text;
read its argv and working folder from its live process; send /exit; wait for the
process to end; resume with the same session id and flags in the same pane (a
new shell window when Claude was the pane's own program); wait for its first done
or idle with its new process; send an optional note.
"""

import json
import os
import shlex

from . import core

SHELLS = {"bash", "zsh", "sh", "fish"}


def argv_of(pid):
    """Return the argv of a live process."""
    with open(f"/proc/{pid}/cmdline", "rb") as f:
        return [a.decode() for a in f.read().split(b"\0") if a]


def cwd_of(pid):
    """Return a process's working folder."""
    return os.readlink(f"/proc/{pid}/cwd")


def session_id_of(pid, argv):
    """Return the chat's own session id: Claude's session file first, else the --resume value.

    The session file comes first because a chat started with ``--resume PARENT
    --fork-session`` runs under a new id; its --resume value names the parent.
    """
    try:
        with open(os.path.expanduser(f"~/.claude/sessions/{pid}.json")) as f:
            sid = json.load(f).get("sessionId", "")
    except (OSError, ValueError, AttributeError):
        sid = ""
    if sid:
        return sid
    for flag in ("--resume", "-r"):
        if flag in argv:
            i = argv.index(flag)
            if i + 1 < len(argv):
                return argv[i + 1]
    return ""


def resume_argv(argv, session, model=None, effort=None):
    """Rebuild the claude command line to resume ``session`` with the same flags.

    The old --resume value (if any) and --fork-session are dropped, so the chat
    resumes as itself instead of forking again; --model and --effort are replaced
    only when an override is given.
    """
    out = [argv[0]]
    i = 1
    while i < len(argv):
        a = argv[i]
        has_value = i + 1 < len(argv) and not argv[i + 1].startswith("-")
        if a in ("--resume", "-r"):
            i += 2 if has_value else 1
            continue
        if a == "--fork-session":
            i += 1
            continue
        if a in ("--model", "--effort") and ((a == "--model" and model) or (a == "--effort" and effort)):
            i += 2 if has_value else 1
            continue
        out.append(a)
        i += 1
    out += ["--resume", session]
    if model:
        out += ["--model", model]
    if effort:
        out += ["--effort", effort]
    return out


def run(block, note, model, effort, log):
    """Restart one chat; return (ok, one-line outcome)."""
    core.protect(block)
    st = core.chat_status(block)
    if st is None or not st["pid"] or not core.alive(st["pid"]):
        return False, f"{block}: no live Claude process in the pane"
    pid = st["pid"]
    argv = argv_of(pid)
    cwd = cwd_of(pid)
    session = session_id_of(pid, argv)
    if not session:
        return False, f"{block}: no session id found"
    if not core.wait_for(block, core.turn_ended(block), 3600):
        return False, f"{block}: turn did not end in 3600 s"
    if core.draft(block):
        return False, f"{block}: input box holds typed text, not touched"
    proc = core.rex_json("block", "call", *core.session_args(), "-b", block, "process") or {}
    own_program = proc.get("child", {}).get("pid") == proc.get("foreground", {}).get("pid")
    shell = block
    if own_program:
        shell, _ = core.start_window("chat-restart", cwd)
        log("new shell pane for restart", shell)
    ev = core.Events()
    try:
        ok, why = core.send(block, "/exit", log=log)
        if not ok:
            return False, f"{block}: /exit held: {why}"
        if own_program:
            gone = core.wait_for(block, lambda: not core.alive(pid), 120, events=ev)
        else:
            gone = core.wait_for(block, lambda: (core.rex_json("block", "call", *core.session_args(), "-b", block, "process") or {})
                                 .get("foreground", {}).get("name") in SHELLS, 120, events=ev)
        if not gone:
            return False, f"{block}: did not exit in 120 s"
        cmd = shlex.join(["cd", cwd]) + " && " + shlex.join(resume_argv(argv, session, model, effort))
        # The pane is a shell now, so the chat-idle check does not apply; the box and form checks do.
        ok, why = core.send(shell, cmd, log=log, need_idle=False)
        if not ok:
            return False, f"{block}: resume command held: {why}"
        outcome, why = core.wait_launch(shell, ev, 180)
        if outcome == "form":
            return False, f"{shell}: resumed chat stopped at a form: {why}"
        if outcome != "ready":
            return False, f"{shell}: chat did not come back in 180 s"
    finally:
        ev.close()
    if not note:
        return True, f"{shell}: restarted (session {session})"
    ev = core.Events()  # opened before the send, so a fast reply is not missed
    try:
        ok, why = core.send(shell, note, log=log)
        if not ok:
            return True, f"{shell}: restarted (session {session}); note held: {why}"
        if core.own_state_events(ev, shell, 60, core.is_state("working")) is None:
            return True, f"{shell}: restarted (session {session}); note sent, no turn seen in 60 s"
        if core.own_state_events(ev, shell, 300, core.is_state("done", "idle")) is None:
            return True, f"{shell}: restarted (session {session}); note turn did not end in 300 s"
    finally:
        ev.close()
    return True, f"{shell}: restarted (session {session}) and answered the note"
