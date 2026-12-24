# Incident agent, Level 01: design

**Why:** clear Level 01 of the IITM FedEx SMART Center hackathon, where judges review the code and run hidden incidents. Handling unfamiliar failures matters more than polished demo cases.

**Goal:** one command takes one abnormal signal and returns a verdict (incident, false alarm, unclear), failure domain, severity, root cause, causal chain, timeline, confidence, cited evidence and missing evidence, as JSON, a readable report and a full trace.

**Non-goals (now):** remediation and the approval gate (Level 02), a web interface, live GCP access. The report format leaves room for Level 02.

**Failure even if it works:** rules keyed to known incidents, claims without retrieved evidence, false certainty.

## Rules enforced in code
- Only read tools exist. SQLite opens read-only behind an authorizer; git runs a fixed set of read commands; file reads cannot leave the given folder.
- Secrets and personal data are masked before the model, the trace or the report sees them.
- Retrieved text is delimited as untrusted data and scanned for instruction-like text.
- Every claim carries an evidence id and an exact quote. Unknown ids or quotes that are not in that evidence are rejected.
- Code sets a ceiling on confidence. "Inconclusive" is valid and must list what is missing.

## Approaches
| Approach | Trade-off | Decision |
|---|---|---|
| Own investigation loop on the Messages API | More code; every step inspectable; masking stays local | **Picked** |
| Hosted agent service | Less code; hides the loop; stores session history remotely | Rejected |
| Fixed rules engine | Cheap and repeatable; weak on unseen incidents | Rejected |

Python. Claude Opus 5.6 by default (needs 30-day data retention), configurable.

## Test bed
A seeded simulated logistics data platform: telemetry and warehouse databases, a real git repository, and documents. Development and held-out incidents cover all nine failure classes, false alarms, misleading clues, planted instructions and missing evidence. Answer keys live outside the folder the agent can read.

## Left to the builder
Module layout, tool set, report wording, scoring details.
