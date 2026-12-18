# Analysis plan: 2024 Greater Accra forecast-fusion replay

Frozen before any forecast error, fusion output or score was computed on
any block. Settings are in `config.py`. A change after this commit must be
listed under "Deviations" at the end, with its reason.

**What had been seen before freezing:**
- the annual rainfall totals of each input over the whole year, test block included;
- missing-value counts per block.

No error, skill or fusion result had been computed.

## 1. Data

`data/cases_2024.csv` (manifest with SHA-256 and the repository commit),
built by `build_archive.py`. There is one case per valid date v,
2 January to 31 December 2024 (365 cases). The issue date is t = v − 1
and the decision time is 00:00 UTC on v.

- **Region.** The Greater Accra box (−0.7, 5.3, 0.3, 6.0). This is the
  platform's original CHIRPS box; the rebuilt series matches
  `data/processed/chirps_accra_2024.csv` on all 365 shared days.
- **Target (primary).** The 0–100 risk index of the valid day's CHIRPS
  box-mean rainfall (`risk.py`).
- **Target (secondary, independent).** Daily rainfall at the GMet
  synoptic gauges at Kotoka International and Tema, from NOAA GSOD.
  - Only complete 24-hour reports count (flags D, F and G).
  - A report dated D measures the satellite day D − 1.
  - CHIRPS blends GTS reports from these stations, so the gauges are not
    fully independent of CHIRPS. They are independent of every weather
    model.

## 2. Sources

All sources are mapped to the risk scale before fusion.

| Id | Source | Value for valid day v |
|---|---|---|
| P | Persistence | Risk of CHIRPS rainfall on the issue day t. This is the only CHIRPS-based channel. The earlier draft's separate "CHIRPS" and "persistence" channels are the same value under current CHIRPS, so they are counted once. |
| N1–N8 | Eight global NWP models via the Open-Meteo Previous Model Runs API: ECMWF IFS, GFS, ICON, JMA GSM, ARPEGE, GEM, CMA GRAPES, BOM ACCESS | Daily total of `precipitation_previous_day1` (each hour taken from a run started about 24 h earlier), as a mean over the 8 land points of a 0.25° grid. Converted to risk with R3 = observed CHIRPS for t − 1 and t plus the forecast. The z window is the 29 observed days ending on t plus the forecast. |

**Availability assumption.** CHIRPS for day t is available at 00:00 UTC
on v. This is optimistic: CHIRPS final is published weeks later. The
failure scenarios test the effect, and the paper states the assumption.

**Strict sensitivity.** `previous_day2` replaces `previous_day1`. Every
run behind it is certainly published by the decision time.

## 3. Blocks

| Block | Valid dates | Cases | Used for |
|---|---|---|---|
| Weight | 2 Jan – 30 Jun | 181 | Weights, stacking coefficients, choosing which sources to remove in M2 |
| Calibration | 1 Jul – 31 Aug | 62 | Choosing the best single source and the best fusion arm; conformal residuals; Platt map |
| Test | 1 Sep – 31 Dec | 122 | Scored once, after everything above is fixed |

The blocks span different seasons, so they are not exchangeable. This is
reported, not corrected.

## 4. Fusion arms (risk scale, present sources only, output clipped to 0–100)

- **F0 Static.** Equal weights.
- **F1 Performance.** Weight ∝ 1 / (MAE + ε), where MAE is each source's
  error on the weight block over the days it was present.
- **F2 Median.** Median of the present sources (robust to one outlying
  source).
- **F3 Quality-aware.**
  - Weight = F1 weight × freshness, where freshness = max(0, 1 − extra age / τ).
  - Extra age is the delay beyond the nominal one (0 in the clean replay).
  - τ = 7 days for P and 3 days for each NWP model.
  - In the clean replay F3 equals F1; it differs only under failures.
- **F4 Stacked.**
  - Non-negative least squares of the target on the present source risks,
    with an intercept, fitted on the weight block over the days when all
    sources are present.
  - When a source is missing, its coefficient is dropped and the others
    are rescaled to keep their sum.
- **F5 NWP multi-model mean.** Equal mean of the present NWP models only,
  without persistence.

