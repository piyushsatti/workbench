"""Fedora: dnf, as root through sudo.

Package names were checked with `dnf repoquery` on Fedora 44 (2026-12-08). A few names are capabilities rather
than package names (nodejs, npm, wget, java-devel); dnf installs the package that provides them, and installed()
asks rpm for the provider, so they count as installed whichever package supplies them. dnf refreshes its own
metadata, so prepare() does nothing. dnf install of a package that is already installed does not upgrade it;
upgrades are the update verb's job.
"""

import shutil
import subprocess

from adapters import Action

DNF = ["dnf", "--assumeyes"]
# Fedora ships several Node.js streams side by side (nodejs20, nodejs22, nodejs24); the capability nodejs is only
# the default one's. Any stream's node or npm counts as installed, so a machine on another stream is not given a
# second one.
ALSO_SATISFIED_BY = {"nodejs": "/usr/bin/node", "npm": "/usr/bin/npm"}


class Fedora:
    name = "fedora"
    managers = ("dnf",)

    def problems(self):
        return [] if shutil.which("dnf") else ["dnf is missing; this does not look like Fedora"]

    def prepare(self):
        return []

    def resolve(self, argv):
        return list(argv)

    def installed(self, manager, names):
        if not names or not shutil.which("rpm"):
            return set()
        def provided(what):
            return subprocess.run(["rpm", "-q", "--whatprovides", what], capture_output=True, check=False).returncode == 0
        # One query per name: rpm prints one line per provider, so a joint query cannot be split back per name.
        return {n for n in names if provided(n) or (n in ALSO_SATISFIED_BY and provided(ALSO_SATISFIED_BY[n]))}

    def install(self, manager, names):
        return [Action(f"dnf install {' '.join(names)}", [*DNF, "install", *names], sudo=True)]

    def upgrade(self, packages):
        names = packages.get("dnf", [])
        if not names:
            return []
        return [Action(f"dnf upgrade {' '.join(names)}", [*DNF, "upgrade", *names], sudo=True)]
