"""Base protocol and role-configuration loader for AI provider adapters."""
from __future__ import annotations

import dataclasses
import tomllib
from pathlib import Path


@dataclasses.dataclass(frozen=True)
class RunSpec:
    role: str
    provider: str
    model: str
    effort: str
    chunk_size: int
    timeout_minutes: int
    budget_pool: str
    command_template: str = ""


class ProviderAdapter:
    """Base interface implemented by codex, claude, agy, and custom adapters."""

    name: str = "base"
    supports_resume: bool = False

    def __init__(self, provider_cfg: dict | None = None) -> None:
        self.cfg = provider_cfg or {}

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
        raise NotImplementedError

    def detect_quota_wait_seconds(self, log_path: Path) -> int | None:
        """If the provider hit a rolling quota window, return seconds to sleep before resume."""
        return None

    def parse_usage(self, log_path: Path, worktree: Path) -> dict[str, int | None]:
        """Best-effort token accounting from provider logs."""
        return {"tokens_in": None, "tokens_out": None}


def load_role_config(
    root: Path,
    role: str,
    provider_override: str = "",
    model_override: str = "",
    effort_override: str = "",
) -> tuple[RunSpec, dict]:
    cfg_path = root / "config" / "models.toml"
    data = tomllib.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
    defaults = data.get("defaults", {})
    role_cfg = {**defaults, **data.get("roles", {}).get(role, {})}
    provider = provider_override or role_cfg.get("provider", "codex")
    model = model_override or role_cfg.get("model", "gpt-6.2-sol")
    effort = effort_override or role_cfg.get("effort", "xhigh")
    chunk_size = int(role_cfg.get("chunk_size", 10))
    timeout_minutes = int(role_cfg.get("timeout_minutes", 120))
    budget_pool = str(role_cfg.get("budget_pool", "fanout"))
    prov_block = data.get("providers", {}).get(provider, {})
    return (
        RunSpec(
            role=role,
            provider=provider,
            model=model,
            effort=effort,
            chunk_size=chunk_size,
            timeout_minutes=timeout_minutes,
            budget_pool=budget_pool,
            command_template=str(prov_block.get("command_template", "")),
        ),
        prov_block,
    )
