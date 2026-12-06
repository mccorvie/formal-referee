"""Pluggable provider adapter registry (codex, claude, agy, custom)."""
from __future__ import annotations

from .agy import AgyAdapter
from .base import ProviderAdapter, RunSpec, load_role_config
from .claude import ClaudeAdapter
from .codex import CodexAdapter
from .custom import CustomAdapter

ADAPTERS: dict[str, type[ProviderAdapter]] = {
    "codex": CodexAdapter,
    "claude": ClaudeAdapter,
    "agy": AgyAdapter,
    "custom": CustomAdapter,
}


def get_adapter(name: str, provider_cfg: dict | None = None) -> ProviderAdapter:
    cls = ADAPTERS.get(name)
    if cls is None:
        raise ValueError(f"Unknown provider {name!r}; expected one of: {', '.join(sorted(ADAPTERS))}")
    return cls(provider_cfg or {})


__all__ = ["ADAPTERS", "ProviderAdapter", "RunSpec", "get_adapter", "load_role_config"]
