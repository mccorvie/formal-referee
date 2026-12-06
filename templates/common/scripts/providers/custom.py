"""Generic shell-command provider adapter for custom CLIs or local provers (e.g., Goedel-Prover-V3)."""
from __future__ import annotations

import os
import shlex
from pathlib import Path

from .base import ProviderAdapter


class CustomAdapter(ProviderAdapter):
    name = "custom"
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
        tpl = str(self.cfg.get("command_template") or "").strip()
        if not tpl:
            raise ValueError(
                "custom provider requires [providers.custom] command_template in config/models.toml"
            )
        prompt_file = worktree / ".agent" / "PROMPT.md"
        formatted = tpl.format(
            worktree=str(worktree),
            main_dir=str(main_dir),
            prompt_file=str(prompt_file),
            model=model,
            effort=effort,
            role=role,
        )
        env = dict(os.environ)
        env["GIT_TERMINAL_PROMPT"] = "0"
        tmp = worktree / ".agent" / "tmp"
        tmp.mkdir(parents=True, exist_ok=True)
        env["TMPDIR"] = str(tmp)
        return shlex.split(formatted), env
