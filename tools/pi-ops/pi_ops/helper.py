"""helper: start a Rex-thread chat, read what it did, close it cleanly.

Scope: Rex threads only; subagent helpers end with their run and need no close
step. Titles are host:work (host from the config). Remote Control is on only for
a work's main thread (--main). Status files are <status_dir>/<work>-status.md.

Harnesses: Claude Code (default), grok or agy (``--harness``); the program run
for each comes from the config's ``commands``. A grok or agy chat starts with
``WORKDB_WORK=<work>`` in its environment, so a work board can bind it (neither
takes a title); a grok chat also gets its session id set at start (``-s``).
"""

import json
import os
import shlex
import shutil
import subprocess
import time
import uuid
from pathlib import Path

from . import config, core, harness

BRIEF_POINTER = "Your brief is in {brief}. Read it and carry it out; report to the status file named in it."


def status_path(work):
    """Return the path of a work's status file."""
    return os.path.join(core.cfg()["status_dir"], f"{work}-status.md")


def pending_record(kind, what, quote=""):
    """Append one record line (at, kind, by, what, quote) to the configured record file.

    By default that is <state_dir>/pending-records.jsonl, for the caller to fold
    into its own record; a config may point it at the record itself.
    """
    path = core.cfg()["record_file"]
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    line = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "kind": kind,
            "by": "pi-ops helper", "what": what, "quote": quote}
    with open(path, "a") as f:
        f.write(json.dumps(line) + "\n")


def title_of(work):
    """Return the chat's title, host:work."""
    return f"{core.cfg()['host']}:{work}"


def start_command(name, work, model=None, effort=None, main=False, session=None):
    """The shell line that starts a helper chat in harness ``name``."""
    h = harness.get(name)
    cmd = harness.start_argv(h, core.cfg()["commands"].get(name, name), title_of(work), model, effort, main, session)
    env = f"WORKDB_WORK={shlex.quote(work)} " if name != "claude" else ""
    return env + shlex.join(cmd)


def start(work, brief, model, effort, main, log, name="claude"):
    """Open a shell window, start the harness's chat in it, and hand it the brief file."""
    if not os.path.isfile(brief):
        return False, f"brief not found: {brief}", None
    harness.get(name)
    title = title_of(work)
    session = str(uuid.uuid4()) if name == "grok" else None
    block, window = core.start_window(title, core.cfg()["workdir"])
    cmd = start_command(name, work, model, effort, main, session)
    try:
        why = _launch(block, cmd, brief, log)
    except BaseException:
        core.close_window(window)
        raise
    if why:
        # nothing was briefed and the chat has no turns: do not leave it behind
        gone = "window closed" if core.close_window(window) else f"window {window} could NOT be closed; close it by hand"
        return False, f"{why}; {gone}", block
    pending_record("session-started", f"helper {title} ({name}) started in {block}", "")
    extra = f", session {session}" if session else ""
    return True, f"{title} ({name}) started in {block} (window {window}{extra}), brief {brief}", block


def _launch(block, cmd, brief, log):
    """Run the start command in a fresh shell pane and send the brief pointer; '' when done, else why not."""
    ev = core.Events()
    try:
        # the new pane is a shell: the chat-idle check does not apply yet; box and form checks do
        ok, why = core.send(block, cmd, log=log, need_idle=False)
        if not ok:
            return f"start command held: {why}"
        outcome, why = core.wait_launch(block, ev, 180)
        if outcome == "form":
            return f"chat stopped at a form, not started: {why}"
        if outcome != "ready":
            return "chat did not start in 180 s"
        ok, why = core.send(block, config.say(core.cfg(), BRIEF_POINTER.format(brief=brief)), log=log)
        if not ok:
            return f"brief pointer held: {why}"
        return ""
    finally:
        ev.close()


def read(block, work):
    """Return a text report: state, last reply, status file head and its waiting items."""
    st = core.chat_status(block) or {}
    lines = [f"state: {st.get('state', 'none')} (pid {st.get('pid')})",
             f"input box: {core.draft(block) or 'empty'}",
             f"form: {core.prompt_showing(block) or 'none'}"]
    shot = core.rex("capture", *core.session_args(), "-b", block, "--trim").stdout.splitlines()
    lines.append("last lines of the pane:")
    lines += ["  " + l for l in shot[-20:] if l.strip()]
    if work and os.path.isfile(status_path(work)):
        with open(status_path(work), encoding="utf8") as handle:
            text = handle.read()
        lines.append(f"status file {status_path(work)}: {len(text.splitlines())} lines")
        if "## Waiting on the user" in text:
            part = text.split("## Waiting on the user", 1)[1].split("\n## ", 1)[0]
            lines.append("waiting on the user:" + part.rstrip())
    return "\n".join(lines)


def worktree_reason(cwd, paths=None):
    """Return why a helper's folder must not be closed, else ''.

    A linked git worktree is always refused. Uncommitted work is checked only for
    the helper's own paths (``paths``, or the folder itself when it is not the
    whole repo). Other chats' files in the same repo are not looked at.
    """
    def git(*a):
        return subprocess.run(["git", "-C", cwd, *a], capture_output=True, text=True, check=False).stdout.strip()
    if not git("rev-parse", "--is-inside-work-tree"):
        return ""
    if os.path.realpath(os.path.join(cwd, git("rev-parse", "--git-dir"))) != \
            os.path.realpath(os.path.join(cwd, git("rev-parse", "--git-common-dir"))):
        return f"{cwd} is a git worktree"
    top = git("rev-parse", "--show-toplevel")
    specs = paths or ([cwd] if os.path.realpath(cwd) != os.path.realpath(top) else None)
    if not specs:
        return f"{cwd} is the whole repo; name the helper's own paths with --path"
    if git("status", "--porcelain", "--", *specs):
        return f"its own paths have uncommitted work: {', '.join(specs)}"
    return ""


def close(block, work, log, paths=None):
    """Close a helper: needs done, folded status, no worktree or uncommitted work; copies notes first."""
    core.protect(block)
    st = core.chat_status(block) or {}
    if st.get("state") not in core.READY:
        return False, f"chat is {st.get('state')}, not done"
    status = status_path(work)
    if not os.path.isfile(status) or "folded" not in Path(status).read_text(encoding="utf8").lower():
        return False, f"{status} does not record the fold; fold it first"
    pid = st.get("pid")
    if not (pid and core.alive(pid)):
        return False, "chat process not found; cannot read its folder"
    cwd = os.readlink(f"/proc/{pid}/cwd")
    if (why := worktree_reason(cwd, paths)):
        return False, f"refused: {why}"
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    dest = os.path.join(core.cfg()["state_dir"], "closed", f"{work}-{stamp}")
    os.makedirs(dest, exist_ok=True)
    shutil.copy2(status, dest)  # notes copied before the chat ends
    log("notes copied to", dest)
    ok, why = core.send(block, "/exit", log=log)
    if not ok:
        return False, f"/exit held: {why}"
    if not core.wait_for(block, lambda: not core.alive(pid), 120):
        return False, "did not exit in 120 s"
    pending_record("session-stopped", f"helper {title_of(work)} closed; notes in {dest}", "")
    return True, f"{title_of(work)} closed; notes in {dest}"
