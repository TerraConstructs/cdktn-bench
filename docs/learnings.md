# Learnings

What building and running the bench has taught, one entry per finding. An entry
states the finding, its evidence, how strong the evidence is, and what it led
to. Registered decisions live in `DECISIONS.md`; open harness couplings live in
`docs/tech-debt.md`. Entries are appended, and an entry that later evidence
overturns is marked superseded, not removed.

Evidence strength: **result** (enough valid trials per cell to stand on its
own), **hint** (direction only; too few scenarios or trials), **observation**
(seen in transcripts or setup, not a measured effect).

## Battery 1 (2026-12-17/18, claude-sonnet-5, effort medium, equipping empty, 258 valid trials)

### Cost by arm

| # | Finding | Evidence | Strength | Led to |
|---|---|---|---|---|
| 1 | Raw HCL is the cheapest way to pass most greenfield scenarios; registry modules cost about 2× and terraconstructs about 3.9× on the same scenarios. | Median per-scenario cost ratio against hcl-raw, greenfield: awscdk 1.08 (cheaper on 7 of 15), hcl-modules 2.01 (0 of 15), terraconstructs 3.86 (0 of 13). | result for greenfield | hcl-raw is the cost baseline (Amendment 65). |
| 2 | The terraconstructs ratio is highest on greenfield and lower on every form that deploys, and awscdk is cheaper than hcl-raw only on the deploying forms. This is the direction "abstractions pay off when the work is harder" predicts. | Ratios per form: brownfield awscdk 0.92 / terraconstructs 2.39 (4 scenarios); multi-step 0.81 / 1.98; multi-step-brownfield 0.78 / 1.17; pre-configured-account 0.90 / 2.21 (one scenario each). | hint (7 deploying scenarios) | More deploying and multi-step scenarios before any claim. |
| 3 | A library the model does not know from training is paid for in reading, not in mistakes. | Greenfield, per trial: terraconstructs reads 66.5k characters of library text in 13 calls over 23 turns; awscdk 4.8k in 1.2 calls over 9.7 turns; hcl-raw none over 9.2 turns. | result | Library-side tuning (below). |
| 4 | Built-in knowledge in a library or module did not buy a higher pass rate at this difficulty. | Greenfield passes: awscdk 38/45, hcl-raw 38/45, hcl-modules 37/45, terraconstructs 32/39. | result for this scenario set | Scenario difficulty review. |
| 5 | Well-known community modules are still looked up: the agent checks which versions the environment serves and reads the module's variables. | hcl-modules greenfield: 8.8 library-read calls and 15.6k characters per trial; about 5 registry requests per trial, some to the public registry first. | observation | Setup review: name the registry endpoint in the instruction. |

### What terraconstructs agents look up (61 valid trials)

| # | Finding | Evidence | Strength | Led to |
|---|---|---|---|---|
| 6 | Finding prop names dominates: whole `.d.ts` files are read to find one prop. | 57% of characters read, 25% of calls. | result | A one-type API lookup from the `.jsii` manifest. |
| 7 | Agents guess aws-cdk-lib module names, miss, and search again; the same namespaces are rediscovered every trial. | Module discovery is 15% of calls, 7% of characters. | result | A generated construct index with import paths; namespace aliases. |
| 8 | Agents read `.js` implementation to learn what a prop does at synth time. | 10% of characters (13% in failing trials). | result | Behaviour notes in the library's doc comments. |
| 9 | Failing trials read more, they do not fail on lookup. | 36.5 calls and 98k characters against 19.8 and 64k for passing trials; escape hatches about 2% of calls. | observation (no failing transcript read in full) | Open: cause of the failures. |
| 10 | Users, human or agent, miss L2 constructs that exist and write L1 resources instead. | Seen outside the bench in code review; matches finding 7. | observation | The construct index is useful beyond the bench. |

### Scenario set

| # | Finding | Evidence | Strength | Led to |
|---|---|---|---|---|
| 11 | The scenarios are easy: most pass on every arm. | 13 of 22 scenarios pass on all arms; hcl-raw needs about 9 turns. | result | Larger and longer scenarios. |
| 12 | The built set leans toward scenarios expected to favour typed libraries, and none comes from the sweep that mined raw-HCL strengths. | Built by expected winner: typed library 18 of 22, raw HCL 0 of about 10 candidates; the HCL-strength sweep (43 candidates) was never graded. | result (audit of the sourcing funnel) | Rule-based selection for the next set; journals kept in `docs/scenario-grades/mining-journals/`. |
| 13 | Greenfield never prices deploy-time knowledge, because nobody deploys. | Static-tier verifier; 0.1–0.2 deploy calls per greenfield trial. | by design | Prefer forms that deploy. |

### Running a battery

| # | Finding | Evidence | Strength | Led to |
|---|---|---|---|---|
| 14 | An infrastructure fault can void trials for hours unseen. | 29 of 261 trials void; the first reset failure came 20 minutes in and was found after the run. | result | Scenario image pre-flight; `scripts/cloud/battery_status.py`; a watcher is still open. |
| 15 | A setup image pinned to one CPU architecture fails on a host of the other without emulation, and only at the first reset. | 20 voids: `exec format error` in the reset's image build. | result | Pre-flight builds every scenario image on the run host. |
| 16 | A fixed resource name carries state between trials when the service remembers the name. | 9 voids: Lambda continued the version counter of a deleted function of the same name. | result | `{{trial_suffix}}` in seeded names. |
| 17 | Harbor's harness-neutral trajectory carries tool calls, arguments and per-call usage, but its result text is inflated; the result as the model received it sits in a Claude-specific extra field. | Library-read text counted from the neutral field was about twice the transcript's. | result | `metrics/activity_breakdown.py`; ledger row in `docs/tech-debt.md`. |
