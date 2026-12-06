#!/usr/bin/env python3
"""Download the newest verified `main-state` artifact for `--base` (or an ancestor) from GitHub Actions.

Only artifacts uploaded by a workflow run on this repository's own `main` branch are accepted
(never fork artifacts and never GitHub Actions caches, which forks could poison).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

SHA = re.compile(r"[0-9a-f]{40}")
MAX_BYTES = 2 * 1024 ** 3


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Restore verified main-state build cache for a base SHA.")
    p.add_argument("--work", required=True)
    p.add_argument("--base", required=True)
    p.add_argument("--out", required=True)
    args = p.parse_args(argv)

    repo, repo_id = os.environ["GH_REPO"], int(os.environ["REPO_ID"])
    work, out = Path(args.work), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    listing = json.loads(
        subprocess.run(
            ["gh", "api", f"repos/{repo}/actions/artifacts?name=main-state&per_page=50"],
            check=True, capture_output=True, text=True,
        ).stdout
    )
    chosen = None
    for artifact in sorted(listing.get("artifacts", []), key=lambda a: a["created_at"], reverse=True):
        run = artifact.get("workflow_run") or {}
        sha = str(run.get("head_sha"))
        if (
            artifact.get("expired")
            or run.get("repository_id") != repo_id
            or run.get("head_repository_id") != repo_id
            or run.get("head_branch") != "main"
            or not SHA.fullmatch(sha)
            or artifact.get("size_in_bytes", MAX_BYTES + 1) > MAX_BYTES
        ):
            continue
        if subprocess.run(["git", "merge-base", "--is-ancestor", sha, args.base], cwd=work).returncode == 0:
            chosen = (artifact, sha)
            break
    if not chosen:
        print("no saved main-state artifact; main will be built from scratch")
        return 0

    artifact, sha = chosen
    archive = out / "main-state.zip"
    with archive.open("wb") as target:
        subprocess.run(["gh", "api", f"repos/{repo}/actions/artifacts/{artifact['id']}/zip"], check=True, stdout=target)
    with zipfile.ZipFile(archive) as bundle:
        for name in ("meta.json", "signatures.txt", "build.tar.zst"):
            with bundle.open(name) as src, (out / name).open("wb") as dst:
                shutil.copyfileobj(src, dst)
    archive.unlink()
    if json.loads((out / "meta.json").read_text(encoding="utf-8")).get("sha") != sha:
        print("saved main-state SHA mismatch; ignored")
        return 0
    build = work / ".lake" / "build"
    shutil.rmtree(build, ignore_errors=True)
    (work / ".lake").mkdir(exist_ok=True)
    subprocess.run(
        ["tar", "-C", str(work / ".lake"), "--no-same-owner", "-I", "zstd", "-xf", str(out / "build.tar.zst")],
        check=True,
    )
    (out / "build.tar.zst").unlink()
    if sha == args.base:
        (out / "signatures.txt").rename(out / f"signatures-{sha}.txt")
        print(f"restored build and signatures of main at {sha[:12]}")
    else:
        print(f"restored ancestor build of main at {sha[:12]} (incremental build will update to {args.base[:12]})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
