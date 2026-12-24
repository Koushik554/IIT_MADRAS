from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from rich.console import Console
from rich.markdown import Markdown
from rich.markup import escape

from . import report
from .agent import Investigator, Limits
from .connectors import discover, fingerprint
from .evidence import EvidenceStore
from .llm import DEFAULT_MODEL, Model, ModelError, create_model
from .masking import Masker
from .trace import Trace


def investigate(signal: str, platform: Path, out: Path, model: Model, incident_id: str, listener=None, limits: Limits = Limits()) -> dict:
    """Run one investigation and write report.json, report.md and trace.jsonl to `out`."""
    if out.resolve().is_relative_to(platform.resolve()):
        raise ValueError("the output folder must be outside the investigated folder")
    masker = Masker()
    store = EvidenceStore(masker)
    tools = discover(platform, masker)
    if not tools:
        raise ValueError(f"nothing readable in {platform}")
    before = fingerprint(platform)
    trace = Trace(out / "trace.jsonl", listener)
    outcome = Investigator(model, tools, store, trace, limits).run(signal)
    result = report.build(masker.mask(incident_id), outcome, store, model, fingerprint(platform) == before)
    # Model prose is masked again in case it reassembled something.
    text = masker.mask(json.dumps(result, indent=2, ensure_ascii=False))
    result = json.loads(text)
    (out / "report.json").write_text(text, encoding="utf-8")
    (out / "report.md").write_text(report.markdown(result), encoding="utf-8")
    return result


def _printer(console: Console):
    def show(kind: str, d: dict) -> None:
        line = None
        if kind == "model" and (d["thinking"] or d["text"]):
            line = f"[dim]{escape(' '.join((d['text'] or d['thinking']).split())[:300])}[/]"
        elif kind == "evidence":
            args = ", ".join(f"{k}={v}" for k, v in d["args"].items())
            line = f"[cyan]{d['id']}[/] {d['tool']} [dim]{escape(args)}[/]" + ("  [yellow]instruction-like text, ignored[/]" if d["instruction_like"] else "")
        elif kind == "tool_error":
            line = f"[yellow]{d['tool']}: {escape(d['error'])}[/]"
        elif kind == "record_triage":
            line = f"[bold]Triage:[/] {d['verdict']}, {d['domain']}, {d['severity']}"
        elif kind == "update_hypotheses":
            line = "[bold]Hypotheses[/]\n" + "\n".join(f"  {h['id']} [{'green' if h['status'] == 'supported' else 'red' if h['status'] == 'refuted' else 'white'}]{h['status']}[/] {escape(h['statement'])}" for h in d["hypotheses"])
        elif kind == "rejected":
            line = f"[red]Rejected {d['what']}:[/] {escape('; '.join(d['errors']))}"
        elif kind == "challenged":
            line = f"[magenta]Reviewer challenge:[/] {escape('; '.join(d['points']))}"
        elif kind == "finished":
            line = f"[bold]Finished:[/] {d['because']}; confidence {d['final_confidence']}"
        if line:
            console.print(line)

    return show


def add_model_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--model", default=DEFAULT_MODEL, help="a Claude or Gemini model id, such as gemini-helium (default: %(default)s)")
    p.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="incident-agent", description="Diagnose one abnormal signal. Reads only.")
    sub = p.add_subparsers(dest="command", required=True)
    inv = sub.add_parser("investigate", help="investigate a signal")
    inv.add_argument("--signal", required=True, help="file holding the alert (JSON or text), or the alert text itself")
    inv.add_argument("--platform", required=True, type=Path, help="folder with databases, git repositories, logs and documents")
    inv.add_argument("--out", type=Path, help="output folder (default: runs/<name>-<time>)")
    add_model_options(inv)
    src = sub.add_parser("sources", help="show what the agent can read in a folder")
    src.add_argument("--platform", required=True, type=Path)
    demo = sub.add_parser("demo", help="build the simulated platform and investigate one incident")
    demo.add_argument("--incident", help="incident id (default: the first)")
    add_model_options(demo)
    a = p.parse_args(argv)
    console = Console()

    try:
        if a.command == "sources":
            for t in discover(a.platform, Masker()):
                console.print(f"[cyan]{t.name}[/] [dim]({t.source})[/] {escape(t.description)}")
            return 0
        if a.command == "demo":
            platform, signal = _demo_incident(a.incident)
            name, out = platform.parent.name, None
        else:
            path = Path(a.signal)
            is_file = len(a.signal) < 1000 and path.is_file()
            signal = path.read_text(encoding="utf-8") if is_file else a.signal
            platform, out = a.platform, a.out
            name = platform.resolve().parent.name if is_file and path.stem == "signal" else (path.stem if is_file else "signal")
        name = re.sub(r"[^\w-]+", "-", name).strip("-")[:60] or "incident"
        out = out or Path("runs") / f"{name}-{datetime.now():%Y%m%d-%H%M%S}"
        result = investigate(signal, platform, out, create_model(a.model, a.effort), name, _printer(console))
    except (OSError, ValueError, ModelError) as e:
        console.print(f"[red]{escape(str(e))}[/]")
        return 2
    except Exception as e:
        import anthropic

        if isinstance(e, (anthropic.AnthropicError, TypeError)) and ("auth" in str(e).lower() or isinstance(e, anthropic.AuthenticationError)):
            console.print("[red]No working model credentials.[/] Run `ant auth login` or set ANTHROPIC_API_KEY, then try again.")
        elif isinstance(e, anthropic.AnthropicError):
            console.print(f"[red]Model API error:[/] {escape(str(e))}")
        else:
            raise
        return 2
    console.rule()
    console.print(Markdown(report.markdown(result)))
    console.print(f"Saved to {out}")
    return 0


def _demo_incident(incident: str | None) -> tuple[Path, str]:
    from importlib import import_module  # demo only: the agent itself never depends on the simulator

    root = import_module("simulator.build").build_all(Path("var/incidents"))
    ids = sorted(p.name for p in root.iterdir() if p.is_dir())
    chosen = incident or ids[0]
    if chosen not in ids:
        raise ValueError(f"unknown incident {chosen!r}; choose from {', '.join(ids)}")
    return root / chosen / "platform", (root / chosen / "signal.json").read_text(encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
