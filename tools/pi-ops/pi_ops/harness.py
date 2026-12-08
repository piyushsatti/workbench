"""harness: what pi-ops needs to know about each coding-agent CLI it drives.

Three harnesses: Claude Code (``claude``), the Grok CLI (``grok``) and the
Antigravity CLI (``agy``). Facts checked live on 2026-12-08 (Claude Code 2.x,
grok 1.0.106, agy 1.5.25, Rex 1.0.2-preview.1):

- Rex's ``program_status`` reports each one's own turn state (working, blocked,
  done, idle) under its own app name: ``claude-code``, ``grok``, ``antigravity``.
  A trust or permission prompt shows as state ``blocked``.
- Input box: Claude Code and grok draw ``❯``, grok inside a ``│ … │`` box; agy
  draws ``>`` at the start of a line between two rules. Claude Code's
  placeholder is dim (SGR 2); agy's placeholder is grey (SGR 38;5;8).
- The session id of a running chat: Claude Code writes
  ``~/.claude/sessions/<pid>.json``; grok lists ``{session_id, pid}`` in
  ``~/.grok/active_sessions.json``; agy holds
  ``~/.gemini/antigravity-cli/presence/<id>.lock`` open (and
  ``conversations/<id>.db`` during a turn), only once the first message is
  sent; before that there is nothing to resume.
- Resume: ``claude --resume ID``, ``grok -r ID``, ``agy --conversation ID``.
  ``/exit`` ends each of them.
"""

import json
import os
import re

DIM = re.compile(r"\x1b\[2m.*?\x1b\[(?:0|22)m", re.DOTALL)
GREY = re.compile(r"\x1b\[38;5;8m.*?\x1b\[0m", re.DOTALL)


class Harness:
    """One CLI: its names, its input box, how to find and resume its session.

    Parameters
    ----------
    name : str
        The ``--harness`` value.
    app : str
        Its app name in Rex's program_status records.
    programs : tuple
        Basenames its process runs under (argv[0] or the executable).
    prompt : re.Pattern
        Matches the input line (after escape codes are removed); group 1 is the typed text.
    placeholders : tuple
        Patterns of styled runs that are placeholders or suggestions, not typed text.
    resume_flag : str
        The flag that resumes a session by id.
    drop : dict
        Flags dropped from a command line when it is rebuilt: flag -> takes a value.
    headless : tuple
        Flags that make a run non-interactive (not a chat).
    title_flag : str
        Flag that names the chat, or '' when the CLI has none.
    """

    def __init__(self, name, app, programs, prompt, placeholders, resume_flag, drop, headless, title_flag):
        self.name = name
        self.app = app
        self.programs = programs
        self.prompt = prompt
        self.placeholders = placeholders
        self.resume_flag = resume_flag
        self.drop = drop
        self.headless = headless
        self.title_flag = title_flag

    def session_id(self, pid, argv, proc="/proc"):
        """Return the chat's own session id, or '' when none is found."""
        if self.name == "agy":
            return _agy_session(pid, argv, proc)
        return {"claude": _claude_session, "grok": _grok_session}[self.name](pid, argv)

    def interactive(self, argv):
        """True when ``argv`` starts a chat, not a headless run."""
        return not any(a in self.headless or a.split("=", 1)[0] in self.headless for a in argv[1:])

    def strip(self, argv):
        """Return ``argv[1:]`` without the flags in ``drop`` (and their values), the title, and a prompt.

        A bare word that is not a flag's value is an initial prompt (``grok PROMPT``,
        ``claude PROMPT``) and is dropped, so a restart does not send it again.
        """
        out, i = [], 1
        while i < len(argv):
            a = argv[i]
            flag = a.split("=", 1)[0]
            nxt = i + 1 < len(argv) and not argv[i + 1].startswith("-")
            if flag in self.drop:
                i += 2 if (self.drop[flag] and nxt and "=" not in a) else 1
                continue
            if not a.startswith("-"):
                i += 1
                continue
            out.append(a)
            if nxt and "=" not in a and flag not in BOOLEAN.get(self.name, ()):
                out.append(argv[i + 1])
                i += 2
            else:
                i += 1
        return out


# Flags that take no value: the bare word after one is a prompt, not its value.
BOOLEAN = {
    "claude": {"--dangerously-skip-permissions", "--verbose", "--continue", "-c", "--fork-session", "--ide",
               "--strict-mcp-config", "--chrome", "--no-chrome"},
    "grok": {"--always-approve", "-c", "--continue", "--debug", "--disable-web-search", "--fork-session",
             "--fullscreen", "--minimal", "--no-alt-screen", "--no-memory", "--no-plan", "--no-subagents",
             "--oauth", "--restore-code", "--verbatim", "--memory-flush", "--include-partial-messages"},
    "agy": {"-c", "--continue", "--dangerously-skip-permissions", "--disable-slash-commands", "--new-project",
            "--remote-agent", "--sandbox", "--remote-control"},
}

