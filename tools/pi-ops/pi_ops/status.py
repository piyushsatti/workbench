"""status: one screen of each work's waiting items, read from its status file.

Reads <status_dir>/*-status.md and prints each file's "Waiting on the user" section,
in file-name order. It messages no chat and writes nothing.
"""

import glob
import os

from . import core


def waiting_items():
    """Return a list of (work, [waiting lines]) for each status file that has a waiting section."""
    out = []
    for path in sorted(glob.glob(f"{core.cfg()['status_dir']}/*-status.md")):
        with open(path, encoding="utf8") as handle:
            text = handle.read()
        if "## Waiting on the user" not in text:
            continue
        part = text.split("## Waiting on the user", 1)[1].split("\n## ", 1)[0]
        items = [l.strip() for l in part.splitlines() if l.strip()]
        name = os.path.basename(path)[: -len("-status.md")]
        out.append((name, items))
    return out
