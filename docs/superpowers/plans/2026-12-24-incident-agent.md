# Incident Agent Level 01 Implementation Plan

**Goal:** a read-only agent that diagnoses one abnormal signal with cited evidence, plus a simulated platform to test it on.

**Architecture:** connectors expose read tools; an evidence store masks and numbers everything retrieved; an append-only model loop triages, tracks hypotheses and submits a diagnosis; code validates citations, a fresh reviewer call challenges claims, and code caps confidence.

**Tech stack:** Python 3.12+, anthropic 1.x, pydantic 2, rich, SQLite, git, pytest.

**Spec:** `docs/superpowers/specs/2026-12-24-incident-agent-design.md`. Execution: native, in one session.

## Global constraints
- `incident_agent` never imports `simulator` or `evals`, and never names a simulated incident.
- No write path to any investigated system. No secrets in traces or reports.

## Review focus
1. A judge's folder with only loose logs, CSV and JSON: file tools must still work.
2. A model quote that differs only in whitespace: accept. Differs in content: reject.
3. The model stops, stalls or is refused: still produce an honest inconclusive report.
4. SQL aliasing used to read a personal-data column: refuse.
5. Evidence containing the closing delimiter: must not break out.

## Tasks
- [ ] 1. `masking.py`, `evidence.py`: `Masker.mask(text) -> str`, `EvidenceStore.add(source, tool, args, text) -> Evidence`, `EvidenceStore.has_quote(id, quote) -> bool`. Tests: secrets, stable placeholders, delimiter, quotes.
- [ ] 2. `connectors/`: `files`, `git`, `telemetry`, `warehouse`, `discover(root) -> list[Tool]`. Tests: writes refused, traversal refused, PII columns refused, unchanged fingerprint.
- [ ] 3. `models.py`, `checks.py`: `citation_errors(diagnosis, store, hypotheses)`, `confidence_ceiling(...)`. Tests: each rule.
- [ ] 4. `llm.py`, `agent.py`, `prompts/`: `Investigator.run(signal) -> Report`. Tests with a scripted model: happy path, fabricated citation, stall, refusal, budget.
- [ ] 5. `report.py`, `trace.py`, `cli.py`.
- [ ] 6. `simulator/`: seeded world and incidents. Tests: deterministic, key evidence reachable through the agent's tools, no answers in the platform folder.
- [ ] 7. `evals/`: scoring against answer keys. Tests: scorer.
- [ ] 8. README, design document, usage declaration, slides.
