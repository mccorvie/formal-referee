"""Claude Code CLI adapter with tool allowlisting and isolated GitHub credentials."""
from __future__ import annotations

import json
import os
from pathlib import Path

from .base import ProviderAdapter


class ClaudeAdapter(ProviderAdapter):
    name = "claude"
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
        no_gh = worktree / ".agent" / "no-gh"
        no_gh.mkdir(parents=True, exist_ok=True)
        env["GH_CONFIG_DIR"] = str(no_gh)
        env["GIT_TERMINAL_PROMPT"] = "0"
        tmp = worktree / ".agent" / "tmp"
        tmp.mkdir(parents=True, exist_ok=True)
        env["TMPDIR"] = str(tmp)

        tools = ["Bash", "Read", "Edit", "Write", "Grep", "Glob"]
        if role == "scout" and not wall:
            tools.extend(["WebSearch", "WebFetch"])

        cmd = [
            "claude",
            "-p", prompt_text,
            "--permission-mode", "auto",
            "--permission-prompts", "none",
            "--output-format", "json",
        ]
        if model:
            cmd.extend(["--model", model])
        if effort:
            cmd.extend(["--effort", effort])
        cmd.extend(["--allowedTools", *tools])
        return cmd, env

    def parse_usage(self, log_path: Path, worktree: Path) -> dict[str, int | None]:
        msg = worktree / ".agent" / "last-message.md"
        if not msg.is_file():
            return {"tokens_in": None, "tokens_out": None}
        try:
            data = json.loads(msg.read_text(encoding="utf-8"))
            usage = data.get("usage") or {}
            return {
                "tokens_in": usage.get("input_tokens"),
                "tokens_out": usage.get("output_tokens"),
            }
        except (ValueError, OSError):
            return {"tokens_in": None, "tokens_out": None}
