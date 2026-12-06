"""Antigravity CLI (`agy`) adapter with 3-layer offline wall & 5-hour quota wait-and-resume.

Implements the exact verified 3-layer fence for headless `agy` workers:
  1. Shell networking blocked via `--sandbox` + `--mode accept-edits` + `proceed-in-sandbox`.
  2. Direct URL reads / MCP / `/tmp` blocked via per-session `--settings` deny rules.
  3. Built-in `search_web` & subagents blocked via custom `--agent offline` allowlist AND
     a deterministic `PreToolUse` hook inside an isolated `HOME` directory.
Also detects Antigravity's rolling 5-hour quota message (`RESOURCE_EXHAUSTED ... Resets in Xm`)
so the runner sleeps until reset and resumes cleanly with `--continue`.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .base import ProviderAdapter

QUOTA_RE = re.compile(r"RESOURCE_EXHAUSTED[^\n]*Resets in\s+([0-9hms]+)")
UNIT_RE = re.compile(r"(\d+)([hms])")

OFFLINE_AGENT_MD = """---
name: offline
description: Offline Lean formalization worker with no web, browser, MCP, or subagent tools.
mainAgent: true
subagent: false
commandExecutionPolicy: sandbox
tools:
  - read_file
  - write_file
  - edit_file
  - run_command
  - manage_task
---
Work strictly on local workspace files using the Lean toolchain. You have no network or web tools.
"""

OFFLINE_HOOKS = {
    "block-web-tools": {
        "PreToolUse": [
            {
                "matcher": "search_web|browser_.*|call_mcp_tool|mcp_.*|invoke_subagent|run_workflow",
                "hooks": [
                    {
                        "type": "command",
                        "command": 'printf \'{"decision":"deny","reason":"Web, MCP, and subagent tools are disabled behind the wall."}\'',
                    }
                ],
            }
        ]
    }
}


def ensure_agy_fence(agy_home: Path) -> None:
    agent_dir = agy_home / ".gemini" / "config" / "agents" / "offline"
    agent_dir.mkdir(parents=True, exist_ok=True)
    agent_md = agent_dir / "agent.md"
    if not agent_md.is_file():
        agent_md.write_text(OFFLINE_AGENT_MD, encoding="utf-8")
    hooks_json = agy_home / ".gemini" / "config" / "hooks.json"
    if not hooks_json.is_file():
        hooks_json.write_text(json.dumps(OFFLINE_HOOKS, indent=2) + "\n", encoding="utf-8")


def parse_quota_reset_seconds(text: str, padding_seconds: int = 90) -> int | None:
    matches = QUOTA_RE.findall(text)
    if not matches:
        return None
    raw = matches[-1]
    total = 0
    for val_s, unit in UNIT_RE.findall(raw):
        val = int(val_s)
        if unit == "h":
            total += val * 3600
        elif unit == "m":
            total += val * 60
        elif unit == "s":
            total += val
    return total + padding_seconds if total > 0 else padding_seconds


class AgyAdapter(ProviderAdapter):
    name = "agy"
    supports_resume = True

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
        elan = Path(env.get("ELAN_HOME") or (Path.home() / ".elan"))
        wt_root = worktree.parent
        agy_home = Path(self.cfg.get("isolated_home") or (wt_root / ".agy-home"))
        tmp = worktree / ".agent" / "tmp"
        tmp.mkdir(parents=True, exist_ok=True)
        env["ELAN_HOME"] = str(elan)
        env["TMPDIR"] = str(tmp)
        env["GIT_TERMINAL_PROMPT"] = "0"

        allow_rules = [f"read_file({elan})", f"read_file({main_dir})"]
        for d in extra_ro or []:
            if d.is_dir():
                allow_rules.append(f"read_file({d})")

        settings_path = worktree / ".agent" / "agy-settings.json"
        settings = {
            "enableTerminalSandbox": True,
            "toolPermission": "proceed-in-sandbox",
            "allowNonWorkspaceAccess": False,
            "trustedWorkspaces": [str(wt_root)],
            "permissions": {
                "allow": allow_rules,
                "deny": [
                    "read_url(*)",
                    "execute_url(*)",
                    "download_url(*)",
                    "mcp(*)",
                    "read_file(/tmp)",
                    "write_file(/tmp)",
                    "read_file(/var/tmp)",
                    "write_file(/var/tmp)",
                ],
            },
        }
        settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")

        cmd = ["agy", "-p", prompt_text]
        cmd.append("--continue" if continue_session else "--new-project")
        cmd.extend([
            "--sandbox",
            "--mode", "accept-edits",
            "--model", model,
            "--settings", str(settings_path),
            "--disable-slash-commands",
            "--output-format", "text",
        ])
        if wall:
            ensure_agy_fence(agy_home)
            env["HOME"] = str(agy_home)
            cmd.extend(["--agent", "offline"])
        return cmd, env

    def detect_quota_wait_seconds(self, log_path: Path) -> int | None:
        if not log_path.is_file():
            return None
        tail = "\n".join(log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-25:])
        return parse_quota_reset_seconds(tail)
