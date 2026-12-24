"""History and contents of a git repository through a fixed set of read commands."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from pydantic import Field

from ..masking import Masker
from .base import Args, Tool, ToolError

_READ_COMMANDS = {"log", "show", "grep", "ls-tree", "rev-parse"}
_REV = re.compile(r"^[A-Za-z0-9][\w./~^-]{0,100}$")


class CommitsArgs(Args):
    since: str | None = Field(None, description="ISO time, such as 2026-01-31T00:00:00Z")
    until: str | None = None
    path: str | None = Field(None, description="Only commits touching this path.")
    limit: int = Field(30, ge=1, le=100)


class ShowArgs(Args):
    commit: str


class ReadArgs(Args):
    path: str
    ref: str = Field("HEAD", description="Commit or branch. Use <commit>~1 for the version before a commit.")


class GrepArgs(Args):
    text: str = Field(description="Literal text to find, case-insensitive.")
    ref: str = "HEAD"


class NoArgs(Args):
    pass


class GitRepo:
    def __init__(self, path: Path, masker: Masker, name: str = "repo") -> None:
        self.path, self.masker, self.name = path, masker, name

    def _git(self, command: str, *args: str) -> str:
        assert command in _READ_COMMANDS
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env |= {"GIT_OPTIONAL_LOCKS": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1"}
        base = ["git", "--no-pager", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", f"safe.directory={self.path.resolve().as_posix()}"]
        try:
            p = subprocess.run([*base, "-C", str(self.path), command, *args], capture_output=True, env=env, timeout=20, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as e:
            raise ToolError("git took too long; narrow the request") from e
        if p.returncode and not (command == "grep" and p.returncode == 1):
            raise ToolError(p.stderr.decode("utf-8", "replace").strip()[:400] or "git failed")
        return p.stdout.decode("utf-8", "replace")

    @staticmethod
    def _rev(rev: str) -> str:
        if not _REV.match(rev) or ".." in rev:
            raise ToolError(f"not a valid commit or branch: {rev!r}")
        return rev

    def _people(self, text: str) -> str:
        return re.sub(r"\x01(.*?)\x01", lambda m: self.masker.placeholder("PERSON", m[1]), text)

    def commits(self, a: CommitsArgs) -> str:
        args = ["--no-ext-diff", "--no-textconv", f"-n{a.limit}", "--date=format-local:%Y-%m-%dT%H:%M:%SZ", "--stat=100", "--format=%n%h %cI %x01%an%x01%n  %s"]
        args += [f"--since={a.since}"] if a.since else []
        args += [f"--until={a.until}"] if a.until else []
        out = self._git("log", *args, "HEAD", *(["--", a.path] if a.path else []))
        return self._people(out).strip() or "0 commits matched"

    def show(self, a: ShowArgs) -> str:
        out = self._git("show", "--no-ext-diff", "--no-textconv", "--format=%H%n%cI %x01%an%x01%n%n%B", self._rev(a.commit), "--")
        return self._people(out)

    def read(self, a: ReadArgs) -> str:
        return self._git("show", "--no-ext-diff", "--no-textconv", f"{self._rev(a.ref)}:{a.path}")

    def grep(self, a: GrepArgs) -> str:
        return self._git("grep", "-n", "-i", "-I", "-F", "-e", a.text, self._rev(a.ref), "--") or "0 matches"

    def files(self, _: NoArgs) -> str:
        return self._git("ls-tree", "-r", "--name-only", "HEAD")

    def tools(self) -> list[Tool]:
        n = self.name
        return [
            Tool(f"list_{n}_files", "git", f"List files in the {n} git repository.", NoArgs, self.files),
            Tool(f"list_{n}_commits", "git", f"Commits in {n}, newest first, with the files each one touched.", CommitsArgs, self.commits),
            Tool(f"show_{n}_commit", "git", f"Message and full diff of one {n} commit.", ShowArgs, self.show),
            Tool(f"read_{n}_file", "git", f"Read a file from {n} at any commit.", ReadArgs, self.read),
            Tool(f"search_{n}", "git", f"Find text in {n} at any commit.", GrepArgs, self.grep),
        ]
