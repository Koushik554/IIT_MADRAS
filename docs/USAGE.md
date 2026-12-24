# Usage declaration

| Item | Value |
|---|---|
| Model | Claude Opus 5.6 (`claude-opus-5-6`), changeable with `--model`. The API requires 30-day data retention for it |
| Fallback | If a safety classifier declines a request, the API may answer with another Claude model. Each report lists the models that actually served it |
| Settings | Effort `high`, 32,000 output tokens per reply, adaptive thinking with summaries. No temperature or seed: the API accepts neither |
| Prompts | [investigator.md](../src/incident_agent/prompts/investigator.md), [reviewer.md](../src/incident_agent/prompts/reviewer.md). Each report records their hashes |
| Simulator seed | `20261216` in [build.py](../simulator/build.py) |
| External services | The Claude API only. It receives masked text |
| Limits per incident | 40 turns, 90 look-ups before the agent is told to conclude, 4 rejected submissions |

## Totals

Each `report.json` records tokens, model calls and look-ups under `run`. No live run has been made yet, so there are no totals to declare. Add them here from the final evaluation's `summary.json`.

## Libraries

| Library | Licence | Use |
|---|---|---|
| anthropic | MIT | Model API client |
| pydantic | MIT | Checks tool inputs and submissions |
| rich | MIT | Terminal output |
| pytest, pytest-xdist | MIT | Tests |

Claude Code was used to write this project.
