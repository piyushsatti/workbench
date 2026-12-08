"""snapshot: record which Claude chats are running, so `pi-ops resume` can bring them back after a boot.

Run by the pi-ops-snapshot timer every 2 minutes. Writes <state_dir>/chats.json: a list of
{session, title, cwd, flags}. Never writes an empty list: a shutdown in progress would otherwise wipe it.
"""

import glob
import json
import os

# Flags that take a value and are kept for the resume (the title and Remote Control are handled apart).
VALUED = {"--model", "--effort", "--advisor", "--permission-mode", "-n", "--name", "--remote-control"}


def parse(argv, session):
    """Return the snapshot entry for one claude command line, or None when it is not an interactive claude.

    ``--remote-control`` keeps its place as ``@TITLE@``, filled with the title at resume time.
    """
    if not argv or os.path.basename(argv[0]) != "claude":
        return None
    flags, title, i = [], None, 1
    while i < len(argv):
        a = argv[i]
        if a in VALUED and i + 1 < len(argv):
            if a in ("-n", "--name"):
                title = argv[i + 1]
            elif a == "--remote-control":
                flags += [a, "@TITLE@"]
            else:
                flags += [a, argv[i + 1]]
            i += 2
        elif a in ("--resume", "-r"):
            i += 2
        else:
            i += 1
    return {"session": session, "title": title or session[:8], "flags": flags}


def running(sessions_dir="~/.claude/sessions", proc="/proc"):
    """Return the snapshot entries of the interactive claude chats running now, sorted by title."""
    chats = []
    for path in glob.glob(os.path.join(os.path.expanduser(sessions_dir), "*.json")):
        try:
            with open(path, encoding="utf8") as handle:
                info = json.load(handle)
            with open(f"{proc}/{info['pid']}/cmdline", "rb") as handle:
                argv = [a.decode() for a in handle.read().split(b"\0") if a]
            cwd = os.readlink(f"{proc}/{info['pid']}/cwd")
        except (OSError, ValueError, KeyError):
            continue
        if info.get("kind") != "interactive":
            continue
        entry = parse(argv, info["sessionId"])
        if entry:
            entry["cwd"] = cwd
            chats.append(entry)
    return sorted(chats, key=lambda c: c["title"])


def write(chats, out):
    """Write the snapshot atomically; return False (and write nothing) when the list is empty."""
    if not chats:
        return False
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf8") as handle:
        json.dump(chats, handle, indent=1)
    os.replace(tmp, out)
    return True
