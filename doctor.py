#!/usr/bin/env python3
"""Check host dependencies, Lean toolchain, PDF tools, bwrap/AppArmor sandboxing, and AI CLIs.

    python3 doctor.py [--mode local|crowd] [--wall] [--json] [--strict]
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "templates" / "common" / "scripts"))
import doctor as _doctor  # noqa: E402

if __name__ == "__main__":
    sys.exit(_doctor.main())
