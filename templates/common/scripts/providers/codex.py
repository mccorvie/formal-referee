"""Codex CLI adapter with strict offline/filesystem wall support."""
from __future__ import annotations

import os
import re
from pathlib import Path

from .base import ProviderAdapter

DISABLED_HOSTED = (
    "apps",
    "plugins",
    "remote_plugin",
    "browser_use",
    "browser_use_external",
    "browser_use_full_cdp_access",
    "in_app_browser",
    "computer_use",
    "image_generation",
    "multi_agent",
    "skill_mcp_dependency_install",
)
TOKEN_RE = re.compile(r"tokens?\s+used[:\s]+([\d,]+)", re.I)


class CodexAdapter(ProviderAdapter):
    name = "codex"
    supports_resume = False

    def build_command(
        self,
        prompt_text: str,
        worktree: Path,
        main_dir: Path,
        model: str,
        effort: str,
        role: str,
        wall: bool = False,
        extra_ro: list[Path] | None = None,
        continue_session: bool = False,
    ) -> tuple[list[str], dict[str, str]]:
        env = dict(os.environ)
        wall_tmp = worktree / ".agent" / "tmp"
        wall_tmp.mkdir(parents=True, exist_ok=True)
        env["TMPDIR"] = str(wall_tmp)
        env["GIT_TERMINAL_PROMPT"] = "0"

        cmd = ["codex", "exec"]
        if wall:
            elan = Path(env.get("ELAN_HOME") or (Path.home() / ".elan"))
            fs_entries = [
                '":minimal"="read"',
                '"/usr"="read"',
                '"/etc"="read"',
                f'"{elan}"="read"',
                f'"{main_dir}"="read"',
            ]
            seen = {str(main_dir), str(worktree)}
            for d in extra_ro or []:
                ds = str(d)
                if d.is_dir() and ds not in seen:
                    seen.add(ds)
                    fs_entries.append(f'"{ds}"="read"')
            fs_entries.extend([f'"{worktree}"="write"', '":tmpdir"="write"'])
            fs_str = ",".join(fs_entries)
            cmd.extend(["--ignore-user-config", "--strict-config"])
            for feat in DISABLED_HOSTED:
                cmd.extend(["--disable", feat])
            cmd.extend([
                "-c", 'web_search="disabled"',
                "-c", f"permissions.wall={{filesystem={{{fs_str}}}}}",
                "-c", 'default_permissions="wall"',
            ])
        cmd.extend([
            "--skip-git-repo-check",
            "-C", str(worktree),
            "-o", str(worktree / ".agent" / "last-message.md"),
            "-m", model,
            "-c", f'model_reasoning_effort="{effort}"',
            prompt_text,
        ])
        return cmd, env

    def parse_usage(self, log_path: Path, worktree: Path) -> dict[str, int | None]:
        if not log_path.is_file():
            return {"tokens_in": None, "tokens_out": None}
        text = log_path.read_text(encoding="utf-8", errors="replace")
        hits = TOKEN_RE.findall(text)
        if not hits:
            return {"tokens_in": None, "tokens_out": None}
        total = int(hits[-1].replace(",", ""))
        return {"tokens_in": total, "tokens_out": None}
