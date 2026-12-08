"""restart: exit a chat, resume it on the same session, and prove it came back.

Works for every harness in harness.py (Claude Code, grok, agy); the harness is
the one Rex reports for the chat. Steps per chat: wait for its turn to end;
refuse when its box holds typed text; read its argv, working folder, session id
and WORKDB_WORK from its live process; send /exit; wait for the process to end;
resume with the same session id and flags in the same pane (a new shell window
when the chat was the pane's own program); wait for its first done or idle with
its new process; send an optional note.
"""

import os
import shlex

from . import core, harness

SHELLS = {"bash", "zsh", "sh", "fish"}


def argv_of(pid):
    """Return the argv of a live process."""
    with open(f"/proc/{pid}/cmdline", "rb") as f:
        return [a.decode() for a in f.read().split(b"\0") if a]


def cwd_of(pid):
    """Return a process's working folder."""
    return os.readlink(f"/proc/{pid}/cwd")


def session_id_of(pid, argv, name="claude"):
    """Return the chat's own session id (see harness.py for where each harness keeps it)."""
    return harness.get(name).session_id(pid, argv)


def resume_argv(argv, session, model=None, effort=None, name="claude"):
    """Rebuild a chat's command line to resume ``session`` as itself, with the same flags.

    The old session flags, --fork-session and any initial prompt are dropped, so
    the chat resumes as itself instead of forking again; --model and --effort
    are replaced only when an override is given.
    """
    return harness.resume_argv(harness.get(name), argv, session, model, effort)


def resume_command(cwd, argv, session, model=None, effort=None, name="claude", env=None):
    """The shell line that resumes a chat in its folder, with its WORKDB_WORK kept."""
    pre = [f"{k}={shlex.quote(v)}" for k, v in sorted((env or {}).items())]
    return shlex.join(["cd", cwd]) + " && " + " ".join(pre + [shlex.join(resume_argv(argv, session, model, effort, name))])


def run(block, note, model, effort, log):
    """Restart one chat; return (ok, one-line outcome)."""
    core.protect(block)
    st = core.chat_status(block)
    if st is None or not st["pid"] or not core.alive(st["pid"]):
        return False, f"{block}: no live Claude process in the pane"
    pid, name = st["pid"], st["harness"]
    argv = argv_of(pid)
    cwd = cwd_of(pid)
    env = harness.environ_of(pid)
    session = session_id_of(pid, argv, name)
    if not session:
        return False, f"{block}: no session id found for this {name} chat (agy has none before its first message)"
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
        cmd = resume_command(cwd, argv, session, model, effort, name, env)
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
        return True, f"{shell}: restarted {name} chat (session {session})"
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