## 5. Hypotheses and decision rules

- **H1: fusion beats the best single source.**
  - The best single source (of P, N1–N8) and the best fusion arm (of
    F0–F5) are each chosen by **calibration-block** MAE. The test block
    then compares the two.
  - *Supported:* test MAE of the fusion arm is lower **and** the 95%
    moving-block bootstrap interval of the paired MAE difference excludes 0.
  - *Directional:* lower MAE, but the interval includes 0.
  - *Not supported:* otherwise.
  - A Diebold–Mariano test (Newey–West, lag 7) is also reported.
- **H2: quality-aware fusion (F3) degrades less than static fusion (F0)
  when sources fail.**
  - Four primary scenarios, on the test block only, with no refitting:
    - **M1, CHIRPS stops updating:** P holds its 31 August value, and its
      age grows by one day per test day.
    - **M2, the four best NWP models are missing:** "best" is decided by
      weight-block MAE.
    - **SC14, CHIRPS 14 days stale:** P uses the risk from 14 days before
      t, with age 14 days.
    - **CB30:** +30 risk points added to the best NWP model (by
      weight-block MAE), clipped.
  - *Supported in a scenario:* F3 has lower MAE than F0 and the one-sided
    DM p-value, Holm-adjusted over the four scenarios, is below 0.05.
- **H3: 90% split-conformal intervals cover 85–95% of test cases.**
  - The interval is built around the H1 fusion arm, with absolute
    residuals from the calibration block. With n = 62, q̂ is the 57th
    smallest residual.
  - Coverage is reported with a Clopper–Pearson interval and a block
    bootstrap interval, together with width and interval score.
  - Coverage is also reported on event days (target risk ≥ 25) and on
    other days.
  - The same interval around F0 is reported for comparison.
- **H4 (uncertainty communication improves decisions)** is not tested in
  this study.

## 6. Probability of a flood-relevant day

The event is a target risk of 25 or more; sensitivity cuts are 15 and 40.

- Platt scaling on the H1 fusion arm is fitted on the calibration block.
  If that block has fewer than 5 events, the fit uses the weight and
  calibration blocks together, and this is reported.
- Test-block scores: Brier score, and Brier skill score against the event
  rate of the weight and calibration blocks.
- Reliability is shown with 5 equal-count bins and Bröcker–Smith
  consistency bars, plus calibration intercept and slope.
- These results are descriptive. The test block has few events, so no
  hypothesis rests on them.

## 7. Independent check against gauges (secondary)

On test days with a complete report at either station:
- Spearman correlation between each arm's risk and the gauge rainfall
  (station mean).
- Heavy-rain detection: a warning is risk ≥ 25, and an event is ≥ 20 mm
  at either station. POD and FAR are reported.

The same check is run over all blocks as a description.

## 8. Exploratory (no formal test)

- Intermittent missing sources I(p), p ∈ {0.1, 0.3, 0.5}: 200 seeded
  replicates, reported as the median and 2.5–97.5 percentiles, with the
  share of replicates where F3 beats F0.
- SO1: every NWP model one day older (`previous_day2`).
- CB with δ ∈ {−30, −15, +15}.
- All sources missing: scored as insufficient data and reported as an
  abstention rate, never as risk 0.
- The full analysis repeated with `previous_day2` throughout (strict
  availability).
- Single-source and arm results by month of the test block.

## 9. Not applicable

The platform confidence score (`src/models/confidence_scoring.py`) maps
1–3 sources to coverage 40/72/100 and has no value for 9 sources. It is
not analysed here.

## Deviations

Two clarifications, written with the analysis code and before any score
was computed:

1. **CHIRPS-failure scenarios (M1, SC14).** Only the persistence channel
   is degraded. The NWP channels keep the observed CHIRPS terms (R3 and z)
   in their risk conversion, so these scenarios understate the damage of a
   real CHIRPS outage. The direction of the bias is optimistic for every
   arm alike.
2. **M1 start.** The outage starts at the first test decision, so the last
   value P holds is the one issued for valid date 31 August, and its extra
   age on the k-th test day is k days.
