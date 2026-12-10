"""rex-core: one answer to "can I send to this chat now?", shared by every pi-ops tool.

Works for every harness in harness.py (Claude Code, grok, agy): Rex reports
each one's turn state; the input box is read per harness.

Scope of addressing: every call uses Rex's default session, the one that holds
``$REX_BLOCK`` (the caller's own pane), unless ``--session`` names another.

Facts used here (checked live 2026-12-07, Rex 1.0.2-preview.1):
- ``rex block call -b BLOCK program_status`` returns ``records``. The chat's own
  record has no ``id``; background-task records carry an ``id``. Each record
  has ``owner.pid`` (the Claude Code process).
- ``rex block call -b BLOCK process`` returns ``child`` and ``foreground``.
- ``rex capture -b BLOCK --format=vt`` returns the styled screen.
- ``rex events -s SESSION --json`` streams ``block_event`` lines whose
  ``payload.event.payload`` has ``block_id``, ``name`` and ``payload``.
- Sends go through the configured pane guard (``pane_check``) when it is
  installed; it holds when a permission or trust prompt shows. Without it,
  the form markers below are the only screen check.

Every wait takes a deadline. Nothing here sleeps for a fixed time as its only wait.
"""

import codecs
import json
import os
import re
import select
import subprocess
import sys
import time

from . import config, harness

READY = ("done", "idle")
# The settings (config.load()); the pi-ops entry sets it, and cfg() loads it on first use otherwise.
CONFIG = None
# Session every call addresses. Empty means Rex's default (the session holding $REX_BLOCK).
# Set by the pi-ops entry from --session; a chat in another session is reached only when named.
SESSION = ""
EVENTS_CAP = 28800  # seconds (8 h): the stream stops at this lifetime even if its owner is gone; EOF then waits out the deadline
FORM_MARKERS = ("Esc to cancel", "Enter to select", "Do you want to proceed?", "Yes, I trust this folder",
                "Do you trust the contents of this directory?")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
FORM_SETTLE = 30  # seconds a form must stay before a launch counts as stopped at it
BORDER = re.compile(r"^\s*(?:[─━╌╰└┗]|-{5,})")


def cfg():
    """Return the settings, loading them on first use."""
    global CONFIG
    if CONFIG is None:
        CONFIG = config.load()
    return CONFIG


def logdir():
    """Folder for run logs: <state_dir>/logs."""
    return os.path.join(cfg()["state_dir"], "logs")


def pane_check():
    """Path of the pane guard when one is configured and installed, else ''."""
    path = cfg().get("pane_check") or ""
    return path if path and os.path.isfile(path) else ""


class Held(Exception):
    """A send or action refused; the message says why."""


class Log:
    """One log file per run, one printed line per outcome.

    Parameters
    ----------
    tool : str
        Tool name; the file is ``<state_dir>/logs/<tool>-<UTC stamp>.log``.
    quiet : bool
        Write no file; only print.
    """

    def __init__(self, tool, quiet=False):
        self.path = None
        if not quiet:
            os.makedirs(logdir(), exist_ok=True)
            stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
            self.path = f"{logdir()}/{tool}-{stamp}.log"

    def __call__(self, *parts, out=False):
        """Write one timestamped line; print it when ``out`` is true."""
        line = " ".join(str(p) for p in parts)
        if self.path:
            with open(self.path, "a") as f:
                f.write(f"{time.strftime('%H:%M:%SZ', time.gmtime())} {line}\n")
        if out:
            print(line, flush=True)


def session_args():
    """Return ["-s", SESSION] when a session is named, else []."""
    return ["-s", SESSION] if SESSION else []


def rex(*args, timeout=60):
    """Run ``rex`` with the caller's environment and return the completed process."""
    return subprocess.run(["rex", *args], capture_output=True, text=True, timeout=timeout, check=False)


def rex_json(*args, timeout=60):
    """Run ``rex`` and parse its JSON stdout; return None when it is not JSON."""
    out = rex(*args, timeout=timeout).stdout
    try:
        return json.loads(out)
    except ValueError:
        return None


def protect(block):
    """Raise Held when ``block`` is one this toolset must never touch."""
    if block in cfg()["protected"]:
        raise Held(f"{block} is protected; not touched")


