"""Render every incident into its own folder, with an id that gives nothing away."""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .incidents import INCIDENTS, Incident
from .world import World

SEED = 20261216


def opaque_id(name: str) -> str:
    return "inc-" + hashlib.sha256(f"{SEED}:{name}".encode()).hexdigest()[:6]


def source_version() -> str:
    return hashlib.sha256(b"".join(p.read_bytes() for p in sorted(Path(__file__).parent.glob("*.py")))).hexdigest()


def _unlock(remove, path, _error) -> None:
    os.chmod(path, stat.S_IWRITE)  # git marks its objects read-only
    remove(path)


def build_one(incident: Incident, root: Path) -> Path:
    folder = root / opaque_id(incident.name)
    stamp = folder / ".built"
    if stamp.is_file() and stamp.read_text() == source_version():
        return folder
    world = World(SEED + int(opaque_id(incident.name)[4:], 16) % 9973)
    incident.fault(world)
    if folder.exists():
        shutil.rmtree(folder, onexc=_unlock)
    folder.mkdir(parents=True)
    world.save(folder, incident.signal)
    stamp.write_text(source_version())
    return folder


def build_all(root: Path, split: str | None = None) -> Path:
    chosen = [i for i in INCIDENTS.values() if split in (None, i.split)]
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda i: build_one(i, root), chosen))
    return root


def main() -> None:
    p = argparse.ArgumentParser(description="Build the simulated platform")
    p.add_argument("--out", type=Path, default=Path("var/incidents"))
    a = p.parse_args()
    build_all(a.out)
    print(f"Built {len(INCIDENTS)} incidents in {a.out}")


if __name__ == "__main__":
    main()
