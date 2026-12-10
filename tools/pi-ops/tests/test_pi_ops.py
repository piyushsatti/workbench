"""pi-ops: one test class per command, plus the config and the shared core. Rex is never called: core.rex,
core.rex_json and the sends are replaced with fakes. The live checks (start, restart, compact on a test chat) are
recorded in VERIFIED.md.

Run from the repo root: uv run python -B -m unittest discover -s tools/pi-ops/tests
"""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pi_ops import (
    broadcast,
    compact,
    config,
    core,
    harness,
    helper,
    quotes,
    restart,
    resume,
    snapshot,
    status,
    sweep,
    watch,
)

BLOCK = "block:11111111-1111-1111-1111-111111111111"
OTHER = "block:22222222-2222-2222-2222-222222222222"


def completed(stdout="", returncode=0):
    return subprocess.CompletedProcess([], returncode, stdout, "")


class Base(unittest.TestCase):
    """Each test gets its own config: a temporary state folder and status folder, nothing protected."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        (self.dir / "sessions").mkdir()
        path = self.dir / "config.json"
        path.write_text(json.dumps({"workdir": str(self.dir), "state_dir": str(self.dir / "state"),
                                    "host": "box", "protected": [OTHER], "pane_check": ""}))
        core.CONFIG = config.load(str(path), environ={})
        core.SESSION = ""
        self.addCleanup(setattr, core, "CONFIG", None)
        self.log = core.Log("test", quiet=True)


class ConfigTests(unittest.TestCase):
    def test_defaults_without_a_file(self):
        cfg = config.load("/nonexistent/config.json", environ={})
        self.assertEqual(cfg["workdir"], os.path.expanduser("~"))
        self.assertEqual(cfg["status_dir"], os.path.expanduser("~/sessions"))
        self.assertEqual(cfg["state_dir"], os.path.expanduser("~/.local/state/pi-ops"))
        self.assertTrue(cfg["record_file"].endswith("pending-records.jsonl"))
        self.assertTrue(cfg["host"])
        self.assertEqual(cfg["protected"], set())

    def test_file_overlays_and_env_adds_protected(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            json.dump({"workdir": "/w", "resume": {"first": ["a:b"]}, "protected": ["x"]}, handle)
        self.addCleanup(os.unlink, handle.name)
        cfg = config.load(handle.name, environ={"PI_OPS_PROTECTED": "y,z"})
        self.assertEqual(cfg["status_dir"], "/w/sessions")
        self.assertEqual(cfg["resume"]["first"], ["a:b"])
        self.assertEqual(cfg["resume"]["base_flags"], [])  # nested defaults survive a partial block
        self.assertEqual(cfg["protected"], {"x", "y", "z"})

    def test_say_prefixes_the_speaker(self):
        self.assertEqual(config.say({"speaker": "This is the lead."}, "Hello."), "This is the lead. Hello.")
        self.assertEqual(config.say({"speaker": ""}, "Hello."), "Hello.")

    def test_the_example_config_loads(self):
        cfg = config.load(str(ROOT / "config.example.json"), environ={})
        self.assertEqual(cfg["resume"]["layout"]["box:main"], ["box", "main"])


class CoreTests(Base):
    def screen(self, *lines):
        return mock.patch.object(core, "rex", return_value=completed("\n".join(lines)))

    def test_draft_drops_dim_suggestions_and_reads_typed_text(self):
        with self.screen("● done", "─" * 20, "❯ \x1b[2mTry something\x1b[0m", "─" * 20):
            self.assertEqual(core.draft(BLOCK), "")
        with self.screen("─" * 20, "❯ half a\x1b[1Cmessage", "─" * 20):
            self.assertEqual(core.draft(BLOCK), "half a message")

    def test_protected_blocks_are_refused(self):
        with self.assertRaises(core.Held):
            core.protect(OTHER)
        core.protect(BLOCK)

    def test_chat_status_ignores_background_tasks(self):
        records = {"records": [{"app": "claude-code", "id": "t1", "state": "working", "owner": {"pid": 7}},
                               {"app": "claude-code", "state": "done", "owner": {"pid": 7}}]}
        with mock.patch.object(core, "rex_json", return_value=records):
            self.assertEqual(core.chat_status(BLOCK), {"state": "done", "pid": 7, "harness": "claude"})
            self.assertTrue(core.background_busy(BLOCK, 7))

    def test_chat_status_names_the_harness(self):
        for app, name in (("grok", "grok"), ("antigravity", "agy")):
            records = {"records": [{"app": app, "state": "idle", "owner": {"pid": 9}}]}
            with mock.patch.object(core, "rex_json", return_value=records):
                self.assertEqual(core.chat_status(BLOCK), {"state": "idle", "pid": 9, "harness": name})
        with mock.patch.object(core, "rex_json", return_value={"records": [{"app": "vim", "state": "idle"}]}):
            self.assertIsNone(core.chat_status(BLOCK))

    def test_draft_reads_the_grok_box(self):
        top, bottom = "  ╭" + "─" * 20 + "╮", "  ╰" + "─" * 10 + " Grok 4.7 ─╯"
        with self.screen(top, "  │ ❯" + " " * 18 + "│", bottom, "", "  Shift+Tab:mode  │  Ctrl+.:shortcuts"):
            self.assertEqual(core.draft(BLOCK, "grok"), "")
        with self.screen(top, "  │ ❯ typed draft" + " " * 6 + "│", bottom):
            self.assertEqual(core.draft(BLOCK, "grok"), "typed draft")
        with self.screen(top, "  │ ❯ line one     │", "  │   line two     │", bottom):
            self.assertEqual(core.draft(BLOCK, "grok"), "line one\n   line two")

    def test_draft_reads_the_agy_box_and_drops_its_grey_placeholder(self):
        rule = "─" * 30
        with self.screen("> Reply with ok.", "", "  ok", rule,
                         "\x1b[0m\x1b[38;5;12m>\x1b[0m \x1b[0m\x1b[38;5;8mAuto mode: edits auto-approved\x1b[0m",
                         "\x1b[0m\x1b[38;5;8m" + rule + "\x1b[0m",
                         "\x1b[0m\x1b[38;5;8m? for shortcuts\x1b[23C\x1b[0m\x1b[38;5;3mauto\x1b[0m"):
            self.assertEqual(core.draft(BLOCK, "agy"), "")
        with self.screen(rule, "\x1b[0m\x1b[38;5;12m>\x1b[0m typed draft", rule):
            self.assertEqual(core.draft(BLOCK, "agy"), "typed draft")

    def test_a_blocked_chat_holds_a_send(self):
        with mock.patch.object(core, "chat_status", return_value={"state": "blocked", "pid": 1, "harness": "grok"}):
            self.assertEqual(core.prompt_showing(BLOCK), "the chat is blocked at a prompt")

    def test_form_markers_hold_a_send(self):
        with self.screen("Do you want to proceed?", "❯ 1. Yes"):
            self.assertEqual(core.prompt_showing(BLOCK), "a question form is showing")

    def test_send_is_held_when_not_idle_and_uses_plain_rex_without_a_guard(self):
        with mock.patch.object(core, "state_of", return_value="working"):
            self.assertEqual(core.send(BLOCK, "hi"), (False, "chat is working, not idle"))
        with mock.patch.object(core, "state_of", return_value="idle"), \
                mock.patch.object(core, "draft", return_value=""), \
                mock.patch.object(core, "prompt_showing", return_value=""), \
                mock.patch("subprocess.run", return_value=completed()) as run:
            self.assertEqual(core.send(BLOCK, "hi"), (True, ""))
            self.assertEqual(run.call_args[0][0], ["rex", "send", "--submit", "-b", BLOCK, "hi"])

    def test_a_named_session_is_passed_on(self):
        core.SESSION = "sess"
        self.assertEqual(core.session_args(), ["-s", "sess"])

    def test_log_file_lives_in_the_state_folder(self):
        log = core.Log("tool")
        log("line")
        self.assertTrue(log.path.startswith(str(self.dir / "state" / "logs")))
        self.assertIn("line", Path(log.path).read_text())


class CompactTests(Base):
    def test_long_focus_is_refused_before_anything_is_sent(self):
        ok, line = compact.run(BLOCK, "x" * 401, "go on", None, self.log)
        self.assertFalse(ok)
        self.assertIn("limit is 400", line)

    def test_protected_chat_is_not_compacted(self):
        with self.assertRaises(core.Held):
            compact.run(OTHER, "f", "c", None, self.log)

    def test_compact_then_continuation_queued_behind_it(self):
        sent = []

        def fake_send(block, text, log=None, need_idle=True, submit=True):
            sent.append((text, need_idle))
            return True, ""
        events = mock.MagicMock()
        with mock.patch.object(core, "wait_for", return_value=True), \
                mock.patch.object(core, "Events", return_value=events), \
                mock.patch.object(core, "send", fake_send), \
                mock.patch.object(core, "own_state_events", return_value={"state": "working"}), \
                mock.patch.object(core, "state_of", return_value="idle"), \
                mock.patch.object(compact, "_transcript_has", return_value=True):
            ok, line = compact.run(BLOCK, "keep the plan", "carry on with step 3", None, self.log)
        self.assertTrue(ok, line)
        self.assertEqual(sent, [("/compact keep the plan", True), ("carry on with step 3", False)])
        events.close.assert_called_once()


class CompactHarnessTests(Base):
    def test_compact_refuses_other_harnesses(self):
        with mock.patch.object(core, "chat_status", return_value={"state": "idle", "pid": 1, "harness": "grok"}):
            ok, line = compact.run(BLOCK, "f", "c", None, self.log)
        self.assertFalse(ok)
        self.assertIn("Claude Code chats only", line)


class RestartTests(Base):
    def test_resume_argv_keeps_flags_and_replaces_the_session(self):
        argv = ["claude", "-n", "box:x", "--model", "opus", "--resume", "old", "--effort", "high"]
        self.assertEqual(restart.resume_argv(argv, "new"),
                         ["claude", "-n", "box:x", "--model", "opus", "--effort", "high", "--resume", "new"])
        self.assertEqual(restart.resume_argv(argv, "new", model="haiku"),
                         ["claude", "-n", "box:x", "--effort", "high", "--resume", "new", "--model", "haiku"])

    def test_resume_argv_drops_fork_session(self):
        argv = ["claude", "--resume", "parent", "--fork-session", "-n", "box:x"]
        self.assertEqual(restart.resume_argv(argv, "child"), ["claude", "-n", "box:x", "--resume", "child"])

    def test_session_id_from_the_session_file_first(self):
        sessions = self.dir / ".claude" / "sessions"
        sessions.mkdir(parents=True)
        (sessions / "7.json").write_text(json.dumps({"sessionId": "child"}))
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}):
            self.assertEqual(restart.session_id_of(7, ["claude", "--resume", "parent", "--fork-session"]), "child")
            self.assertEqual(restart.session_id_of(8, ["claude", "--resume", "abc"]), "abc")
            self.assertEqual(restart.session_id_of(8, ["claude"]), "")

    def test_no_live_process_is_reported(self):
        with mock.patch.object(core, "chat_status", return_value=None):
            ok, line = restart.run(BLOCK, None, None, None, self.log)
        self.assertFalse(ok)
        self.assertIn("no live Claude process", line)

    def test_resume_command_keeps_workdb_work(self):
        line = restart.resume_command("/w d", ["/opt/grok", "-s", "X"], "X", name="grok", env={"WORKDB_WORK": "docs"})
        self.assertEqual(line, "cd '/w d' && WORKDB_WORK=docs /opt/grok -r X")


class HarnessTests(Base):
    def test_harness_from_the_process(self):
        self.assertEqual(harness.of_argv(["/home/u/.grok/bin/grok"]).name, "grok")
        self.assertEqual(harness.of_argv(["grok"]).name, "grok")
        self.assertEqual(harness.of_argv(["x"], "/home/u/.grok/downloads/grok-linux-x86_64").name, "grok")
        self.assertEqual(harness.of_argv(["/home/u/.local/bin/agy"]).name, "agy")
        self.assertEqual(harness.of_argv(["claude", "-n", "t"]).name, "claude")
        self.assertIsNone(harness.of_argv(["node", "x"]))
        self.assertIsNone(harness.of_argv(["/usr/bin/grok-bot"], "/opt/Grok Bot/grok-bot"))

    def test_headless_runs_are_not_chats(self):
        self.assertFalse(harness.get("agy").interactive(["agy", "-p", "hi"]))
        self.assertFalse(harness.get("grok").interactive(["grok", "--single", "hi"]))
        self.assertTrue(harness.get("grok").interactive(["grok", "-s", "X"]))

    def test_grok_resume_drops_session_flags_and_the_prompt(self):
        g = harness.get("grok")
        argv = ["/opt/grok", "-s", "X", "--model", "grok-4.7", "--always-approve", "start here"]
        self.assertEqual(harness.resume_argv(g, argv, "X"), ["/opt/grok", "--model", "grok-4.7", "--always-approve", "-r", "X"])
        argv = ["grok", "-r", "PARENT", "--fork-session"]
        self.assertEqual(harness.resume_argv(g, argv, "CHILD", effort="high"),
                         ["grok", "-r", "CHILD", "--reasoning-effort", "high"])

    def test_agy_resume_keeps_its_flags(self):
        a = harness.get("agy")
        argv = ["/home/u/.local/bin/agy", "--model", "m", "-r", "old", "--remote-control"]
        self.assertEqual(harness.resume_argv(a, argv, "new"),
                         ["/home/u/.local/bin/agy", "--model", "m", "--remote-control", "--conversation", "new"])

    def test_grok_session_from_its_active_list(self):
        (self.dir / ".grok").mkdir()
        (self.dir / ".grok/active_sessions.json").write_text(json.dumps([{"session_id": "own", "pid": 5}]))
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}):
            self.assertEqual(harness.get("grok").session_id(5, ["grok", "-r", "PARENT", "--fork-session"]), "own")
            self.assertEqual(harness.get("grok").session_id(6, ["grok", "-r", "PARENT", "--fork-session"]), "")
            self.assertEqual(harness.get("grok").session_id(6, ["grok", "-s", "SET"]), "SET")
            self.assertEqual(harness.get("grok").session_id(6, ["grok", "-r", "ID"]), "ID")

    def test_agy_session_from_its_open_conversation(self):
        sid = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
        fd = self.dir / "proc/7/fd"
        fd.mkdir(parents=True)
        os.symlink(f"/home/u/.gemini/antigravity-cli/presence/{sid}.lock", fd / "9")
        os.symlink("/dev/pts/3", fd / "0")
        self.assertEqual(harness.get("agy").session_id(7, ["agy"], str(self.dir / "proc")), sid)
        self.assertEqual(harness.get("agy").session_id(8, ["agy"], str(self.dir / "proc")), "")


class HelperTests(Base):
    def test_start_command_per_harness(self):
        self.assertEqual(helper.start_command("claude", "docs", "opus"), "claude -n box:docs --model opus")
        self.assertEqual(helper.start_command("grok", "docs", session="S"), "WORKDB_WORK=docs grok -s S")
        self.assertEqual(helper.start_command("agy", "docs", effort="high", main=True),
                         "WORKDB_WORK=docs agy --effort high --remote-control")
        with self.assertRaises(ValueError):
            helper.start_command("other", "docs")

    def test_title_uses_the_configured_host(self):
        self.assertEqual(helper.title_of("docs"), "box:docs")

    def test_start_sends_the_command_then_the_brief_pointer(self):
        brief = self.dir / "brief.md"
        brief.write_text("do it")
        core.CONFIG["speaker"] = "This is the lead."
        sent = []
        with mock.patch.object(core, "start_window", return_value=(BLOCK, "w1")) as window, \
                mock.patch.object(core, "Events", return_value=mock.MagicMock()), \
                mock.patch.object(core, "send", lambda b, t, log=None, need_idle=True: (sent.append(t), (True, ""))[1]), \
                mock.patch.object(core, "wait_launch", return_value=("ready", "")):
            ok, line, _ = helper.start("docs", str(brief), "haiku", None, False, self.log)
        self.assertTrue(ok, line)
        self.assertEqual(window.call_args[0], ("box:docs", str(self.dir)))
        self.assertEqual(sent[0], "claude -n box:docs --model haiku")
        self.assertTrue(sent[1].startswith(f"This is the lead. Your brief is in {brief}."))
        record = json.loads(Path(core.cfg()["record_file"]).read_text())
        self.assertEqual(record["kind"], "session-started")

    def test_main_thread_gets_remote_control(self):
        brief = self.dir / "brief.md"
        brief.write_text("do it")
        sent = []
        with mock.patch.object(core, "start_window", return_value=(BLOCK, "w1")), \
                mock.patch.object(core, "Events", return_value=mock.MagicMock()), \
                mock.patch.object(core, "send", lambda b, t, log=None, need_idle=True: (sent.append(t), (True, ""))[1]), \
                mock.patch.object(core, "wait_launch", return_value=("ready", "")):
            helper.start("docs", str(brief), None, None, True, self.log)
        self.assertEqual(sent[0], "claude -n box:docs --remote-control box:docs")

    def test_start_stops_at_a_form(self):
        brief = self.dir / "brief.md"
        brief.write_text("x")
        with mock.patch.object(core, "start_window", return_value=(BLOCK, "w1")), \
                mock.patch.object(core, "Events", return_value=mock.MagicMock()), \
                mock.patch.object(core, "send", return_value=(True, "")) as send, \
                mock.patch.object(core, "close_window", return_value=True) as close, \
                mock.patch.object(core, "wait_launch", return_value=("form", "a permission or trust prompt is showing")):
            ok, line, _ = helper.start("docs", str(brief), None, None, False, self.log)
        self.assertFalse(ok)
        self.assertIn("stopped at a form", line)
        self.assertIn("window closed", line)
        close.assert_called_once_with("w1")
        self.assertEqual(send.call_count, 1)  # the brief pointer was never sent
        self.assertFalse(Path(core.cfg()["record_file"]).exists())

    def test_failed_start_says_when_its_window_stays(self):
        brief = self.dir / "brief.md"
        brief.write_text("x")
        with mock.patch.object(core, "start_window", return_value=(BLOCK, "w1")), \
                mock.patch.object(core, "Events", return_value=mock.MagicMock()), \
                mock.patch.object(core, "send", return_value=(True, "")), \
                mock.patch.object(core, "close_window", return_value=False), \
                mock.patch.object(core, "wait_launch", return_value=("timeout", "")):
            ok, line, _ = helper.start("docs", str(brief), None, None, False, self.log)
        self.assertFalse(ok)
        self.assertIn("window w1 could NOT be closed", line)

    def test_started_chat_is_closed_when_the_brief_is_held(self):
        brief = self.dir / "brief.md"
        brief.write_text("x")
        with mock.patch.object(core, "start_window", return_value=(BLOCK, "w1")), \
                mock.patch.object(core, "Events", return_value=mock.MagicMock()), \
                mock.patch.object(core, "send", side_effect=[(True, ""), (False, "the input box holds typed text")]), \
                mock.patch.object(core, "close_window", return_value=True) as close, \
                mock.patch.object(core, "wait_launch", return_value=("ready", "")):
            ok, line, _ = helper.start("docs", str(brief), None, None, False, self.log)
        self.assertFalse(ok)
        self.assertIn("brief pointer held", line)
        close.assert_called_once_with("w1")

    def test_launch_waits_out_a_notice_that_clears(self):
        # agy's news banner after an update reads as blocked, then the chat is idle
        states = iter(["blocked", "blocked", "idle"])
        ev = mock.MagicMock()
        with mock.patch.object(core, "state_of", lambda b: next(states)), \
                mock.patch.object(core, "prompt_showing", return_value="the chat is blocked at a prompt"):
            self.assertEqual(core.wait_launch(BLOCK, ev, 60, settle=30), ("ready", ""))

    def test_launch_stops_at_a_form_that_stays(self):
        clock = iter(range(0, 1000, 10))
        with mock.patch.object(core, "state_of", return_value="blocked"), \
                mock.patch.object(core, "prompt_showing", return_value="the chat is blocked at a prompt"), \
                mock.patch.object(core.time, "monotonic", lambda: next(clock)):
            self.assertEqual(core.wait_launch(BLOCK, mock.MagicMock(), 180, settle=30),
                             ("form", "the chat is blocked at a prompt"))

    def test_launch_reports_a_form_still_showing_at_the_deadline(self):
        clock = iter(range(0, 1000, 10))
        with mock.patch.object(core, "state_of", return_value="blocked"), \
                mock.patch.object(core, "prompt_showing", return_value="a question form is showing"), \
                mock.patch.object(core.time, "monotonic", lambda: next(clock)):
            self.assertEqual(core.wait_launch(BLOCK, mock.MagicMock(), 25, settle=30),
                             ("form", "a question form is showing"))

    def test_close_needs_a_folded_status_file(self):
        with mock.patch.object(core, "chat_status", return_value={"state": "done", "pid": 1}):
            ok, line = helper.close(BLOCK, "docs", self.log)
        self.assertFalse(ok)
        self.assertIn("does not record the fold", line)

    def test_worktree_reason_outside_git_is_empty(self):
        self.assertEqual(helper.worktree_reason(str(self.dir)), "")

    def test_worktree_reason_checks_only_the_helpers_paths(self):
        repo = self.dir / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        (repo / "mine").mkdir()
        (repo / "mine" / "a.txt").write_text("x")
        (repo / "other.txt").write_text("y")
        self.assertIn("whole repo", helper.worktree_reason(str(repo)))
        self.assertIn("uncommitted", helper.worktree_reason(str(repo), ["mine"]))
        self.assertIn("uncommitted", helper.worktree_reason(str(repo / "mine")))


class BroadcastTests(Base):
    def test_message_carries_the_rule_and_its_time(self):
        core.CONFIG["speaker"] = "This is the lead."
        text = broadcast.message("Reply in short lines.", "2026-12-07T06:00Z")
        self.assertTrue(text.startswith("This is the lead. New rule from the user (given 2026-12-07T06:00Z)"))
        self.assertIn("change nothing else", text)

    def test_protected_and_held_chats_are_not_ticked(self):
        with mock.patch.object(core, "Events", return_value=mock.MagicMock()), \
                mock.patch.object(core, "send", return_value=(False, "chat is working, not idle")):
            results = broadcast.run([OTHER, BLOCK], "rule", "now", False, self.log)
        self.assertEqual([r[1] for r in results], [False, False])
        self.assertIn("protected", results[0][2])
        self.assertIn("held", results[1][2])

    def test_a_title_is_resolved_to_its_pane_and_session(self):
        seen = []

        def fake_send(block, text, log=None, need_idle=True, submit=True):
            seen.append((core.SESSION, block))
            return False, "chat is working, not idle"

        panes = {"box:alpha": [("session:a", BLOCK)], "box:twin": [("session:a", BLOCK), ("session:b", "block:9")]}
        with mock.patch.object(core, "Events", return_value=mock.MagicMock()), \
                mock.patch.object(core, "panes_by_title", return_value=panes) as lookup, \
                mock.patch.object(core, "send", side_effect=fake_send):
            results = broadcast.run(["box:alpha", "box:twin", "box:alpha"], "rule", "now", False, self.log)
        self.assertEqual(seen, [("session:a", BLOCK), ("session:a", BLOCK)])
        self.assertEqual(results[0][0], f"box:alpha ({BLOCK})")
        self.assertIn("2 running chats are titled", results[1][2])
        self.assertEqual(lookup.call_count, 1)
        self.assertEqual(core.SESSION, "")

    def test_an_unknown_name_is_reported_and_a_wrong_pane_id_too(self):
        with mock.patch.object(core, "Events", return_value=mock.MagicMock()), \
                mock.patch.object(core, "panes_by_title", return_value={}), \
                mock.patch.object(core, "state_of", return_value="none"):
            results = broadcast.run(["box:nobody", "block:gone"], "rule", "now", False, self.log)
        self.assertEqual(results[0][:2], ("box:nobody", False))
        self.assertIn("no running chat is titled 'box:nobody'", results[0][2])
        self.assertIn("no chat found in this pane", results[1][2])

    def test_a_short_pane_id_with_a_chat_is_passed_on(self):
        with mock.patch.object(core, "Events", return_value=mock.MagicMock()), \
                mock.patch.object(core, "panes_by_title", return_value={}), \
                mock.patch.object(core, "state_of", return_value="idle"), \
                mock.patch.object(core, "send", return_value=(False, "a question form is showing")) as send:
            results = broadcast.run(["c0159"], "rule", "now", False, self.log)
        self.assertEqual(send.call_args[0][0], "c0159")
        self.assertEqual(results[0][:2], ("c0159", False))

    def test_titles_come_from_the_chats_of_every_session(self):
        answers = {("session", "list", "--json"): {"sessions": [{"session_id": "session:a"}, {"session_id": "session:b"}]},
                   ("block", "ls", "-s", "session:a", "--json"): {"blocks": [{"block_id": BLOCK}, {"block_id": "block:sh"}]},
                   ("block", "ls", "-s", "session:b", "--json"): {"blocks": [{"block_id": "block:9"}]},
                   ("block", "call", "-s", "session:a", "-b", BLOCK, "program_status"):
                       {"records": [{"app": "claude-code", "state": "idle", "owner": {"pid": 11}},
                                    {"app": "claude-code", "id": "task", "state": "working", "owner": {"pid": 11}}]},
                   ("block", "call", "-s", "session:a", "-b", "block:sh", "program_status"): {"records": []},
                   ("block", "call", "-s", "session:b", "-b", "block:9", "program_status"):
                       {"records": [{"app": "claude-code", "state": "done", "owner": {"pid": 12}}]}}
        with mock.patch.object(core, "rex_json", side_effect=lambda *a, **k: answers.get(a)), \
                mock.patch.object(core, "chat_title", side_effect=lambda pid, name: {11: "box:alpha", 12: ""}[pid]):
            self.assertEqual(core.panes_by_title(), {"box:alpha": [("session:a", BLOCK)]})

    def test_a_claude_chat_title_is_read_from_its_session_file(self):
        (self.dir / "12.json").write_text(json.dumps({"pid": 12, "name": "box:alpha"}))
        self.assertEqual(core.chat_title(12, "claude", sessions_dir=str(self.dir)), "box:alpha")
        self.assertEqual(core.chat_title(13, "claude", sessions_dir=str(self.dir), proc=str(self.dir)), "")
        self.assertEqual(core.chat_title(None, "claude"), "")


class SweepTests(Base):
    def test_rename_sends_the_title(self):
        with mock.patch.object(core, "wait_for", return_value=True), \
                mock.patch.object(core, "send", return_value=(True, "")) as send:
            lines = sweep.rename({BLOCK: "box:docs", OTHER: "box:x"}, self.log)
        self.assertEqual(send.call_args[0][1], "/rename box:docs")
        self.assertIn("renamed to box:docs", lines[0])
        self.assertIn("protected", lines[1])

    def test_stale_lists_old_transcripts(self):
        projects = self.dir / ".claude/projects/p"
        projects.mkdir(parents=True)
        old, new = projects / "old.jsonl", projects / "new.jsonl"
        old.write_text("")
        new.write_text("")
        os.utime(old, (0, 0))
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}):
            rows = sweep.stale(14)
        self.assertEqual([p for _, p in rows], [str(old)])


class StatusTests(Base):
    def test_waiting_sections_are_read(self):
        (self.dir / "sessions/docs-status.md").write_text("# s\n## Waiting on the user\n- merge yes\n## Done\n- x\n")
        (self.dir / "sessions/quiet-status.md").write_text("# nothing waits\n")
        self.assertEqual(status.waiting_items(), [("docs", ["- merge yes"])])


class WatchTests(Base):
    def test_expected_text_finishes_the_watch(self):
        events = mock.MagicMock()
        with mock.patch.object(core, "Events", return_value=events), \
                mock.patch.object(core, "rex", return_value=completed("build ok\nMARKER")):
            verdict, _ = watch.run(BLOCK, "MARKER", 60, 120, self.log)
        self.assertEqual(verdict, "done")

    def test_a_still_screen_is_a_stall(self):
        events = mock.MagicMock()
        events.next_block_event.return_value = None
        clock = iter(range(0, 1000, 10))
        with mock.patch.object(core, "Events", return_value=events), \
                mock.patch.object(core, "rex", return_value=completed("same")), \
                mock.patch("time.monotonic", lambda: next(clock)):
            verdict, _ = watch.run(BLOCK, "", 20, 500, self.log)
        self.assertEqual(verdict, "stalled")


class QuotesTests(Base):
    def test_remap_by_session_id(self):
        projects = self.dir / "projects/p"
        projects.mkdir(parents=True)
        sid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        (projects / f"{sid}.jsonl").write_text("")
        far = f"/Users/me/.claude/projects/x/{sid}.jsonl"
        self.assertEqual(quotes.remap(far, "/Users/me/.claude/projects", str(self.dir / "projects")),
                         str(projects / f"{sid}.jsonl"))
        self.assertIn("_missing", quotes.remap(far.replace("aaaa", "ffff"), "/Users/me/.claude/projects",
                                               str(self.dir / "projects")))
        self.assertEqual(quotes.remap("/elsewhere/x.jsonl", "/Users/me", "/p"), "/elsewhere/x.jsonl")

    def test_no_checker_configured(self):
        ok, line = quotes.run("w", None, self.log)
        self.assertFalse(ok)
        self.assertIn("no quote checker", line)

    def test_checker_runs_with_overridden_paths(self):
        checker = self.dir / "checker.py"
        checker.write_text("GRAPH = INVENTORY = OUT_DIR = PROJECTS = None\nEXPLICIT = {}\n"
                           "def read_inventory():\n    return {}\n"
                           "def main():\n    import sys\n    print(GRAPH, sys.argv[1:])\n    return 0\n")
        core.CONFIG["quotes"].update({"checker": str(checker), "graph": "/g.cg"})
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            ok, _ = quotes.run("w-x", None, self.log)
        self.assertTrue(ok)
        self.assertIn("/g.cg ['--graph', '/g.cg', '--work', 'w-x']", buffer.getvalue())


class SnapshotTests(Base):
    def test_parse_keeps_flags_and_marks_remote_control(self):
        argv = ["/usr/bin/claude", "--resume", "old", "-n", "box:docs", "--model", "opus",
                "--remote-control", "box:docs", "--verbose"]
        self.assertEqual(snapshot.parse(argv, "sid"),
                         {"session": "sid", "title": "box:docs", "flags": ["--model", "opus", "--remote-control", "@TITLE@"]})
        self.assertIsNone(snapshot.parse(["node", "x"], "sid"))
        self.assertEqual(snapshot.parse(["claude"], "12345678-x")["title"], "12345678")

    def test_running_reads_live_interactive_chats(self):
        sessions, proc = self.dir / "sessions-claude", self.dir / "proc"
        sessions.mkdir()
        (proc / "42").mkdir(parents=True)
        (proc / "42/cmdline").write_bytes(b"claude\0-n\0box:docs\0")
        os.symlink(str(self.dir), proc / "42/cwd")
        (sessions / "42.json").write_text(json.dumps({"pid": 42, "sessionId": "sid", "kind": "interactive"}))
        (sessions / "43.json").write_text(json.dumps({"pid": 43, "sessionId": "gone", "kind": "interactive"}))
        self.assertEqual(snapshot.running(str(sessions), str(proc)),
                         [{"session": "sid", "title": "box:docs", "flags": [], "cwd": str(self.dir), "harness": "claude"}])

    def test_running_others_finds_grok_and_agy_chats_on_a_terminal(self):
        proc = self.dir / "proc"
        sid = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"

        def process(pid, argv, tty=True, extra=None):
            (proc / pid / "fd").mkdir(parents=True)
            (proc / pid / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
            os.symlink(str(self.dir), proc / pid / "cwd")
            os.symlink("/dev/pts/1" if tty else "/dev/null", proc / pid / "fd/0")
            for name, target in (extra or {}).items():
                os.symlink(target, proc / pid / "fd" / name)
        db = f"/h/.gemini/antigravity-cli/conversations/{sid}.db"
        process("10", ["/h/.local/bin/agy", "--model", "m"], extra={"7": db})
        process("11", ["agy", "-p", "hi"], extra={"7": db})
        process("12", ["/h/.grok/bin/grok", "-s", "G"])
        process("13", ["/h/.grok/bin/grok", "-s", "H"], tty=False)
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}):
            chats = sorted(snapshot.running_others(str(proc), host="box"), key=lambda c: c["harness"])
        self.assertEqual(chats, [
            {"session": sid, "title": "agy:aaaaaaaa", "flags": ["--model", "m"], "cwd": str(self.dir), "harness": "agy"},
            {"session": "G", "title": "grok:G", "flags": [], "cwd": str(self.dir), "harness": "grok"}])

    def test_an_empty_list_never_overwrites(self):
        out = str(self.dir / "state/chats.json")
        self.assertTrue(snapshot.write([{"session": "s"}], out))
        self.assertFalse(snapshot.write([], out))
        self.assertEqual(json.loads(Path(out).read_text()), [{"session": "s"}])


class ResumeTests(Base):
    def snapshot_file(self, chats):
        path = self.dir / "chats.json"
        path.write_text(json.dumps(chats))
        return str(path)

    def test_load_splits_remote_control_and_drops_duplicates(self):
        path = self.snapshot_file([
            {"session": "a", "title": "box:main", "flags": ["--model", "opus", "--remote-control", "@TITLE@"], "cwd": "/w"},
            {"session": "a", "title": "box:dup", "flags": []},
            {"session": "b", "title": "box:docs", "flags": ["--effort", "high"]}])
        chats = resume.load(path)
        self.assertEqual([c["title"] for c in chats], ["box:main", "box:docs"])
        self.assertEqual(chats[0]["flags"], ["--model", "opus"])
        self.assertTrue(chats[0]["rc"])
        self.assertEqual(chats[1]["cwd"], "")

    def test_order_puts_first_then_remote_control(self):
        chats = [{"title": "box:z", "rc": False}, {"title": "box:y", "rc": True}, {"title": "box:x", "rc": False}]
        self.assertEqual([c["title"] for c in resume.order(chats, ["box:x"])], ["box:x", "box:y", "box:z"])

    def test_command_adds_base_flags_once_and_remote_control(self):
        chat = {"session": "a", "title": "box:main", "flags": ["--permission-mode", "auto", "--model", "opus"], "rc": True}
        self.assertEqual(resume.command(chat, ["--permission-mode", "auto"]),
                         "claude --resume a --model opus --permission-mode auto -n box:main --remote-control box:main")

    def test_command_for_grok_and_agy(self):
        chat = {"session": "G", "title": "box:docs", "flags": ["--model", "grok-4.7"], "rc": False,
                "harness": "grok", "env": {"WORKDB_WORK": "docs"}}
        self.assertEqual(resume.command(chat, ["--permission-mode", "auto"], {"grok": "/h/.grok/bin/grok"}),
                         "WORKDB_WORK=docs /h/.grok/bin/grok --model grok-4.7 -r G")
        chat = {"session": "A", "title": "agy:A", "flags": [], "rc": False, "harness": "agy", "env": {}}
        self.assertEqual(resume.command(chat, []), "agy --conversation A")

    def test_place_uses_the_layout_or_the_work_part(self):
        self.assertEqual(resume.place("box:docs", {}), ("docs", "docs"))
        self.assertEqual(resume.place("box:main", {"box:main": ["box", "main"]}), ("box", "main"))
        self.assertEqual(resume.place("plain", {}), ("plain", "plain"))

    def test_run_skips_running_chats_and_resumes_the_rest(self):
        path = self.snapshot_file([{"session": "a", "title": "box:docs", "flags": [], "cwd": "/w"},
                                   {"session": "b", "title": "box:live", "flags": []}])
        calls = []

        def fake_rex(*args, timeout=60):
            calls.append(args)
            return completed(f"{{\"block_ids\": [\"{BLOCK}\"]}}")
        with mock.patch.object(core, "rex", fake_rex), \
                mock.patch.object(resume, "running_sessions", return_value={"b"}), \
                mock.patch("time.sleep"):
            lines = list(resume.run(path, "sess", [], [], self.log))
        self.assertEqual(lines, [(True, f"box:docs: resumed in {BLOCK}"), (True, "box:live: already running; not resumed")])
        window = next(c for c in calls if c[:2] == ("window", "new"))
        self.assertEqual(window, ("window", "new", "-s", "sess", "docs", "--focus=false", "-c", "/w", "--json"))
        send = next(c for c in calls if c[0] == "send")
        self.assertEqual(send[-1], "claude --resume a -n box:docs")

    def test_run_without_a_snapshot(self):
        with mock.patch.object(core, "rex", return_value=completed()):
            self.assertFalse(next(resume.run(str(self.dir / "none.json"), None, [], [], self.log))[0])


class EntryTests(unittest.TestCase):
    def run_entry(self, *args, env=None):
        return subprocess.run([sys.executable, "-I", str(ROOT / "bin/pi-ops"), *args], capture_output=True, text=True,
                              env=env, check=False)

    def test_help_lists_every_command(self):
        out = self.run_entry("--help").stdout
        for name in ("compact", "helper", "restart", "sweep", "broadcast", "status", "watch", "quotes", "snapshot", "resume"):
            self.assertIn(name, out)

    def test_status_runs_from_the_checkout_with_a_config(self):
        with tempfile.TemporaryDirectory() as temp:
            Path(temp, "sessions").mkdir()
            Path(temp, "sessions/w-status.md").write_text("## Waiting on the user\n- a yes\n")
            cfg = Path(temp, "c.json")
            cfg.write_text(json.dumps({"workdir": temp, "state_dir": f"{temp}/state"}))
            done = self.run_entry("--config", str(cfg), "status")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("- a yes", done.stdout)

    def test_install_json_lists_every_module(self):
        listed = {e["src"] for e in json.loads((ROOT / "install.json").read_text())["files"]}
        modules = {f"pi_ops/{p.name}" for p in (ROOT / "pi_ops").glob("*.py")}
        self.assertEqual(listed, modules | {"bin/pi-ops"})


if __name__ == "__main__":
    unittest.main()
