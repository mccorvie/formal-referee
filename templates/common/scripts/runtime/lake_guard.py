#!/usr/bin/env python3
"""Guard wrapper for `lake` inside agent worktrees sharing read-only Mathlib packages.

Adapted from TauCetiProject/TauCetiWorker `scripts/lake-guard.py` (Apache-2.0):
  - Refuses `lake update` (dependency resolution belongs to the integrator).
  - Refuses `lake exe cache get/get!/unpack/unpack!` when `.lake/packages` is a shared
    read-only symlink (prevents agents from triggering a 5-hour private Mathlib rebuild).
  - Re-injects the wrapper dir ahead of PATH under `lake env CMD...`.

    python3 scripts/runtime/lake_guard.py REAL_LAKE WRAPPER_DIR [LAKE_ARGS...]
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

EXTRACT = {"get", "get!", "unpack", "unpack!"}
WITH_VALUE = {
    "-d", "-f", "-o", "-K", "--dir", "--file", "--package", "--service", "--scope", "--repo",
    "--platform", "--toolchain", "--rev", "--max-revs", "--log-level", "--fail-level",
    "--packages", "--config",
}


def parse(args: list[str]) -> tuple[Path, list[int]]:
    workspace, words, i = ".", [], 0
    while i < len(args):
        arg = args[i]
        if not arg or (i == 0 and arg.startswith("+")):
            pass
        elif arg in ("-d", "--dir") and i + 1 < len(args):
            workspace = args[i + 1]
            i += 1
        elif arg.startswith(("--dir=", "-d=")):
            workspace = arg.split("=", 1)[1]
        elif arg in WITH_VALUE:
            i += 1
        elif arg == "--":
            words.extend(j for j in range(i + 1, len(args)) if args[j])
            break
        elif not arg.startswith("-"):
            words.append(i)
        i += 1
    return Path(workspace), words


def extraction_subcommand(command: list[str]) -> str | None:
    for i, word in enumerate(command):
        if word in ("exe", "exec") and i + 2 < len(command) and command[i + 1].rsplit("/", 1)[-1] == "cache":
            if command[i + 2] in EXTRACT:
                return command[i + 2]
    return None


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print("usage: lake_guard.py REAL_LAKE WRAPPER_DIR [LAKE_ARGS...]", file=sys.stderr)
        return 2
    real, wrapper, args = argv[1], argv[2], argv[3:]
    workspace, words = parse(args)
    command = [args[i] for i in words]
    shared_pkgs = (workspace / ".lake" / "packages").is_symlink() or os.environ.get("FR_SHARED_PACKAGES") == "1"

    if shared_pkgs and command[:1] == ["update"]:
        print(
            "lake update: blocked inside worker worktree (dependencies are shared read-only and owned by the integrator).",
            file=sys.stderr,
        )
        return 1

    sub = extraction_subcommand(command)
    if shared_pkgs and sub is not None:
        print(
            f"lake exe cache {sub}: Mathlib/dependencies are already provided by this host's shared packages; nothing to fetch.",
            file=sys.stderr,
        )
        return 0

    if command and command[0] == "env" and len(words) > 1:
        cut = words[1]
        shim = 'PATH="$0:$PATH"; export PATH; exec "$@"'
        os.execv(real, [real, *(a for a in args[:cut] if a), "/bin/sh", "-c", shim, wrapper, *args[cut:]])

    os.execv(real, [real, *args])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
