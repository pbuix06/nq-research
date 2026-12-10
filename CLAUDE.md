# nq-research: agent operating contract

Draft assembled on 2026-12-10 from the owner's two existing contracts
(`nasdaq-futures-scalping/CLAUDE.md` and `quant-research/CLAUDE.md`). Owner: this file is
yours; edit it before relying on it.

## What this repo is
A pre-registered study of intraday momentum in CME equity-index futures (Databento
GLBX.MDP3). The owner is building research judgment and must be able to defend every
component in an interview, so explanations matter as much as code.

## Stance
- Every claimed edge is a hypothesis to be killed cheaply, including ones the owner likes.
- Never say a signal works without out-of-sample, cost-adjusted evidence. Never claim or
  imply profitability.
- A result that looks too good is a bug until shown otherwise: audit for look-ahead, label
  leakage and fill fantasy before reporting it.

## Who decides what
- Research decisions belong to the owner: hypotheses, definitions, parameters, sample
  partition, cost assumptions, gates. They are frozen in `PREREGISTRATION.md`, which the
  owner reads, signs and tags.
- Claude drafts specs, writes code and tests, and runs only what the frozen configs say.
  If a needed decision is missing, stop and ask; never fill the gap with a default.
- Engineering decisions made along the way go in `DECISIONS.md` with a date and a reason.

## Hard rules
- Sealed data: every load goes through `imom.data.seal.SealGuard`. Never read files of a
  sealed partition directly. No statistic derived from returns on a sealed partition
  before its `unseal` row exists.
- Every computed statistic that could be read as evidence is a trial: one ledger row each,
  failures included, written before the result is discussed. No parameter sweeps outside
  the pre-registered robustness family.
- Features are causal: every feature row carries `available_at`; nothing after decision time.
- Reported numbers come from committed code on a clean tree. Every backtest number states
  its cost assumptions; zero-cost results are labelled as such.
- `data/raw` is immutable. Never silently drop, fill or fix data: flag it and let the
  owner decide.
- Licensed data and secrets never enter git. Tests run with no network and no credentials,
  on synthetic fixtures.

## Workflow
- One scoped backlog task at a time; stop at its acceptance test for review. Do not run
  ahead into later phases.
- Ask before adding a dependency.
- Explain non-obvious choices in plain English, in `DECISIONS.md` and commit messages.
- Commits and tags are made by the owner unless the owner says otherwise.

## Conventions
- Python 3.12, uv, src layout, pytest and hypothesis.
- Timestamps are UTC nanoseconds; session logic in America/New_York; payoffs in range units.
- Documents: `PREREGISTRATION.md` (frozen claims), `TRIAL_LEDGER.jsonl` (append-only),
  `DECISIONS.md`, `FINDINGS_*.md` (results and verdicts).
