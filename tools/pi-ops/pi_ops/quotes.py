"""quotes: run a quote checker for one work, without editing the checker.

The checker is a Python script with a ``main()`` and module-level ``GRAPH``,
``INVENTORY``, ``OUT_DIR``, ``PROJECTS``, ``EXPLICIT`` (rec -> transcript paths)
and ``read_inventory()`` (title -> transcript path). It may name transcripts by
the paths they had on another machine; this wrapper loads it read-only (no
bytecode written beside it) and overrides those names from the config's
``quotes`` block:

- graph and inventory: the configured files;
- transcripts: a path under ``remap_from`` is mapped to the file with the same
  session id (uuid) under ``projects``; one not found is reported as missing,
  not skipped;
- output: <state_dir>/quotes/.

Usage: pi-ops quotes [--work WORK] [--rec REC]. The checker never overwrites an output.
"""

import glob
import importlib.util
import os
import re
import sys

from . import core

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def load_checker(path):
    """Import the checker without writing bytecode beside it."""
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("quotes_verify", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def remap(path, remap_from, projects):
    """Map a transcript path written on another machine to the local file with the same session id."""
    if not remap_from or not path.startswith(remap_from):
        return path
    found = UUID.search(os.path.basename(path))
    if not found:
        return path
    hits = glob.glob(f"{projects}/*/{found.group(0)}.jsonl")
    return hits[0] if hits else f"{projects}/_missing/{os.path.basename(path)}"


def run(work, rec, log):
    """Run the checker for one work (and optional rec); return (ok, line)."""
    q = core.cfg()["quotes"]
    if not q.get("checker") or not os.path.isfile(q["checker"]):
        return False, "no quote checker configured (quotes.checker in the pi-ops config)"
    out_dir = os.path.join(core.cfg()["state_dir"], "quotes")
    os.makedirs(out_dir, exist_ok=True)
    mod = load_checker(q["checker"])
    mod.GRAPH = q["graph"]
    mod.INVENTORY = q["inventory"]
    mod.OUT_DIR = out_dir
    mod.PROJECTS = q["projects"]

    def local(path):
        return remap(path, q["remap_from"], q["projects"])

    mod.EXPLICIT = {k: [local(p) for p in v] for k, v in getattr(mod, "EXPLICIT", {}).items()}
    original = mod.read_inventory
    mod.read_inventory = lambda: {title: local(path) for title, path in original().items()}
    argv = ["quotes_verify.py", "--graph", q["graph"]]
    if work:
        argv += ["--work", work]
    if rec:
        argv += ["--rec", rec]
    sys.argv = argv
    log("quotes argv", " ".join(argv))
    try:
        code = mod.main()
    except SystemExit as stop:
        return False, f"checker stopped: {stop}"
    return code == 0, f"checker finished; output under {out_dir}"
