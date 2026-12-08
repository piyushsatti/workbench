"""install.py: the catalog holds together, picks resolve, the menu parses, the system is detected, and a plan
installs only what is missing. Nothing here runs a package manager.

Run from the repo root: uv run python -B -m unittest discover -s install/tests
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import steps
from adapters import SYSTEMS, Action, Unsupported, detect
from adapters.arch import Arch
from adapters.fedora import Fedora
from adapters.macos import Macos
from adapters.ubuntu import Ubuntu

import install

CATALOG = install.load_catalog()
APT_TXT = install.REPO / "setup/workstation/profiles/ubuntu-26.04/apt.txt"
MANAGERS = {"macos": {"brew", "cask"}, "ubuntu": {"apt"}, "arch": {"pacman", "aur"}, "fedora": {"dnf"}}

UBUNTU = 'NAME="Ubuntu"\nID=ubuntu\nVERSION_ID="26.04"\n'
ARCH = 'NAME="Arch Linux"\nID=arch\n'
ENDEAVOUR = 'NAME="EndeavourOS"\nID=endeavouros\nID_LIKE=arch\n'
FEDORA = 'NAME="Fedora Linux"\nID=fedora\nPRETTY_NAME="Fedora Linux 44"\n'
NOBARA = 'NAME="Nobara Linux"\nID=nobara\nID_LIKE="rhel centos fedora"\n'
ULTRAMARINE = 'NAME="Ultramarine Linux"\nID=ultramarine\nID_LIKE=fedora\n'
ROCKY = 'NAME="Rocky Linux"\nID="rocky"\nID_LIKE="rhel centos fedora"\nPRETTY_NAME="Rocky Linux 10"\n'


class CatalogTests(unittest.TestCase):
    def test_items_are_well_formed(self):
        names = list(CATALOG["items"])
        for index, (name, item) in enumerate(CATALOG["items"].items()):
            self.assertIn(item["group"], CATALOG["groups"], name)
            self.assertTrue(item["description"], name)
            for required in item.get("requires", []):
                self.assertIn(required, names[:index], f"{name} requires {required}, which must be listed earlier")
            for system in SYSTEMS:
                for manager in item.get(system, {}):
                    self.assertIn(manager, MANAGERS[system] | {"steps", "before"}, (name, system))
            for system in SYSTEMS:
                for step in install.item_steps(CATALOG, system, name) + install.item_steps(CATALOG, system, name, "before"):
                    self.assertIn(step[0], steps.STEPS, (name, step))

    def test_bundles_name_known_items(self):
        for bundle in CATALOG["bundles"]:
            for name in install.expand_bundle(CATALOG, bundle):
                self.assertIn(name, CATALOG["items"], bundle)

    def test_tools_bundle_on_ubuntu_is_the_workstation_apt_list(self):
        selection = install.resolve(CATALOG, "ubuntu", ["tools"])
        apt = install.packages(CATALOG, "ubuntu", selection.items)["apt"]
        listed = {line.split()[0] for line in APT_TXT.read_text().splitlines() if line.strip() and not line.startswith("#")}
        self.assertEqual(set(apt), listed)
        self.assertEqual(len(apt), len(set(apt)))


class ResolveTests(unittest.TestCase):
    def test_bundle_includes_another_bundle(self):
        agent = install.expand_bundle(CATALOG, "tools+agent")
        self.assertEqual(agent[: len(install.expand_bundle(CATALOG, "tools"))], install.expand_bundle(CATALOG, "tools"))
        self.assertIn("agent-layer", agent)

    def test_requires_pull_items_in_and_keep_catalog_order(self):
        selection = install.resolve(CATALOG, "macos", picks=["claude-plugins"])
        self.assertEqual(selection.items, ["node", "claude", "claude-plugins"])

    def test_no_gui_drops_gui_from_bundles_only(self):
        selection = install.resolve(CATALOG, "ubuntu", ["tools"], picks=["ghostty"], no_gui=True)
        self.assertIn("ghostty", selection.items)
        self.assertNotIn("vscode", selection.items)
        self.assertIn(("vscode", "--no-gui"), selection.left_out)

    def test_omarchy_skips_what_it_ships_unless_picked(self):
        selection = install.resolve(CATALOG, "arch", ["tools"], flavor="omarchy")
        self.assertNotIn("dotfiles", selection.items)
        self.assertNotIn("nerd-font", selection.items)
        picked = install.resolve(CATALOG, "arch", ["tools"], picks=["dotfiles"], flavor="omarchy")
        self.assertIn("dotfiles", picked.items)

    def test_items_not_offered_are_reported(self):
        selection = install.resolve(CATALOG, "ubuntu", picks=["cursor", "git"])
        self.assertEqual(selection.items, ["git"])
        self.assertEqual([n for n, _ in selection.unavailable], ["cursor"])

    def test_a_bundle_name_in_picks_counts_as_a_bundle(self):
        self.assertIn("tmux", install.resolve(CATALOG, "arch", picks=["tools"]).items)

    def test_unknown_names_are_errors(self):
        with self.assertRaises(install.PickError):
            install.resolve(CATALOG, "macos", picks=["nope"])
        with self.assertRaises(install.PickError):
            install.resolve(CATALOG, "macos", ["nope"])


class MenuTests(unittest.TestCase):
    def test_numbers_ranges_and_names(self):
        _, numbered = install.menu_lines(CATALOG, "macos")
        picks = install.parse_answer("1, 3-4 tmux tools+agent", numbered, CATALOG)
        self.assertEqual(picks, [numbered[0], numbered[2], numbered[3], "tmux", "tools+agent"])

    def test_bad_answers_are_refused(self):
        _, numbered = install.menu_lines(CATALOG, "macos")
        for answer in ("0", str(len(numbered) + 1), "5-2", "zzz"):
            with self.assertRaises(install.PickError, msg=answer):
                install.parse_answer(answer, numbered, CATALOG)

    def test_menu_lists_only_this_systems_items(self):
        _, numbered = install.menu_lines(CATALOG, "ubuntu")
        self.assertNotIn("cursor", numbered)
        self.assertIn("cursor", install.menu_lines(CATALOG, "macos")[1])


class DetectTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)

    def detect(self, text, which=lambda name: None):
        return detect("Linux", text, self.home.name, which)

    def test_systems(self):
        self.assertEqual(detect("Darwin"), ("macos", None))
        self.assertEqual(self.detect(UBUNTU), ("ubuntu", None))
        self.assertEqual(self.detect(ARCH), ("arch", None))
        self.assertEqual(self.detect(ENDEAVOUR), ("arch", None))
        self.assertEqual(self.detect(FEDORA), ("fedora", None))
        self.assertEqual(self.detect(ULTRAMARINE), ("fedora", None))

    def test_omarchy_by_command_or_folder(self):
        self.assertEqual(self.detect(ARCH, lambda name: "/usr/bin/x" if name == "omarchy-pkg-add" else None),
                         ("arch", "omarchy"))
        (Path(self.home.name) / ".local/share/omarchy").mkdir(parents=True)
        self.assertEqual(self.detect(ARCH), ("arch", "omarchy"))

    def test_unsupported(self):
        with self.assertRaisesRegex(Unsupported, "Rocky Linux 10"):
            self.detect(ROCKY)
        with self.assertRaises(Unsupported):
            self.detect(NOBARA)
        with self.assertRaises(Unsupported):
            detect("Windows")


class FakeAdapter:
    name = "arch"
    managers = ("pacman", "aur")

    def __init__(self, have=(), aur=True):
        self.have, self.aur = set(have), aur

    def prepare(self):
        return [Action("prepare")]

    def unavailable(self, manager):
        return None if self.aur or manager != "aur" else "no helper"

    def installed(self, manager, names):
        return {n for n in names if n in self.have}

    def install(self, manager, names):
        return [Action(f"{manager} {' '.join(names)}")]


class PlanTests(unittest.TestCase):
    def context(self, system, items, adapter, which=lambda name: None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return steps.Context(install.REPO, temp.name, system, None, adapter, items, which)

    def test_only_missing_packages_install(self):
        adapter = FakeAdapter(have={"git", "tmux"})
        selection = install.resolve(CATALOG, "arch", picks=["git", "jq", "tmux"])
        actions, notes = install.plan(CATALOG, "arch", selection, adapter, self.context("arch", selection.items, adapter))
        self.assertEqual([a.label for a in actions], ["prepare", "pacman jq"])
        self.assertIn("already installed (pacman): git tmux", notes)

    def test_aur_without_a_helper_is_skipped_with_a_note(self):
        adapter = FakeAdapter(aur=False)
        selection = install.resolve(CATALOG, "arch", picks=["cursor"])
        actions, notes = install.plan(CATALOG, "arch", selection, adapter, self.context("arch", selection.items, adapter))
        self.assertEqual([a.label for a in actions], ["prepare"])
        self.assertTrue(any("cursor-bin" in n and "no helper" in n for n in notes))

    def test_before_steps_come_before_packages_and_steps_after(self):
        adapter = Ubuntu()
        selection = install.resolve(CATALOG, "ubuntu", picks=["vscode", "fd"])
        with mock.patch.object(steps, "CODE_SOURCES", ()):
            actions, _ = install.plan(CATALOG, "ubuntu", selection, adapter,
                                      self.context("ubuntu", selection.items, adapter), check_installed=False)
        labels = [a.label for a in actions]
        self.assertEqual(labels[0], "apt-get update")
        self.assertTrue(labels[1].startswith("add Microsoft's VS Code apt repository"))
        self.assertEqual(labels[2], "apt-get install fd-find code python3-json5")
        self.assertEqual(labels[3], "write ~/.local/bin/fd -> fdfind")
        self.assertTrue(actions[2].sudo)

    def test_agent_layer_deploys_for_the_picked_harnesses(self):
        ctx = self.context("macos", ["claude", "agent-layer"], Macos())
        argv = steps.agent_layer(ctx)[0].argv
        self.assertEqual(argv[-2:], ["--harness", "claude"])
        self.assertEqual(steps.agent_layer(self.context("macos", ["agent-layer"], Macos()))[0].argv[-1], "claude,codex,cursor")

    def test_an_installed_cli_is_kept(self):
        ctx = self.context("macos", ["claude"], Macos(), which=lambda name: "/usr/local/bin/claude")
        self.assertEqual(steps.npm_cli(ctx, "claude", "@anthropic-ai/claude-code"), [])
        self.assertIn("kept the installed claude", ctx.notes[0])

    def test_claude_plugin_list_comes_from_the_workstation_defaults(self):
        wanted = steps.claude_plugins_wanted(install.REPO)
        self.assertIn("skill-creator@claude-plugins-official", wanted)


class AdapterTests(unittest.TestCase):
    def test_arch_upgrades_the_whole_system(self):
        with mock.patch("shutil.which", lambda name: None):
            self.assertEqual(Arch().upgrade({"pacman": ["git"]})[0].argv, ["pacman", "-Syu", "--noconfirm"])
        with mock.patch("shutil.which", lambda name: "/usr/bin/yay" if name == "yay" else None):
            self.assertEqual(Arch().upgrade({})[0].argv, ["yay", "-Syu", "--noconfirm"])
            self.assertEqual(Arch().install("aur", ["cursor-bin"])[0].argv[:3], ["yay", "-S", "--needed"])

    def test_macos_finds_brew_at_run_time(self):
        with mock.patch.object(Macos, "brew", lambda self: "/opt/homebrew/bin/brew"):
            self.assertEqual(Macos().resolve(["brew", "install", "git"]), ["/opt/homebrew/bin/brew", "install", "git"])
            self.assertEqual(Macos().prepare(), [])

    def test_ubuntu_upgrade_only_upgrades(self):
        self.assertIn("--only-upgrade", Ubuntu().upgrade({"apt": ["git"]})[1].argv)

    def test_fedora_installs_and_upgrades_with_dnf(self):
        action = Fedora().install("dnf", ["git", "tmux"])[0]
        self.assertEqual(action.argv, ["dnf", "--assumeyes", "install", "git", "tmux"])
        self.assertTrue(action.sudo)
        self.assertEqual(Fedora().upgrade({"dnf": ["git"]})[0].argv, ["dnf", "--assumeyes", "upgrade", "git"])
        self.assertEqual(Fedora().upgrade({}), [])
        self.assertEqual(Fedora().prepare(), [])

    def test_fedora_asks_rpm_for_each_capability(self):
        def fake(argv, **kwargs):
            return mock.Mock(returncode=0 if argv[-1] in ("git", "nodejs") else 1)
        with mock.patch("shutil.which", lambda name: "/usr/bin/rpm"), mock.patch("subprocess.run", fake):
            self.assertEqual(Fedora().installed("dnf", ["git", "nodejs", "tmux"]), {"git", "nodejs"})

    def test_fedora_counts_another_node_stream_as_installed(self):
        def fake(argv, **kwargs):
            return mock.Mock(returncode=0 if argv[-1] == "/usr/bin/node" else 1)
        with mock.patch("shutil.which", lambda name: "/usr/bin/rpm"), mock.patch("subprocess.run", fake):
            self.assertEqual(Fedora().installed("dnf", ["nodejs", "npm"]), {"nodejs"})


class FedoraCatalogTests(unittest.TestCase):
    def test_tools_bundle_on_fedora_skips_what_fedora_lacks(self):
        selection = install.resolve(CATALOG, "fedora", ["tools"])
        self.assertEqual({n for n, _ in selection.unavailable}, {"starship", "ghostty", "vscode"})
        dnf = install.packages(CATALOG, "fedora", selection.items)["dnf"]
        self.assertIn("fd-find", dnf)
        self.assertEqual(len(dnf), len(set(dnf)))

    def test_every_ubuntu_package_item_has_a_fedora_entry_or_is_listed_as_missing(self):
        missing = {"starship", "ghostty", "vscode"}
        for name, item in CATALOG["items"].items():
            if "ubuntu" in item and name not in missing:
                self.assertIn("fedora", item, name)


class NewItemTests(unittest.TestCase):
    def context(self, system, items, adapter, which=lambda name: None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return steps.Context(install.REPO, temp.name, system, None, adapter, items, which)

    def plan(self, system, picks, adapter, **patches):
        selection = install.resolve(CATALOG, system, picks=picks)
        ctx = self.context(system, selection.items, adapter)
        with mock.patch.object(steps, "DNF_REPOS", "/nonexistent"), \
                mock.patch.object(steps, "configured", lambda folder, needle: False), \
                mock.patch.object(steps.Path, "is_dir", lambda self: True), \
                mock.patch.object(steps.subprocess, "run", return_value=mock.Mock(stdout="disabled")):
            return selection, install.plan(CATALOG, system, selection, adapter, ctx, check_installed=False)

    def test_tailscale_and_rex_on_fedora(self):
        selection, (actions, notes) = self.plan("fedora", ["tailscale", "rex"], Fedora())
        labels = [a.label for a in actions]
        self.assertEqual(selection.items, ["rex", "tailscale"])
        self.assertEqual(labels[:2], ["add Rex (preview) dnf repository (key fingerprint checked)",
                                      "add Tailscale stable dnf repository (key fingerprint checked)"])
        self.assertEqual(labels[2], "dnf install rex tailscale")
        self.assertEqual(labels[3], "systemctl enable --now tailscaled")
        self.assertTrue(any("sudo tailscale up" in n for n in notes))

    def test_rex_elsewhere_is_a_note(self):
        selection, (actions, notes) = self.plan("ubuntu", ["rex"], Ubuntu())
        self.assertEqual(selection.items, ["rex"])
        self.assertEqual([a.label for a in actions], ["apt-get update"])
        self.assertTrue(any("superlogical.com" in n for n in notes))

    def test_tailscale_on_ubuntu_adds_the_repository_first(self):
        _, (actions, _) = self.plan("ubuntu", ["tailscale"], Ubuntu())
        labels = [a.label for a in actions]
        self.assertEqual(labels[1], "add tailscale's apt repository (key fingerprint checked)")
        self.assertEqual(labels[2], "apt-get install tailscale")

    def test_a_running_service_is_not_enabled_again(self):
        ctx = self.context("fedora", ["tailscale"], Fedora())
        answers = iter(["enabled", "active"])
        with mock.patch.object(steps.Path, "is_dir", lambda self: True), \
                mock.patch.object(steps.subprocess, "run", lambda *a, **k: mock.Mock(stdout=next(answers))):
            self.assertEqual(steps.enable_service(ctx, "tailscaled"), [])
        self.assertIn("already enabled", ctx.notes[0])

    def test_tailscale_on_macos_is_the_cask(self):
        selection = install.resolve(CATALOG, "macos", picks=["tailscale"])
        self.assertEqual(install.packages(CATALOG, "macos", selection.items), {"cask": ["tailscale-app"]})

    def test_a_configured_repository_is_left_alone(self):
        ctx = self.context("fedora", ["rex"], Fedora())
        with mock.patch.object(steps, "configured", lambda folder, needle: True):
            self.assertEqual(steps.signed_repo(ctx, "rex"), [])
        self.assertIn("already configured", ctx.notes[0])

    def test_a_key_with_the_wrong_fingerprint_is_refused(self):
        with mock.patch.object(steps, "primary_fingerprints", lambda key, env: ["0" * 40]), \
                mock.patch("urllib.request.urlopen", mock.mock_open(read_data=b"key")), \
                tempfile.TemporaryDirectory() as temp, \
                self.assertRaisesRegex(RuntimeError, "repository not added"):
            steps.fetch_checked_key("https://example.invalid/key", "A" * 40, temp)

    def test_a_key_file_with_a_second_primary_key_is_refused(self):
        with mock.patch.object(steps, "primary_fingerprints", lambda key, env: ["A" * 40, "B" * 40]), \
                mock.patch("urllib.request.urlopen", mock.mock_open(read_data=b"key")), \
                tempfile.TemporaryDirectory() as temp, \
                self.assertRaisesRegex(RuntimeError, "want exactly"):
            steps.fetch_checked_key("https://example.invalid/key", "A" * 40, temp)

    def test_primary_fingerprints_skip_subkeys(self):
        colons = "pub:-:4096\nfpr:::::::::AAAA:\nuid:-\nsub:-\nfpr:::::::::SUB1:\npub:-\nfpr:::::::::BBBB:\n"
        with mock.patch.object(steps.subprocess, "run", return_value=mock.Mock(stdout=colons)):
            self.assertEqual(steps.primary_fingerprints("k", {}), ["AAAA", "BBBB"])

    def test_pi_ops_copies_its_install_json_files(self):
        ctx = self.context("fedora", ["pi-ops"], Fedora())
        action = steps.tool_files(ctx, "pi-ops")[0]
        action.func()
        self.assertTrue((ctx.home / ".local/bin/pi-ops").stat().st_mode & 0o100)
        self.assertTrue((ctx.home / ".local/share/pi-ops/pi_ops/core.py").is_file())

    def test_pi_ops_boot_writes_and_enables_the_units(self):
        ctx = self.context("fedora", ["pi-ops-boot"], Fedora())
        with mock.patch.object(steps.Path, "is_dir", lambda self: True):
            actions = steps.pi_ops_boot(ctx)
        actions[0].func()
        for unit in steps.PI_OPS_UNITS:
            self.assertIn("%h/.local/bin/pi-ops", (ctx.home / ".config/systemd/user/pi-ops-snapshot.service").read_text())
            self.assertTrue((ctx.home / ".config/systemd/user" / unit).is_file())
        self.assertEqual(actions[-1].argv, ["systemctl", "--user", "enable", "--now", "pi-ops-snapshot.timer"])
        self.assertIn("enable-linger", ctx.notes[0])

    def test_pi_ops_boot_is_not_offered_on_macos(self):
        selection = install.resolve(CATALOG, "macos", picks=["pi-ops-boot"])
        self.assertEqual([n for n, _ in selection.unavailable], ["pi-ops-boot"])


class StateTests(unittest.TestCase):
    def test_picks_are_remembered_and_merged(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            install.write_state(home, "macos", ["git", "tmux"])
            install.write_state(home, "macos", ["tmux", "jq"])
            state = json.loads(install.state_path(home).read_text())
            self.assertEqual(state["items"], ["git", "tmux", "jq"])
            self.assertEqual(install.read_state(home / "missing"), {})


if __name__ == "__main__":
    unittest.main()
