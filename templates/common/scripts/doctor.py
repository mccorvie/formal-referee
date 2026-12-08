#!/usr/bin/env python3
"""Environment & dependency checker for formal-referee projects.

Checks core Lean/Python/Git dependencies, PDF tools, Linux sandboxing (`bwrap` &
Ubuntu 24.04+ AppArmor unprivileged user-namespace settings), local orchestration
tools, crowdsourced GitHub tools, and installed AI agent CLIs.

    python3 scripts/doctor.py [--root .] [--mode auto|local|crowd] [--wall] [--json] [--strict]
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class CheckResult:
    id: str
    section: str
    status: str  # "ok" | "warn" | "fail" | "info"
    summary: str
    detail: str = ""
    fix: str = ""


def detect_pkg_manager() -> tuple[str, str]:
    """Return `(os_label, pkg_manager)` where pkg_manager is apt|dnf|pacman|brew|unknown."""
    sysname = platform.system().lower()
    if sysname == "darwin":
        return "macOS", "brew" if shutil.which("brew") else "unknown"
    os_label = "Linux"
    os_release = Path("/etc/os-release")
    if os_release.is_file():
        text = os_release.read_text(encoding="utf-8", errors="replace")
        m = re.search(r'^PRETTY_NAME="?([^"\n]+)"?', text, re.M)
        if m:
            os_label = m.group(1)
    for pm in ("apt-get", "dnf", "pacman"):
        if shutil.which(pm):
            return os_label, "apt" if pm == "apt-get" else pm
    return os_label, "unknown"


def install_hint(pm: str, *, apt: str = "", dnf: str = "", pacman: str = "", brew: str = "") -> str:
    if pm == "apt" and apt:
        return f"sudo apt update && sudo apt install -y {apt}"
    if pm == "dnf" and dnf:
        return f"sudo dnf install -y {dnf}"
    if pm == "pacman" and pacman:
        return f"sudo pacman -S --needed {pacman}"
    if pm == "brew" and brew:
        return f"brew install {brew}"
    parts = [x for x in (apt and f"Debian/Ubuntu: apt install {apt}", brew and f"macOS: brew install {brew}") if x]
    return "; ".join(parts)


def find_bin(name: str, extra_dirs: list[Path] | None = None) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for d in extra_dirs or []:
        cand = d / name
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def run_quiet(cmd: list[str], timeout: int = 10) -> tuple[int, str]:
    try:
        r = subprocess.run(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=timeout,
        )
        return r.returncode, r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)


def parse_version(text: str) -> tuple[int, ...] | None:
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text)
    if not m:
        return None
    return tuple(int(x) for x in m.groups() if x is not None)


def check_python() -> CheckResult:
    v = sys.version_info
    ver = f"{v.major}.{v.minor}.{v.micro}"
    if (v.major, v.minor) >= (3, 11):
        return CheckResult("python3", "Core", "ok", f"Python {ver} (>= 3.11 required)")
    return CheckResult(
        "python3", "Core", "fail", f"Python {ver} is too old (3.11+ required for stdlib tomllib)",
        fix="Install Python 3.11+ and invoke scripts with python3.11+",
    )


def check_git(pm: str) -> CheckResult:
    git_bin = find_bin("git")
    if not git_bin:
        return CheckResult("git", "Core", "fail", "git not found", fix=install_hint(pm, apt="git", dnf="git", pacman="git", brew="git"))
    rc, out = run_quiet([git_bin, "--version"])
    ver = parse_version(out) if rc == 0 else None
    if ver and ver >= (2, 38):
        return CheckResult("git", "Core", "ok", f"{out} (>= 2.38 required for merge-tree --write-tree)")
    if ver:
        return CheckResult(
            "git", "Core", "warn", f"{out} (2.38+ recommended for git merge-tree --write-tree)",
            fix=install_hint(pm, apt="git", dnf="git", pacman="git", brew="git"),
        )
    return CheckResult("git", "Core", "warn", f"git found at {git_bin}, version unreadable")


def check_bash() -> CheckResult:
    b = find_bin("bash")
    if not b:
        return CheckResult("bash", "Core", "fail", "bash not found")
    rc, out = run_quiet([b, "--version"])
    first = out.splitlines()[0] if out else b
    ver = parse_version(first) if rc == 0 else None
    if ver and ver[0] < 4:
        return CheckResult("bash", "Core", "warn", f"{first} (bash 4+ recommended; macOS ships 3.2)", fix="brew install bash")
    return CheckResult("bash", "Core", "ok", first)


def check_lean_toolchain(root: Path) -> list[CheckResult]:
    elan_home = Path(os.environ.get("ELAN_HOME") or (Path.home() / ".elan"))
    elan_bin = elan_home / "bin"
    extra = [elan_bin]
    results: list[CheckResult] = []

    elan = find_bin("elan", extra)
    lake = find_bin("lake", extra)
    lean = find_bin("lean", extra)
    if not elan or not lake or not lean:
        missing = [n for n, v in (("elan", elan), ("lake", lake), ("lean", lean)) if not v]
        results.append(CheckResult(
            "lean", "Core", "fail", f"Missing Lean toolchain binaries: {', '.join(missing)}",
            detail="Lean 4 and Lake are managed via elan (usually in ~/.elan/bin).",
            fix="curl -sSf https://raw.githubusercontent.com/leanprover/elan/master/elan-init.sh | sh -s -- -y && export PATH=\"$HOME/.elan/bin:$PATH\"",
        ))
        return results

    on_path = shutil.which("lake") is not None
    rc, out = run_quiet([elan, "--version"])
    ver_note = out.splitlines()[0] if rc == 0 and out else elan
    if on_path:
        results.append(CheckResult("lean", "Core", "ok", f"elan/lake/lean available ({ver_note})"))
    else:
        results.append(CheckResult(
            "lean", "Core", "warn", f"elan/lake/lean found in {elan_bin}, but not on $PATH",
            fix=f'export PATH="{elan_bin}:$PATH"  # add to ~/.bashrc or ~/.zshrc',
        ))

    tc_file = root / "lean-toolchain"
    if tc_file.is_file():
        want = tc_file.read_text(encoding="utf-8").strip()
        rc2, list_out = run_quiet([elan, "toolchain", "list"])
        # elan normalizes e.g. leanprover/lean4:v4.36.0 -> leanprover/lean4:v4.36.0
        if rc2 == 0 and want and want in list_out:
            results.append(CheckResult("lean-toolchain", "Core", "ok", f"Pinned toolchain installed: {want}"))
        elif want:
            results.append(CheckResult(
                "lean-toolchain", "Core", "warn", f"Pinned toolchain `{want}` is not installed yet (elan will download on first build)",
                fix=f"elan toolchain install {want}",
            ))
    return results


def check_pdf_tools(pm: str) -> CheckResult:
    p2t = find_bin("pdftotext")
    p2p = find_bin("pdftoppm")
    if p2t and p2p:
        return CheckResult("poppler", "Manuscript / PDF", "ok", "pdftotext and pdftoppm available (page PNG rendering ready)")
    missing = [n for n, v in (("pdftotext", p2t), ("pdftoppm", p2p)) if not v]
    return CheckResult(
        "poppler", "Manuscript / PDF", "warn",
        f"Missing {', '.join(missing)} (needed by scripts/paper.sh to extract text & render 130 dpi page PNGs for reviewers)",
        fix=install_hint(pm, apt="poppler-utils", dnf="poppler-utils", pacman="poppler", brew="poppler"),
    )


def check_local_tools(pm: str) -> list[CheckResult]:
    out: list[CheckResult] = []
    # SQLite WAL
    try:
        with tempfile.TemporaryDirectory() as td:
            c = sqlite3.connect(str(Path(td) / "t.db"))
            mode = c.execute("PRAGMA journal_mode=WAL;").fetchone()[0]
            c.close()
        out.append(CheckResult("sqlite3", "Local Orchestration", "ok", f"Python sqlite3 {sqlite3.sqlite_version} (journal_mode={mode})"))
    except Exception as exc:
        out.append(CheckResult("sqlite3", "Local Orchestration", "fail", f"SQLite WAL check failed: {exc}"))

    # flock
    if find_bin("flock"):
        out.append(CheckResult("flock", "Local Orchestration", "ok", "flock available (seed-build & machine-slot locking)"))
    else:
        out.append(CheckResult(
            "flock", "Local Orchestration", "warn", "flock CLI not found (Python fcntl still works, shell wrappers benefit from flock)",
            fix=install_hint(pm, apt="util-linux", dnf="util-linux", pacman="util-linux", brew="flock"),
        ))

    # systemd-run --user (Linux optional OOM scoping)
    if platform.system().lower() == "linux":
        srun = find_bin("systemd-run")
        if srun:
            rc, _ = run_quiet([srun, "--user", "--scope", "--quiet", "true"], timeout=5)
            if rc == 0:
                out.append(CheckResult("systemd-run", "Local Orchestration", "ok", "systemd-run --user --scope working (per-worker OOM isolation enabled)"))
            else:
                out.append(CheckResult(
                    "systemd-run", "Local Orchestration", "info",
                    "systemd-run installed, but user session bus unavailable here (scope_exec.sh will fall back cleanly to timeout + process groups)",
                ))
        else:
            out.append(CheckResult(
                "systemd-run", "Local Orchestration", "info",
                "systemd-run not found (scope_exec.sh will fall back cleanly to timeout + process groups)",
            ))
    return out


def check_sandbox_and_apparmor(pm: str, *, wall: bool, mode: str, uses_agy: bool, skip_live: bool) -> list[CheckResult]:
    out: list[CheckResult] = []
    sysname = platform.system().lower()
    if sysname != "linux":
        if wall:
            out.append(CheckResult(
                "bwrap", "Sandbox & Offline Wall", "warn",
                f"bwrap (bubblewrap) is Linux-only (running on {platform.system()})",
                detail="Codex uses native macOS Seatbelt; `wall_test.sh` and `scripts/crowd/sandbox.sh` require Linux bubblewrap.",
            ))
        else:
            out.append(CheckResult(
                "bwrap", "Sandbox & Offline Wall", "info",
                f"Running on {platform.system()}: Linux bwrap is not needed locally (GitHub Actions runners install bwrap automatically)",
            ))
        return out

    # Linux: check bwrap
    bwrap = find_bin("bwrap")
    req_status = "fail" if wall else "warn"
    bwrap_live_ok = False
    if not bwrap:
        out.append(CheckResult(
            "bwrap", "Sandbox & Offline Wall", req_status,
            "bwrap (bubblewrap) not installed",
            detail="bubblewrap is a lightweight Linux sandbox used by `wall_test.sh` and `scripts/crowd/sandbox.sh` to block network access and hide $HOME / /tmp from agents or untrusted PR builds.",
            fix=install_hint(pm, apt="bubblewrap", dnf="bubblewrap", pacman="bubblewrap"),
        ))
    else:
        rc_v, ver_out = run_quiet([bwrap, "--version"])
        ver_str = ver_out if rc_v == 0 else bwrap
        if skip_live:
            out.append(CheckResult("bwrap", "Sandbox & Offline Wall", "ok", f"{ver_str} installed (live namespace probe skipped)"))
        else:
            rc_t, test_out = run_quiet([bwrap, "--unshare-all", "--ro-bind", "/", "/", "--proc", "/proc", "--dev", "/dev", "/bin/true"])
            if rc_t == 0:
                bwrap_live_ok = True
                out.append(CheckResult("bwrap", "Sandbox & Offline Wall", "ok", f"{ver_str} installed and unprivileged user namespaces work"))
            else:
                out.append(CheckResult(
                    "bwrap", "Sandbox & Offline Wall", "warn" if not wall else "fail",
                    f"{ver_str} installed, but `--unshare-all` failed: {test_out.splitlines()[0] if test_out else 'error'}",
                    detail="Either AppArmor is restricting unprivileged user namespaces (Ubuntu 24.04+) or you are running inside an already-restricted container/sandbox.",
                    fix="On Ubuntu 24.04+, check `/etc/apparmor.d/bwrap*` (shipped by `bubblewrap` package) or run `scripts/local/wall_test.sh` on the host shell.",
                ))

    # Ubuntu 24.04+ AppArmor unprivileged userns restriction check
    sysctl = Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns")
    if sysctl.is_file():
        val = sysctl.read_text(encoding="utf-8", errors="replace").strip()
        if val == "1":
            aa_dir = Path("/etc/apparmor.d")
            bwrap_prof = next(
                (aa_dir / nm for nm in ("bwrap", "bwrap-userns-restrict") if (aa_dir / nm).is_file()),
                None,
            )
            agy_prof = (aa_dir / "agy").is_file()
            if not bwrap_prof and not bwrap_live_ok:
                out.append(CheckResult(
                    "apparmor-bwrap", "Sandbox & Offline Wall", "warn" if not wall else "fail",
                    "Ubuntu AppArmor restricts unprivileged user namespaces (`apparmor_restrict_unprivileged_userns=1`) and no `/etc/apparmor.d/bwrap*` profile was found",
                    detail="Ubuntu 24.04+ blocks unprivileged sandboxes unless the binary has an AppArmor profile permitting `userns`.",
                    fix="Reinstall Ubuntu's `bubblewrap` package (`sudo apt install --reinstall bubblewrap`), then `sudo systemctl reload apparmor`.",
                ))
            else:
                prof_label = str(bwrap_prof) if bwrap_prof else "live probe"
                out.append(CheckResult(
                    "apparmor-bwrap", "Sandbox & Offline Wall", "ok",
                    f"AppArmor userns restriction active (1), and bwrap userns permitted ({prof_label})",
                ))
            if uses_agy and not agy_prof:
                agy_bin = find_bin("agy") or "/usr/local/bin/agy"
                out.append(CheckResult(
                    "apparmor-agy", "Sandbox & Offline Wall", "warn" if not wall else "fail",
                    "Antigravity (`agy`) with `--sandbox` needs `/etc/apparmor.d/agy` when `apparmor_restrict_unprivileged_userns=1`",
                    detail="Without an AppArmor profile allowing `userns`, `agy --sandbox` cannot start its bubblewrap shell fence on Ubuntu 24.04+.",
                    fix=(
                        f"Create `/etc/apparmor.d/agy` with `abi <abi/4.0>, include <tunables/global> "
                        f"profile agy {agy_bin} flags=(unconfined) {{ userns, }}` and run `sudo apparmor_parser -r /etc/apparmor.d/agy`"
                    ),
                ))
            elif uses_agy:
                out.append(CheckResult(
                    "apparmor-agy", "Sandbox & Offline Wall", "ok",
                    "`/etc/apparmor.d/agy` AppArmor profile present for `agy --sandbox`",
                ))
        else:
            out.append(CheckResult("apparmor", "Sandbox & Offline Wall", "ok", "Kernel allows unprivileged user namespaces (AppArmor userns restriction off)"))
    return out


def check_wall_source_paths(root: Path, cfg: dict) -> list[CheckResult]:
    """Warn if configured source paths resolve outside `$ROOT` when `wall = true`."""
    source = cfg.get("source") or {}
    root_res = root.resolve()
    out: list[CheckResult] = []
    for key in ("tex_path", "pdf_path", "transcription_dir"):
        raw = str(source.get(key) or "").strip()
        if not raw:
            continue
        expanded = Path(os.path.expanduser(raw))
        resolved = expanded.resolve() if expanded.is_absolute() else (root_res / expanded).resolve()
        if not resolved.is_relative_to(root_res):
            base = resolved.name or "manuscript"
            out.append(CheckResult(
                f"wall-source-{key}", "Sandbox & Offline Wall", "warn",
                f"config/project.toml `source.{key}` ({raw!r}) resolves outside project root while `wall = true`",
                detail="Under `wall = true`, `bwrap` mounts `--tmpfs /home`, so source files outside `$ROOT` are unreadable inside walled worker sandboxes.",
                fix=f"Copy the source into gitignored `paper-local/` (e.g. `mkdir -p paper-local && cp {raw} paper-local/{base}`) and set `source.{key} = \"paper-local/{base}\"` in config/project.toml.",
            ))
        else:
            out.append(CheckResult(
                f"wall-source-{key}", "Sandbox & Offline Wall", "ok",
                f"source.{key} ({raw!r}) resides inside project root (accessible under wall)",
            ))
    return out


def check_crowd_tools(pm: str) -> list[CheckResult]:
    out: list[CheckResult] = []
    gh = find_bin("gh")
    if not gh:
        out.append(CheckResult(
            "gh", "Crowdsourced (GitHub)", "warn",
            "GitHub CLI (`gh`) not installed (needed locally for issues.py / next_issue.py / stale_claims.py; Actions runners include it)",
            fix=install_hint(pm, apt="gh", dnf="gh", pacman="github-cli", brew="gh"),
        ))
    else:
        rc, auth_out = run_quiet([gh, "auth", "status"])
        if rc == 0:
            out.append(CheckResult("gh", "Crowdsourced (GitHub)", "ok", "GitHub CLI (`gh`) installed and authenticated"))
        else:
            out.append(CheckResult(
                "gh", "Crowdsourced (GitHub)", "warn",
                "GitHub CLI (`gh`) installed, but not authenticated (fine if only pushing workflows)",
                fix="gh auth login",
            ))

    if find_bin("zstd"):
        out.append(CheckResult("zstd", "Crowdsourced (GitHub)", "ok", "zstd available (main-state cache decompression)"))
    else:
        out.append(CheckResult(
            "zstd", "Crowdsourced (GitHub)", "info",
            "zstd not installed locally (optional; GitHub Actions workflows install it automatically)",
            fix=install_hint(pm, apt="zstd", dnf="zstd", pacman="zstd", brew="zstd"),
        ))
    return out


def check_providers(root: Path, mode: str) -> list[CheckResult]:
    configured: set[str] = set()
    models_toml = root / "config" / "models.toml"
    if models_toml.is_file():
        try:
            data = tomllib.loads(models_toml.read_text(encoding="utf-8"))
            for role_cfg in (data.get("roles") or {}).values():
                if isinstance(role_cfg, dict) and role_cfg.get("provider"):
                    configured.add(str(role_cfg["provider"]))
        except Exception:
            pass

    providers = [
        ("codex", "OpenAI Codex CLI (sol / astra)"),
        ("claude", "Anthropic Claude Code CLI (fable / opus)"),
        ("agy", "Google Antigravity CLI (neon / gemini)"),
    ]
    found_any = False
    out: list[CheckResult] = []
    for binary, label in providers:
        path = find_bin(binary)
        if path:
            found_any = True
            rc, ver = run_quiet([path, "--version"], timeout=5)
            ver_lines = [l.strip() for l in ver.splitlines() if l.strip() and not l.lstrip().startswith("WARNING:")]
            ver_s = ver_lines[0] if rc == 0 and ver_lines else path
            tag = " [configured in models.toml]" if binary in configured else ""
            out.append(CheckResult(f"provider-{binary}", "AI Agent CLIs", "ok", f"{binary}: {ver_s}{tag}"))
        elif binary in configured:
            out.append(CheckResult(
                f"provider-{binary}", "AI Agent CLIs", "warn",
                f"{binary} ({label}) is referenced in config/models.toml, but not found on $PATH",
                fix=f"Install `{binary}` CLI or change the role's `provider` in config/models.toml",
            ))
        else:
            out.append(CheckResult(
                f"provider-{binary}", "AI Agent CLIs", "info",
                f"{binary} ({label}) not installed",
            ))

    if not found_any and mode == "local":
        out.append(CheckResult(
            "provider-any", "AI Agent CLIs", "warn",
            "No AI agent CLI (`codex`, `claude`, `agy`) found on $PATH yet",
            detail="You can still scaffold, build, sync SQLite, and run tests, or configure `[providers.custom]` in config/models.toml.",
        ))
    return out


def run_doctor(
    root: Path,
    mode: str = "auto",
    wall: bool | None = None,
    skip_live_bwrap: bool = False,
) -> tuple[dict, list[CheckResult]]:
    cfg_path = root / "config" / "project.toml"
    cfg = tomllib.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
    proj = cfg.get("project") or {}

    resolved_mode = mode
    if resolved_mode == "auto":
        resolved_mode = str(proj.get("mode") or "local")
    resolved_wall = bool(proj.get("wall", False)) if wall is None else wall

    os_label, pm = detect_pkg_manager()
    uses_agy = find_bin("agy") is not None
    models_toml = root / "config" / "models.toml"
    if models_toml.is_file() and 'provider = "agy"' in models_toml.read_text(encoding="utf-8", errors="replace"):
        uses_agy = True

    results: list[CheckResult] = [
        CheckResult("env", "Environment", "info", f"OS: {os_label} ({platform.machine()}) | package manager: {pm} | mode: {resolved_mode} | wall: {resolved_wall}"),
        check_python(),
        check_git(pm),
        check_bash(),
        *check_lean_toolchain(root),
        check_pdf_tools(pm),
    ]
    if resolved_mode == "local":
        results.extend(check_local_tools(pm))
    if resolved_wall or resolved_mode == "crowd" or platform.system().lower() == "linux":
        results.extend(check_sandbox_and_apparmor(pm, wall=resolved_wall, mode=resolved_mode, uses_agy=uses_agy, skip_live=skip_live_bwrap))
    if resolved_wall:
        results.extend(check_wall_source_paths(root, cfg))
    if resolved_mode == "crowd":
        results.extend(check_crowd_tools(pm))
    results.extend(check_providers(root, resolved_mode))

    counts = {k: sum(1 for r in results if r.status == k) for k in ("ok", "warn", "fail", "info")}
    meta = {
        "root": str(root),
        "os": os_label,
        "pkg_manager": pm,
        "mode": resolved_mode,
        "wall": resolved_wall,
        "counts": counts,
    }
    return meta, results


def format_human(meta: dict, results: list[CheckResult]) -> str:
    lines: list[str] = ["formal-referee doctor", "=" * 60]
    current_sec = ""
    badges = {"ok": "[OK  ]", "warn": "[WARN]", "fail": "[FAIL]", "info": "[INFO]"}
    for r in results:
        if r.section != current_sec:
            current_sec = r.section
            lines.append(f"\n{current_sec}")
        lines.append(f"  {badges[r.status]} {r.summary}")
        if r.detail:
            lines.append(f"         {r.detail}")
        if r.fix:
            lines.append(f"         Fix: {r.fix}")
    c = meta["counts"]
    lines.append("\n" + "=" * 60)
    lines.append(f"Summary: {c['ok']} ok, {c['warn']} warnings, {c['fail']} failures ({c['info']} info)")
    if c["fail"]:
        lines.append("Action needed: resolve [FAIL] items above before running formalization workflows.")
    elif c["warn"]:
        lines.append("Ready for core workflows (review [WARN] items for full optional functionality).")
    else:
        lines.append("All checks passed! Environment is ready.")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Check system dependencies and sandbox readiness for formal-referee.")
    p.add_argument("--root", default=".", help="Project or formal-referee root directory.")
    p.add_argument("--mode", default="auto", choices=("auto", "local", "crowd"), help="Mode to validate (default: auto-detect from config/project.toml, else local).")
    p.add_argument("--wall", action="store_true", default=None, help="Require offline privacy wall checks (bwrap + AppArmor).")
    p.add_argument("--no-wall", dest="wall", action="store_false", help="Disable strict wall requirement.")
    p.add_argument("--skip-live-bwrap", action="store_true", help="Skip live `bwrap --unshare-all` execution probe.")
    p.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    p.add_argument("--strict", action="store_true", help="Exit 1 on warnings as well as failures.")
    args = p.parse_args(argv)

    root = Path(args.root).resolve()
    meta, results = run_doctor(root, mode=args.mode, wall=args.wall, skip_live_bwrap=args.skip_live_bwrap)
    if args.json:
        print(json.dumps({"meta": meta, "checks": [asdict(r) for r in results]}, indent=2))
    else:
        sys.stdout.write(format_human(meta, results))

    if meta["counts"]["fail"] > 0:
        return 1
    if args.strict and meta["counts"]["warn"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