def alive(pid):
    """True while a process id exists."""
    return bool(pid) and os.path.exists(f"/proc/{pid}")


def program_records(block):
    """Return the program_status records of a block (empty on failure)."""
    data = rex_json("block", "call", *session_args(), "-b", block, "program_status")
    return (data or {}).get("records", [])


def own_record(rec):
    """True when a program_status record is a chat's own turn state (a known harness, no task ``id``)."""
    return harness.of_app(rec.get("app")) is not None and not rec.get("id")


def chat_status(block):
    """Return the chat's own status: dict(state, pid, harness) or None.

    The chat's own record has no ``id``; records with an ``id`` are background
    tasks and are not the chat's turn state.
    """
    for rec in program_records(block):
        if own_record(rec):
            return {"state": rec.get("state"), "pid": (rec.get("owner") or {}).get("pid"),
                    "harness": harness.of_app(rec["app"]).name}
    return None


def chat_title(pid, name, sessions_dir="~/.claude/sessions", proc="/proc"):
    """Return the title of the running chat with process id ``pid`` (harness ``name``), or '' when it has none.

    Claude Code keeps the live title (a /rename included) in its session file, with the ``-n`` it was started
    with as the fallback; grok and agy take no title, so theirs is ``<host>:<WORKDB_WORK>``, as in the snapshot.
    """
    if not pid:
        return ""
    if name == "claude":
        try:
            with open(os.path.join(os.path.expanduser(sessions_dir), f"{pid}.json"), encoding="utf8") as handle:
                title = json.load(handle).get("name") or ""
        except (OSError, ValueError):
            title = ""
        if title:
            return title
        try:
            with open(f"{proc}/{pid}/cmdline", "rb") as handle:
                argv = [a.decode(errors="replace") for a in handle.read().split(b"\0") if a]
        except OSError:
            return ""
        return next((argv[i + 1] for i, a in enumerate(argv[:-1]) if a in ("-n", "--name")), "")
    work = harness.environ_of(pid).get("WORKDB_WORK")
    return f"{cfg()['host']}:{work}" if work else ""


def panes_by_title():
    """Return {title: [(session id, block), ...]} for the chats running in every Rex session."""
    found = {}
    for session in (rex_json("session", "list", "--json") or {}).get("sessions", []):
        sid = session.get("session_id")
        for entry in (rex_json("block", "ls", "-s", sid, "--json") or {}).get("blocks", []):
            block = entry.get("block_id")
            data = rex_json("block", "call", "-s", sid, "-b", block, "program_status") or {}
            for rec in data.get("records", []):
                if own_record(rec):
                    title = chat_title((rec.get("owner") or {}).get("pid"), harness.of_app(rec["app"]).name)
                    if title:
                        found.setdefault(title, []).append((sid, block))
    return found


def background_busy(block, pid):
    """True while one of this chat's own background tasks is working or blocked."""
    return any(
        r.get("id") and harness.of_app(r.get("app")) and r.get("state") in ("working", "blocked")
        and (r.get("owner") or {}).get("pid") == pid
        for r in program_records(block)
    )


def state_of(block):
    """Return the chat's turn state: working, blocked, done, idle, or none."""
    st = chat_status(block)
    return st["state"] if st else "none"


def _plain(line, placeholders=()):
    """A styled screen line as the text it shows, with placeholder runs removed."""
    for pattern in placeholders:
        line = pattern.sub("", line)
    # cursor-forward (ESC [ n C) is a run of spaces on screen, not nothing
    line = re.sub(r"\x1b\[(\d*)C", lambda m: " " * int(m.group(1) or 1), line)
    return ANSI.sub("", line).replace("\r", "").replace("\xa0", " ")


