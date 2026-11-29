# Offline Sniper Research Statistical Validation Framework

This checklist governs how historical strategy claims should be evaluated. It is a research protocol, not an execution/deployment guide.

## Before a test
- Write a falsifiable hypothesis and primary metric before inspecting the test result.
- Specify the dataset, date/time boundaries, exclusions, cohort definition and unit of analysis.
- Record whether filters were proposed before or after seeing the data.
- Establish a baseline and the intended comparison; avoid changing multiple factors at once.
- Preserve a record of every run, including failed or inconclusive runs.

## Dataset and selection controls
- Distinguish complete datasets, partial captures, reconstructed data, and synthetic fixtures.
- Keep candidate selection and outcome evaluation separated where possible.
- Do not treat recovered or retrospectively observed events as if they were available at decision time.
- Document missingness, event ambiguity, duplicate identities, and capture window boundaries.
- Avoid survivorship and winner-selection bias; retain excluded candidates and explain exclusions.

## Statistical reporting
- Report sample size, number of independent observations where estimable, win/loss proportions, net outcome, gross outcome, fees/assumptions, dispersion, and uncertainty.
- Avoid presenting a win rate alone as evidence of an edge.
- Provide confidence intervals or uncertainty estimates and caution that dependence between observations may invalidate naive estimates.
- Show distribution and tail outcomes, not just averages; include drawdown and streaks where the dataset supports them.
- Use time-separated validation rather than repeatedly tuning and reporting on the same sample.
- Label small samples and incomplete windows prominently.

## Comparability and aggregation
- Compare methods only on matched periods and consistent definitions when possible.
- Do not pool distinct captures into a continuous portfolio without documented chronology, capital allocation, overlap handling, and complete accounting.
- Report run-level outcomes alongside aggregate results.
- Reconcile the trade/event ledger against summary metrics before drawing conclusions.

## Decision language
- Use 'observed in this sample' rather than 'profitable' or 'works'.
- Do not infer future performance from retrospective metrics.
- A promising result remains a hypothesis until independent data and robust uncertainty analysis support it.
- No report from this protocol grants approval for real-world trading.

## Research stop criteria
Stop or mark inconclusive when source data is insufficient, definitions change mid-test, evidence is contaminated by retrospective selection, or a result cannot be independently reproduced. Do not endlessly search parameter combinations for a positive result.
