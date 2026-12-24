"""Any folder of logs, configuration, exports or documents, in any text format."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from pydantic import Field

from .base import Args, Tool, ToolError

MAX_SEARCH_BYTES = 50_000_000


class ListArgs(Args):
    pass


class ReadArgs(Args):
    path: str
    first_line: int = Field(1, ge=1)
    line_count: int = Field(200, ge=1, le=1000)


class SearchArgs(Args):
    text: str = Field(description="Literal text to find, case-insensitive.")
    path: str | None = Field(None, description="Limit the search to this file.")
    context_lines: int = Field(0, ge=0, le=10)


class Files:
    def __init__(self, root: Path, skip: set[Path] = frozenset()) -> None:
        self.root = root.resolve()
        self.skip = {p.resolve() for p in skip}

    def _files(self) -> Iterator[Path]:
        stack = [self.root]
        while stack:
            for p in sorted(stack.pop().iterdir()):
                r = p.resolve()
                if r in self.skip or not r.is_relative_to(self.root) or p.name == ".git":
                    continue
                if p.is_dir():
                    if not p.is_symlink():
                        stack.append(p)
                elif p.is_file():
                    yield p

    def _open(self, rel: str) -> Path:
        p = (self.root / rel).resolve()
        if not p.is_relative_to(self.root) or any(p == s or p.is_relative_to(s) for s in self.skip) or not p.is_file():
            raise ToolError(f"no such file: {rel!r}")
        return p

    def any(self) -> bool:
        return next(self._files(), None) is not None

    def list(self, _: ListArgs) -> str:
        rows = [f"{p.relative_to(self.root).as_posix()} ({p.stat().st_size} bytes)" for p in self._files()]
        return "\n".join([f"{len(rows)} files", *rows[:500]])

    def read(self, a: ReadArgs) -> str:
        out, total = [], 0
        with self._open(a.path).open(encoding="utf-8", errors="replace") as f:
            for total, line in enumerate(f, 1):
                if a.first_line <= total < a.first_line + a.line_count:
                    out.append(line.rstrip("\n")[:2000])
        return f"{a.path}: lines {a.first_line}-{a.first_line + len(out) - 1} of {total}\n" + "\n".join(out)

    def search(self, a: SearchArgs) -> str:
        needle, hits, total, seen = a.text.lower(), [], 0, 0
        if not needle:
            raise ToolError("text must not be empty")
        for p in [self._open(a.path)] if a.path else self._files():
            seen += p.stat().st_size
            if seen > MAX_SEARCH_BYTES:
                hits.append("(search stopped at the size limit; name one file to search the rest)")
                break
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            rel = p.relative_to(self.root).as_posix()
            for i, line in enumerate(lines):
                if needle in line.lower():
                    total += 1
                    if total <= 100:
                        lo, hi = max(0, i - a.context_lines), min(len(lines), i + a.context_lines + 1)
                        hits += [f"{rel}:{j + 1}: {lines[j][:500]}" for j in range(lo, hi)]
        return "\n".join([f"{total} lines matched", *hits])

    def tools(self) -> list[Tool]:
        return [
            Tool("list_files", "files", "List loose files: documents, contracts, runbooks, exported logs or configuration.", ListArgs, self.list),
            Tool("read_file", "files", "Read lines from one of those files.", ReadArgs, self.read),
            Tool("search_files", "files", "Find text across those files.", SearchArgs, self.search),
        ]