def draft(block, name=None):
    """Return text typed in the chat's input box, or '' when the box holds nothing typed.

    ``name`` is the harness; by default it is read from the chat's status (Claude
    Code when none shows). Placeholders and suggestions are dropped (dim runs;
    agy's grey ones). Continuation lines run until the box's bottom border; box
    sides are not text.
    """
    if name is None:
        st = chat_status(block)
        name = st["harness"] if st else "claude"
    h = harness.get(name)
    screen = rex("capture", *session_args(), "-b", block, "--format=vt").stdout.splitlines()
    for i in range(len(screen) - 1, -1, -1):
        m = h.prompt.search(_plain(screen[i], h.placeholders))
        if not m:
            continue
        parts = [m.group(1)]
        for line in screen[i + 1:i + 6]:
            if BORDER.match(_plain(line)):  # a rule may be drawn in a placeholder's colour
                break
            text = _plain(line, h.placeholders)
            parts.append(re.sub(r"^\s*[│┃]|[│┃]\s*$", "", text))
        return "\n".join(p.rstrip() for p in parts).strip()
    return ""


def prompt_showing(block):
    """Return the reason a permission, trust or question form shows, or '' when none does.

    A chat whose own status is ``blocked`` (every harness reports a trust or
    permission prompt so) holds. Also uses the pane guard's classifier when
    installed (exit 1 holds, exit 2 cannot read), and always the form footers
    the harnesses draw.
    """
    st = chat_status(block)
    if st and st["state"] == "blocked":
        return "the chat is blocked at a prompt"
    shot = rex("capture", *session_args(), "-b", block).stdout
    tail = shot.splitlines()[-25:]
    if any(m in line for line in tail for m in FORM_MARKERS):
        return "a question form is showing"
    guard = pane_check()
    if not guard:
        return ""
    r = subprocess.run([sys.executable, "-B", guard, "screen", *session_args(), "-b", block],
                       capture_output=True, text=True, check=False)
    if r.returncode == 1:
        return "a permission or trust prompt is showing"
    if r.returncode == 2:
        return "the pane cannot be read"
    return ""


def ready_to_send(block, need_idle=True):
    """Return '' when a send to ``block`` is allowed now, else the reason it is not.

    ``need_idle=False`` allows a send while the chat works (a queued message).
    """
    protect(block)
    st = state_of(block)
    if need_idle and st == "none":
        return "no chat found in this pane (a wrong pane id, or a pane of another Rex session: name it with --session)"
    if need_idle and st not in READY:
        return f"chat is {st}, not idle"
    if (typed := draft(block)):
        return f"input box holds typed text {typed[:40]!r}"
    if (form := prompt_showing(block)):
        return form
    return ""


def send(block, text, submit=True, log=None, need_idle=True):
    """Send ``text`` to a chat only when it is idle, its box is empty and no form shows.

    Parameters
    ----------
    need_idle : bool
        False lets a queued message go to a working chat (box and form checks still apply).

    Returns
    -------
    tuple
        (True, '') when sent; (False, reason) when held.
    """
    why = ready_to_send(block, need_idle)
    if why:
        if log:
            log("held", block, why)
        return False, why
    guard = pane_check()
    head = [sys.executable, "-B", guard, "guard", "rex", "send"] if guard else ["rex", "send"]
    args = head + session_args() + (["--submit"] if submit else []) + ["-b", block, text]
    r = subprocess.run(args, capture_output=True, text=True, timeout=60, check=False)
    if r.returncode != 0:
        why = (r.stdout + r.stderr).strip()[:200] or f"guard exit {r.returncode}"
        if log:
            log("held by guard", block, why)
        return False, why
    if log:
        log("sent", block, repr(text[:80]))
    return True, ""


