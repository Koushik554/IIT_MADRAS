# Usage declaration

| Item | Value |
|---|---|
| Default model | Claude Opus 5.6 (`claude-opus-5-6`). The API requires 30-day data retention for it |
| Alternative model | Gemini Helium (`gemini-helium`), or another Gemini model, with `--model`. Requests ask Google not to store the interaction. On the free tier, Google may still use content to improve its products |
| Fallback | Claude only: if a safety classifier declines a request, the API may answer with another Claude model. Each report lists the models that actually served it |
| Settings | Effort `high`, 32,000 output tokens per reply, thinking with summaries. Claude accepts no temperature or seed. Gemini gets the seed `20261216` and its default temperature |
| Prompts | [investigator.md](../src/incident_agent/prompts/investigator.md), [reviewer.md](../src/incident_agent/prompts/reviewer.md). Each report records their hashes |
| Simulator seed | `20261216` in [build.py](../simulator/build.py) |
| External services | The API of the chosen model only: Claude or Gemini. It receives masked text |
| Limits per incident | 40 turns, 90 look-ups before the agent is told to conclude, 4 rejected submissions |

## Totals

Each `report.json` records tokens, model calls and look-ups under `run`. Live runs so far:

| Date | Model | Incidents | Passed | Model calls | Look-ups | Input tokens | Cached input | Output tokens |
|---|---|---|---|---|---|---|---|---|
| 2026-12-24 | `gemini-helium`, effort high | 1 (`rate_limited`, development) | 1 | 8 | 47 | 102,307 | 49,991 | 21,787 |
| 2026-12-24 | `gemini-helium`, effort high | 1 (`renamed_field`, development) | 1 | 8 | 43 | 70,660 | 59,441 | 16,961 |

Ten more development incidents could not start: the free tier allows this model 20 requests a day. Two runs do not measure accuracy. The evaluation is still in progress, so these totals will grow.

## Libraries

| Library | Licence | Use |
|---|---|---|
| anthropic | MIT | Claude API client |
| google-genai | Apache-2.0 | Gemini API client |
| pydantic | MIT | Checks tool inputs and submissions |
| rich | MIT | Terminal output |
| pytest, pytest-xdist | MIT | Tests |

Claude Code was used to write this project.