HARNESSES = {
    "claude": Harness(
        "claude", "claude-code", ("claude",), re.compile(r"❯(.*)$"), (DIM,), "--resume",
        {"--resume": True, "-r": True, "--fork-session": False, "--continue": False, "-c": False,
         "--session-id": True},
        ("-p", "--print"), "-n"),
    "grok": Harness(
        "grok", "grok", ("grok",), re.compile(r"^\s*│\s*❯(.*?)│?\s*$"), (DIM,), "-r",
        {"-r": True, "--resume": True, "-s": True, "--session-id": True, "--fork-session": False,
         "-c": False, "--continue": False, "--prompt-file": True, "--prompt-json": True},
        ("-p", "--single"), ""),
    "agy": Harness(
        "agy", "antigravity", ("agy",), re.compile(r"^>(.*)$"), (GREY, DIM), "--conversation",
        {"--conversation": True, "-r": True, "--resume": True, "-c": False, "--continue": False,
         "-i": True, "--prompt-interactive": True},
        ("-p", "--print", "--prompt"), ""),
}
APPS = {h.app: h for h in HARNESSES.values()}


def get(name):
    """Return the harness called ``name``; raise ValueError for an unknown one."""
    if name not in HARNESSES:
        raise ValueError(f"unknown harness {name!r}; one of {', '.join(HARNESSES)}")
    return HARNESSES[name]


def of_app(app):
    """Return the harness whose Rex app name is ``app``, or None."""
    return APPS.get(app)


def of_argv(argv, exe=""):
    """Return the harness a process runs, from its argv[0] (or executable path), or None.

    grok's executable is ``grok-<os>-<arch>`` behind a ``grok`` link, so that
    form counts too (``grok-bot``, a different program, does not).
    """
    for path in (argv[0] if argv else "", exe):
        base = os.path.basename(path)
        for h in HARNESSES.values():
            if any(base == p or re.match(re.escape(p) + r"-(linux|darwin|macos|windows)-", base) for p in h.programs):
                return h
    return None


def _value(argv, *flags):
    for i, a in enumerate(argv):
        for flag in flags:
            if a == flag and i + 1 < len(argv) and not argv[i + 1].startswith("-"):
                return argv[i + 1]
            if a.startswith(flag + "="):
                return a.split("=", 1)[1]
    return ""


def _claude_session(pid, argv):
    """Claude's session file first: a chat started with ``--resume PARENT --fork-session`` runs under a new id."""
    try:
        with open(os.path.expanduser(f"~/.claude/sessions/{pid}.json")) as f:
            sid = json.load(f).get("sessionId", "")
    except (OSError, ValueError, AttributeError):
        sid = ""
    return sid or _value(argv, "--resume", "-r", "--session-id")


def _grok_session(pid, argv):
    """grok's active-session list first; then -s (a set id); -r only without --fork-session."""
    try:
        with open(os.path.expanduser("~/.grok/active_sessions.json")) as f:
            for entry in json.load(f):
                if entry.get("pid") == pid and entry.get("session_id"):
                    return entry["session_id"]
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    sid = _value(argv, "-s", "--session-id")
    if sid or "--fork-session" in argv:
        return sid
    return _value(argv, "-r", "--resume")


AGY_DB = re.compile(r"/antigravity-cli/(?:presence/([0-9a-f-]{36})\.lock|conversations/([0-9a-f-]{36})\.db)$")


def _agy_session(pid, argv, proc="/proc"):
    """The conversation agy holds open (its presence lock all along, its database during a turn); else --conversation."""
    try:
        for fd in os.listdir(f"{proc}/{pid}/fd"):
            try:
                m = AGY_DB.search(os.readlink(f"{proc}/{pid}/fd/{fd}"))
            except OSError:
                continue
            if m:
                return m.group(1) or m.group(2)
    except OSError:
        pass
    return _value(argv, "--conversation", "-r", "--resume")


def resume_argv(h, argv, session, model=None, effort=None):
    """Rebuild a chat's command line to resume ``session`` as itself.

    Session flags, --fork-session, --continue and an initial prompt are dropped;
    --model and --effort are replaced only when an override is given. Every other
    flag (a title, Remote Control, permission mode) is kept in place.
    """
    rest = h.strip(argv)
    out, i = [argv[0]], 0
    while i < len(rest):
        a = rest[i]
        flag = a.split("=", 1)[0]
        override = (flag in ("--model", "-m") and model) or (flag in ("--effort", "--reasoning-effort") and effort)
        has_value = i + 1 < len(rest) and not rest[i + 1].startswith("-") and "=" not in a
        if override:
            i += 2 if has_value else 1
            continue
        out.append(a)
        i += 1
    out += [h.resume_flag, session]
    if model:
        out += ["--model", model]
    if effort:
        out += ["--reasoning-effort" if h.name == "grok" else "--effort", effort]
    return out


def start_argv(h, command, title, model=None, effort=None, main=False, session=None):
    """The command line that starts a new chat in harness ``h``.

    ``command`` is the program to run (a name on PATH or a path). ``session``
    sets a new chat's id where the CLI allows it (grok -s), so it is known
    before the chat writes anything. Remote Control is Claude Code's and agy's.
    """
    cmd = [command]
    if h.title_flag:
        cmd += [h.title_flag, title]
    if session and h.name == "grok":
        cmd += ["-s", session]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["--reasoning-effort" if h.name == "grok" else "--effort", effort]
    if main and h.name == "claude":
        cmd += ["--remote-control", title]
    elif main and h.name == "agy":
        cmd += ["--remote-control"]
    return cmd


def environ_of(pid, keys=("WORKDB_WORK",)):
    """Return the values of ``keys`` in a live process's environment (missing keys left out)."""
    try:
        with open(f"/proc/{pid}/environ", "rb") as f:
            pairs = [p.decode(errors="replace").split("=", 1) for p in f.read().split(b"\0") if b"=" in p]
    except OSError:
        return {}
    return {k: v for k, v in pairs if k in keys}
