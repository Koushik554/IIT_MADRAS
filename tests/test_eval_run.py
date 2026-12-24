import json

from evals import run
from simulator.build import opaque_id


def test_next_runs_only_that_many_unfinished_incidents(tmp_path, monkeypatch, capsys):
    called = []

    def investigate(signal, platform, folder, model, incident_id):
        called.append(incident_id)
        report = {"diagnosis": {"confidence": "low", "status": "unknown"}, "run": {"usage": {}, "tool_calls": {"total": 0}}}
        folder.mkdir(parents=True)
        (folder / "report.json").write_text(json.dumps(report), encoding="utf-8")
        return report

    monkeypatch.setattr(run, "investigate", investigate)
    monkeypatch.setattr(run, "create_model", lambda *a: None)
    monkeypatch.setattr(run, "build_all", lambda root: tmp_path / "incidents")
    monkeypatch.setattr(run, "score", lambda answer, report: {"ok": True})
    names = ["quiet_sunday", "slots_cut", "rate_limited"]
    for name in names:
        folder = tmp_path / "incidents" / opaque_id(name)
        folder.mkdir(parents=True)
        (folder / "signal.json").write_text("{}", encoding="utf-8")
    out = tmp_path / "out"
    monkeypatch.setattr("sys.argv", ["run", "--only", *names, "--next", "2", "--parallel", "1", "--out", str(out)])

    run.main()
    assert called == [opaque_id(n) for n in names[:2]]
    run.main()
    assert called == [opaque_id(n) for n in names]
    run.main()
    assert len(called) == 3 and "0 waiting, running none" in capsys.readouterr().out
    assert len(json.loads((out / "summary.json").read_text(encoding="utf-8"))["results"]) == 3
