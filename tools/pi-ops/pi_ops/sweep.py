"""sweep: keep chat titles right (rename) and list stale chats (stale; archives nothing).

rename: for each block, when the chat is idle, send /rename with its title; the
title comes from a JSON map the caller gives ({block: title}).
stale: lists Claude chats under ~/.claude/projects untouched for N days; read-only.
"""

import glob
import os
import time

from . import core


def rename(mapping, log):
    """Rename each block to its mapped title; return result lines."""
    out = []
    for block, title in mapping.items():
        try:
            core.protect(block)
        except core.Held as why:
            out.append(f"{block}: {why}")
            continue
        if not core.wait_for(block, core.turn_ended(block), 1800):
            out.append(f"{block}: not idle in 1800 s; not renamed")
            continue
        ok, why = core.send(block, f"/rename {title}", log=log)
        out.append(f"{block}: {'renamed to ' + title if ok else 'held: ' + why}")
    return out


def stale(days):
    """Return (mtime, path) of Claude chat transcripts untouched for ``days`` days."""
    cutoff = time.time() - days * 86400
    rows = []
    for path in glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl")):
        mtime = os.path.getmtime(path)
        if mtime < cutoff:
            rows.append((mtime, path))
    return sorted(rows)
