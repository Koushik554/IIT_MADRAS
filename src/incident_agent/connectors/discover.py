"""Look at a folder and connect to whatever is in it. No file name is required."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path

from ..masking import Masker
from .base import Tool
from .files import Files
from .git import GitRepo
from .sqlite import connect
from .telemetry import TABLES, Telemetry
from .warehouse import Warehouse


def _is_sqlite(p: Path) -> bool:
    with p.open("rb") as f:
        return f.read(16) == b"SQLite format 3\x00"


def _is_git(p: Path) -> bool:
    return (p / ".git").exists() or ((p / "HEAD").is_file() and (p / "objects").is_dir() and (p / "refs").is_dir())


def _tables(p: Path) -> set[str]:
    db = connect(p)
    try:
        return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    except sqlite3.DatabaseError:
        return set()
    finally:
        db.close()


def _unique(base: str, used: set[str]) -> str:
    base = re.sub(r"\W+", "_", base).strip("_").lower()[:30] or "source"
    name, i = base, 2
    while name in used:
        name, i = f"{base}_{i}", i + 1
    used.add(name)
    return name


def discover(root: Path, masker: Masker) -> list[Tool]:
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f"no such folder: {root}")
    tools: list[Tool] = []
    claimed: set[Path] = set()
    used: set[str] = set()
    have_telemetry = False

    repos = [p for p in [root, *sorted(d for d in root.rglob("*") if d.is_dir() and "node_modules" not in d.parts)] if _is_git(p)]
    repos = [p for p in repos if not any(p != q and p.is_relative_to(q) for q in repos)]
    for repo in repos:
        if repo != root:
            claimed.add(repo)
        tools += GitRepo(repo, masker, _unique("repo" if len(repos) == 1 else repo.name.removesuffix(".git"), used)).tools()

    for p in sorted(root.rglob("*")):
        if not p.is_file() or any(p.is_relative_to(c) for c in claimed) or ".git" in p.parts or p.stat().st_size < 16 or not _is_sqlite(p):
            continue
        claimed.add(p)
        if TABLES <= _tables(p) and not have_telemetry:
            have_telemetry = True
            tools += Telemetry(p).tools()
        else:
            tools += Warehouse(p, _unique(p.stem, used)).tools()

    files = Files(root, claimed)
    if files.any():
        tools += files.tools()
    return tools


def fingerprint(root: Path) -> str:
    """Hash of every file under root, to show an investigation changed nothing."""
    h = hashlib.sha256()
    for p in sorted(Path(root).rglob("*")):
        if p.is_file():
            h.update(p.relative_to(root).as_posix().encode() + b"\0")
            with p.open("rb") as f:
                h.update(hashlib.file_digest(f, "sha256").digest())
    return h.hexdigest()
