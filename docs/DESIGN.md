# Design: a read-only incident investigator

## Problem

When a data platform breaks, the first visible error is often far from the cause. An on-call engineer searches logs, configuration, code history and past incidents by hand. This agent does that search and hands over a diagnosis the engineer can check line by line.

The brief sets the hard part: judges run incidents we have not seen. So nothing in the agent refers to a known failure. A test enforces this by searching the agent's source and prompts for names from our own simulator.

## Shape

```
signal ─► mask ─► investigator loop ─► submit ─► citation check ─► fresh reviewer ─► confidence cap ─► report
                    ▲        │                        │                   │
                    │        ▼                        └── rejected ───────┤
              numbered    read-only tools                                 │
              evidence    logs · metrics · runs · events ·                │
                          lineage · schemas · SQL · git · files ◄─ challenged once
```

| Part | Job |
|---|---|
| Connectors | Turn a folder into read tools. They detect databases, repositories and loose files by content, not by name |
| Evidence store | Masks, numbers and keeps every result exactly as the model saw it |
| Investigator | One model conversation that picks look-ups, updates hypotheses and submits a diagnosis |
| Checks | Plain code that accepts, rejects or limits what the model submits |
| Reviewer | A second model call that sees the diagnosis and cited evidence, but not the investigator's reasoning |

## Decisions

**A model picks the look-ups; code decides what counts.** A fixed rules engine is cheaper and repeatable but only knows the failures its author imagined. A model alone can sound certain without proof. We let the model explore and keep the standard of proof in code.

**Quotes, not references.** A citation needs an evidence id and an exact quote. Code looks the quote up in the stored result and rejects the diagnosis if it is absent. This stops invented evidence. It does not prove that the quote supports the claim; that is the reviewer's job.

**Rivals are required.** A diagnosis is refused until at least two hypotheses are on record, and one cannot be marked refuted without evidence against it. The agent must also check that its explanation fits the scope: which partitions or carriers are affected and which are not.

**Confidence is capped by rule.** The model proposes a level and code can only lower it.

| Condition | Highest level |
|---|---|
| Inconclusive, or the reviewer finds an unsupported claim | low |
| Cause is only probable; evidence from one kind of source; no rival ruled out; no review; partial support; open rival or material gap | medium |
| None of these | high |

**Inconclusive is a real answer.** If the evidence cannot settle the cause, the agent must list what is missing. If the model stalls, is refused or runs out of budget, the report says so and lists the open leads.

**Our own loop instead of a hosted agent service.** Judges can read every step, masking happens before anything leaves the machine, and the acceptance rules sit inside the loop. The cost is that we maintain the loop.

**The model is replaceable.** The loop, the checks and the report use one small interface. Claude and Gemini each have an adapter behind it. Both get the same prompts, tools and acceptance rules, so their scores can be compared. They must be reported separately.

## Safety

| Rule | How it is enforced |
|---|---|
| Read-only | No write tool exists. SQLite opens read-only and immutable, with an authorizer that allows only SELECT. Git runs from a list of five read commands with hooks and external helpers off. File reads cannot leave the folder. A hash before and after each run shows whether files changed |
| Data is never instructions | Results sit inside a delimiter that cannot be forged from within. Instruction-like text is flagged to the model and in the report. Even if the model were fooled, it has no tool that acts |
| Secrets and personal data | Masked before storage, with stable placeholders so that actors can still be matched. SQL that touches a personal column is refused, even through an alias; a profile tool gives null counts and formats instead |
| Bounded cost | Limits on turns, look-ups and rejected submissions |

## Testing

A seeded simulator renders ten days of a logistics platform. A fault is applied to the source data, code or configuration first, and then the logs, metrics, tables and alert are produced from the result, so they agree with each other. Eighteen incidents cover the nine failure classes, two false alarms, one case whose logs were never collected and one with planted instructions. Most also contain an unrelated recent change as a false lead.

Twelve incidents are for development and six are held out. Without a model, tests confirm that each incident's key evidence is reachable with the agent's own tools and that nothing in the readable folder names the answer. With a model, `evals` scores the verdict, domain, cause, cited evidence and confidence against an answer key by plain rules.

## Results

Live accuracy has not been measured yet. The first two live runs, on `gemini-helium` on 24 December 2026, both found the right cause and reported medium confidence. Two runs are too few to measure accuracy, and one of them (`rate_limited`) used an earlier version of the simulated data and will be repeated. The full evaluation is in progress; `python -m evals.run` writes its results to `runs/`.

## Limits

- We wrote both the agent and the simulator, so good scores there would not guarantee good scores on the judges' incidents.
- The connectors read exported or mounted data. Live cloud APIs would need new connectors with read-only credentials.
- Masking works by pattern and can miss unusual formats.
- Claude has no seed and Gemini does not promise identical output with one, so two runs can differ in wording and in the path taken. The trace records what happened in each.
- The keyword scorer can mark a correct but unusually worded cause as wrong. Read the failures before trusting the total.

## Next: Level 02

The report already reserves a `remediation` field. Level 02 adds a proposed fix with risks, validation and rollback, and a package that a person approves, rejects or sends back. The agent stays an advisor.
