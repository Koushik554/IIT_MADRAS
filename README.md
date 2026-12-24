# Incident agent

Give it one abnormal signal from a data platform. It decides whether the signal is a real incident, works out what broke, where and why, and shows the evidence for each claim. It only reads.

This is Level 01 (Observe, Detect, Diagnose) of the IITM FedEx SMART Center hackathon.

## Run it

You need [uv](https://docs.astral.sh/uv/) and git. Then give it access to one model.

**Claude** (default, billed to your Console account):

```
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

**Gemini** (has a free tier): create a key at [Google AI Studio](https://aistudio.google.com/apikey), set it as `GEMINI_API_KEY`, and add `--model gemini-helium` to each command below. The free tier limits requests per minute and per day; the agent waits out the minute limit and stops with a message at the daily one. Google may use free-tier content to improve its products, so do not use it with real company data.

One command installs everything, builds the simulated platform and investigates an incident:

```
uv run incident-agent demo
uv run incident-agent demo --model gemini-helium   # the same, on Gemini
```

Each run writes three files to `runs/<incident>-<time>/`:

| File | Contents |
|---|---|
| `report.md` | The diagnosis for the engineer |
| `report.json` | The same, for machines, with evidence, model versions and token totals |
| `trace.jsonl` | Every step: reasoning summary, look-up, hypothesis change, rejection and review |

## Point it at your own incident

Put whatever you have in one folder. Nothing needs a particular name.

| In the folder | What the agent can do with it |
|---|---|
| Logs, CSV, JSON, YAML, documents | List, read and search |
| SQLite databases | Describe tables, run SELECT, profile columns |
| Git repositories | Read history, diffs and files at any commit |

```
uv run incident-agent sources --platform path/to/folder
uv run incident-agent investigate --signal alert.json --platform path/to/folder
```

`--signal` also takes plain text. To reach another system, add a connector: a class whose `tools()` returns `Tool` objects ([example](src/incident_agent/connectors/files.py)), registered in [discover.py](src/incident_agent/connectors/discover.py).

## How it works

1. **Triage.** Incident, false alarm or unclear, with domain and severity.
2. **Investigate.** At least two competing explanations, each with evidence for and against.
3. **Diagnose.** Root cause, causal chain, timeline, impact, confidence and missing evidence.
4. **Check.** Code verifies every quote. A second model call, with a fresh context, challenges the claims. Code then caps the confidence.

The [design document](docs/DESIGN.md) explains the choices.

## Safety

- **Read-only.** There is no write tool. SQLite opens read-only and refuses anything but SELECT; git runs five read commands. Each report states whether the files changed during the run.
- **Masking.** Secrets and personal data are replaced before the model, the trace or the report sees them. Personal-data columns can be profiled but not read. Masking works by pattern, so an unusual secret format could slip through.
- **Untrusted data.** Retrieved text is delimited and never treated as instructions. Text that looks like an instruction is listed in the report.

## Test it

```
uv run pytest -n 4                      # no model calls
uv run python -m evals.run --set dev    # 12 incidents, billed
uv run python -m evals.run --set dev --next 2 --out runs/dev   # repeat daily to stay within a free request limit
uv run python -m evals.run --set held_out   # 6 incidents, billed; do not tune against these
# on a free Gemini key, add: --model gemini-helium --parallel 1
```

The tests need no API access. They check the safety rules, the investigation loop with a scripted model, and that the evidence for every simulated incident can be reached with the agent's tools.

The simulator covers all nine failure classes in the brief, plus false alarms, missing logs and planted instructions. Its answer key is in `evals/`, outside the folder the agent reads.

## Licence

MIT. Dependencies are listed in the [usage declaration](docs/USAGE.md).
