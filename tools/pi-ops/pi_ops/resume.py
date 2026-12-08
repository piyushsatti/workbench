"""resume: bring back every chat in the snapshot that is not running, after a boot.

Layout: one Rex session per work; a work's main chat is its first window, labelled
``main``; every other chat is a window labelled by its thread. The config's
``resume.layout`` maps a title to [session label, window label]; a title not
listed uses its work part (after ``host:``) for both. Each chat gets a new shell
window, started in the folder it ran in, and is resumed with its own flags plus
``resume.base_flags``; only chats that had Remote Control get it back. No prompt
is sent to a resumed chat. grok and agy chats are resumed with their own resume
flag and their saved WORKDB_WORK; ``resume.base_flags`` are Claude Code flags and
go to Claude Code chats only.
"""

import glob
import json
import os
import re
import shlex
import subprocess
import time

from . import core, harness, snapshot

BLOCK = re.compile(r"block:[0-9a-f-]{36}")


def load(path):
    """Return the snapshot's chats as dicts with session, title, cwd, flags (a list) and rc (bool)."""
    with open(path, encoding="utf8") as handle:
        raw = json.load(handle)
    seen, out = set(), []
    for c in raw:
        if c["session"] in seen:
            continue
        seen.add(c["session"])
        flags, rc, i = [], False, 0
        while i < len(c["flags"]):
            if c["flags"][i] == "--remote-control":
                rc, i = True, i + 2
            else:
                flags.append(c["flags"][i])
                i += 1
        out.append({"session": c["session"], "title": c["title"], "cwd": c.get("cwd") or "", "flags": flags, "rc": rc,
                    "harness": c.get("harness", "claude"), "env": c.get("env") or {}})
    return out


def order(chats, first):
    """Titles in ``first`` come first, in that order; then chats with Remote Control; then the rest."""
    rank = {title: i for i, title in enumerate(first)}
    return sorted(chats, key=lambda c: (rank.get(c["title"], len(rank)), not c["rc"], c["title"]))


def strip_pairs(flags, base):
    """Drop from ``flags`` each flag-and-value pair that ``base`` already sets."""
    pairs = {(base[i], base[i + 1]) for i in range(len(base) - 1)}
    out, i = [], 0
    while i < len(flags):
        if i + 1 < len(flags) and (flags[i], flags[i + 1]) in pairs:
            i += 2
            continue
        out.append(flags[i])
        i += 1
    return out


def command(chat, base_flags, commands=None):
    """The shell command that resumes one chat."""
    name = chat.get("harness", "claude")
    program = (commands or {}).get(name, name)
    env = " ".join(f"{k}={shlex.quote(v)}" for k, v in sorted((chat.get("env") or {}).items()))
    if name == "claude":
        parts = [program, "--resume", chat["session"], *strip_pairs(chat["flags"], base_flags), *base_flags,
                 "-n", chat["title"]]
        if chat["rc"]:
            parts += ["--remote-control", chat["title"]]
    else:
        parts = [program, *chat["flags"], harness.get(name).resume_flag, chat["session"]]
    return (env + " " if env else "") + shlex.join(parts)


def place(title, layout):
    """(Rex session label, window label) for a chat title."""
    if title in layout:
        return tuple(layout[title])
    work = title.split(":", 1)[1] if ":" in title else title
    return work, work


def running_sessions(sessions_dir="~/.claude/sessions"):
    """Session ids of the chats running now: Claude Code's session files, then grok and agy processes."""
    out = {c["session"] for c in snapshot.running_others()}
    for path in glob.glob(os.path.join(os.path.expanduser(sessions_dir), "*.json")):
        try:
            with open(path, encoding="utf8") as handle:
                info = json.load(handle)
            os.kill(info["pid"], 0)
            out.add(info["sessionId"])
        except (OSError, ValueError, KeyError):
            pass
    return out


def session_for(name, cwd):
    """Return (session id, placeholder window ids) for the Rex session labelled ``name``, creating it when missing."""
    for s in (core.rex_json("session", "list", "--json") or {}).get("sessions", []):
        if s["label"] == name:
            return s["session_id"], []
    new = (core.rex_json("session", "new", name, "--json", "-c", cwd) or {}).get("session_id")
    if not new:
        raise core.Held(f"rex session new {name} failed")
    wins = core.rex_json("window", "ls", "-s", new, "--json") or {}
    return new, [w["window_id"] for w in wins.get("windows", [])]


def wait_for_rex(tries=60, pause=5):
    """Wait for the Rex server after a boot; True when it answers."""
    for _ in range(tries):
        if core.rex("session", "list").returncode == 0:
            return True
        time.sleep(pause)
    return False


def run(snapshot, into, only, skip, log):
    """Resume the chats; yield (ok, line) per chat."""
    cfg = core.cfg()
    r = cfg["resume"]
    if not wait_for_rex():
        yield False, "the Rex server did not answer in 300 s"
        return
    if not os.path.isfile(snapshot):
        yield False, f"no snapshot at {snapshot}"
        return
    for argv in r.get("before", []):
        done = subprocess.run(argv, capture_output=True, text=True, check=False)
        log("before", " ".join(argv), "exit", done.returncode)
    live = running_sessions()
    for chat in order(load(snapshot), r.get("first", [])):
        title = chat["title"]
        if (only and title not in only) or title in skip:
            continue
        if chat["session"] in live:
            yield True, f"{title}: already running; not resumed"
            continue
        cwd = chat["cwd"] or cfg["workdir"]
        work, label = place(title, r.get("layout", {}))
        placeholder = []
        target = into
        if not target:
            target, placeholder = session_for(work, cwd)
        out = core.rex("window", "new", "-s", target, label, "--focus=false", "-c", cwd, "--json")
        found = BLOCK.search(out.stdout)
        if not found:
            yield False, f"{title}: window failed: {out.stderr.strip()}"
            continue
        core.rex("send", "-s", target, "--submit", "-b", found.group(0), command(chat, r.get("base_flags", []), cfg["commands"]))
        log("resumed", title, found.group(0))
        for window in placeholder:  # the empty shell a fresh session starts with
            core.rex("window", "close", window, "-s", target)
        if label == "main":  # a work's main chat is its first window
            core.rex("window", "move", "-s", target, label, "--index", "1")
        yield True, f"{title}: resumed in {found.group(0)}"
        time.sleep(3)  # let each chat start before the next one loads the machine
