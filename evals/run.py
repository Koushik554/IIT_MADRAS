"""Investigate every simulated incident and score the reports."""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from incident_agent.cli import add_model_options, investigate
from incident_agent.llm import create_model
from simulator.build import build_all, opaque_id
from simulator.incidents import INCIDENTS

from .score import ANSWERS, score


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--set", choices=["dev", "held_out"], default="dev")
    p.add_argument("--only", nargs="+", help="incidents by name")
    p.add_argument("--next", type=int, metavar="N", help="with --out: run only the first N incidents that have no report there yet, for a daily request limit")
    p.add_argument("--parallel", type=int, default=3)
    p.add_argument("--out", type=Path, help="reuse a folder to continue: incidents that already have a report there are only scored again")
    add_model_options(p)
    a = p.parse_args()
    names = a.only or [n for n, i in INCIDENTS.items() if i.split == a.set]
    out = a.out or Path("runs") / f"eval-{"-".join(a.only) if a.only else a.set}-{datetime.now():%Y%m%d-%H%M%S}"
    if a.next is not None:
        waiting = [n for n in names if not (out / opaque_id(n) / "report.json").exists()]
        names = [n for n in names if n not in waiting[a.next:]]
        print(f"{len(waiting)} waiting, running {', '.join(waiting[:a.next]) or 'none'}", flush=True)
    root = build_all(Path("var/incidents"))

    def one(name: str) -> dict:
        folder = root / opaque_id(name)
        done = out / folder.name / "report.json"
        try:
            report = json.loads(done.read_text(encoding="utf-8")) if done.exists() else investigate((folder / "signal.json").read_text(encoding="utf-8"), folder / "platform", out / folder.name, create_model(a.model, a.effort), folder.name)
        except Exception as e:  # reported apart from wrong answers; the rest carry on
            return {"incident": name, "id": folder.name, "passed": False, "error": f"{type(e).__name__}: {e}"[:300]}
        checks = score(ANSWERS[name], report)
        d = report["diagnosis"]
        row = {"incident": name, "id": folder.name, "class": ANSWERS[name]["class"], "passed": all(checks.values()), "failed_checks": [k for k, v in checks.items() if not v],
               "confidence": d["confidence"], "status": d["status"], "usage": report["run"]["usage"], "tool_calls": report["run"]["tool_calls"]["total"]}
        print(f"{'PASS' if row['passed'] else 'FAIL'} {name} confidence={row['confidence']} {' '.join(row['failed_checks'])}", flush=True)
        return row

    with ThreadPoolExecutor(a.parallel) as pool:
        rows = list(pool.map(one, names))
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps({"set": a.only or a.set, "model": a.model, "effort": a.effort, "results": rows}, indent=2), encoding="utf-8")
    for r in rows:
        if "error" in r:
            print(f"ERROR {r['incident']}: {r['error']}")
    ran = [r for r in rows if "error" not in r]
    print(f"{sum(r['passed'] for r in ran)} of {len(ran)} passed; {len(rows) - len(ran)} could not run. Details in {out}")


if __name__ == "__main__":
    main()