class Events:
    """Stream the Rex events of the caller's session, read with a deadline.

    Opened once per wait; the stream is subscribed before the first state check,
    so an event between the check and the wait is not lost.
    """

    def __init__(self):
        # timeout(1) caps the stream's lifetime, so a stream whose Python parent dies cannot outlive it
        self.proc = subprocess.Popen(["timeout", "-s", "TERM", str(EVENTS_CAP), "rex", "events",
                                      "-s", SESSION or os.environ.get("REX_BLOCK", ""), "--json"],
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        self.buf = ""
        self.decoder = codecs.getincrementaldecoder("utf8")("replace")
        time.sleep(0.5)  # subscription setup only

    def next_block_event(self, block, timeout):
        """Return (name, payload) of the next event on ``block``, or None at the deadline.

        Reads the raw descriptor and splits lines itself: a buffered file object
        can hold complete lines that select() cannot see, which stalls the wait.
        """
        end = time.monotonic() + timeout
        fd = self.proc.stdout.fileno()
        while True:
            while "\n" in self.buf:
                line, self.buf = self.buf.split("\n", 1)
                try:
                    ev = json.loads(line)["payload"]["event"]
                except (ValueError, KeyError, TypeError):
                    continue
                if ev.get("type") == "block_event":
                    p = ev["payload"]
                    if p.get("block_id") == block:
                        return p.get("name"), p.get("payload") or {}
            left = end - time.monotonic()
            if left <= 0:
                return None
            ready, _, _ = select.select([fd], [], [], left)
            if not ready:
                return None
            chunk = os.read(fd, 65536)
            if not chunk:
                # the stream ended (cap or Rex restart): keep the deadline, do not spin on EOF
                time.sleep(max(0.0, end - time.monotonic()))
                return None
            self.buf += self.decoder.decode(chunk)

    def close(self):
        """Stop the stream."""
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def wait_for(block, check, timeout, events=None, recheck=5.0):
    """Wait until ``check()`` is true for ``block``, woken by Rex events.

    Parameters
    ----------
    block : str
        The chat's block id.
    check : callable
        Returns True when the condition holds; called after each event and at
        least every ``recheck`` seconds.
    timeout : float
        Deadline in seconds.
    events : Events, optional
        An open stream; one is opened and closed here when omitted.

    Returns
    -------
    bool
        True when the condition held before the deadline.
    """
    own = events is None
    ev = events or Events()
    end = time.monotonic() + timeout
    try:
        while True:
            if check():
                return True
            left = end - time.monotonic()
            if left <= 0:
                return False
            ev.next_block_event(block, min(recheck, left))
    finally:
        if own:
            ev.close()


def turn_ended(block):
    """Check for wait_for: the chat's own state is done or idle."""
    return lambda: state_of(block) in READY


def pid_gone(pid):
    """Check for wait_for: a process no longer exists."""
    return lambda: not alive(pid)


def start_window(label, cwd, command=None):
    """Open a new window in the caller's session and return (block, window_id).

    The window does not take focus. ``command`` runs as the pane's own program when given.
    """
    args = ["window", "new", *session_args(), label, "--focus=false", "-c", cwd, "--json"]
    if command:
        args += ["--", *command]
    data = rex_json(*args)
    if not data:
        raise Held("rex window new returned no JSON")
    return data["block_ids"][0], data.get("window_id")


def close_window(window_id):
    """Close a window this toolset opened (test chats and failed starts only); True when closed."""
    if not window_id:
        return False
    return rex("window", "close", *session_args(), window_id).returncode == 0


def wait_launch(block, ev, timeout, settle=FORM_SETTLE):
    """Wait for a fresh chat to become idle, or to stop at a form.

    Returns (outcome, reason): ("ready", ""), ("form", why) once a permission,
    trust or question form has shown for ``settle`` seconds without a break, or
    ("timeout", "") at the deadline. The wait for a form to settle is there
    because a harness can draw a notice at launch that clears by itself (agy's
    news banner after an update reads as ``blocked`` for a while).
    """
    end = time.monotonic() + timeout
    since = None
    while (left := end - time.monotonic()) > 0:
        if state_of(block) in READY:
            return "ready", ""
        form = prompt_showing(block)
        if not form:
            since = None
        elif since is None:
            since = time.monotonic()
        elif time.monotonic() - since >= settle:
            return "form", form
        ev.next_block_event(block, min(5.0, left))
    return ("form", form) if since is not None else ("timeout", "")


def own_state_events(ev, block, timeout, pred=lambda rec: True):
    """Wait for an event that shows the chat's own status matching ``pred``.

    Uses a stream opened before the send, so a very short turn (a one-second
    reply) cannot be missed the way a poll can. Returns the matching record,
    or None at the deadline.
    """
    end = time.monotonic() + timeout
    while (left := end - time.monotonic()) > 0:
        got = ev.next_block_event(block, left)
        if got is None:
            return None
        name, payload = got
        rec = payload.get("record") or {}
        if name == "program_status_changed" and own_record(rec) and pred(rec):
            return rec
    return None


def is_state(*states):
    """Predicate for own_state_events: the record's state is one of ``states``."""
    return lambda rec: rec.get("state") in states
