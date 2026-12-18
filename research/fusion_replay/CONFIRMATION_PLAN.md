# Confirmation plan: 2025–2026, Accra, Kumasi and Tamale

Frozen before any error, fusion output or score was computed on these
data. It tests the findings of the 2024 study (`ANALYSIS_PLAN.md`,
`results/primary/`) on data that study never used. Every setting below
was fixed from 2024 data only. Nothing is fitted or selected on
2025–2026 outcomes.

**What had been seen before freezing:**
- missing-value counts per column;
- the dates each model's archive covers.

## Data

`data/confirm/cases_{accra,kumasi,tamale}.csv`, with SHA-256 values in
`data/confirm/manifest.json`, built by `confirm_archive.py`.

- **Period.** Valid dates 1 January 2025 to 30 November 2026: 699 days
  per region. 30 November 2026 is the last CHIRPS day in Earth Engine.
- **Regions.**
  - **Accra:** the 2024 box (−0.7, 5.3, 0.3, 6.0), 8 land points. This
    is the primary region.
  - **Kumasi:** the 0.5° box (−1.87, 6.42, −1.37, 6.92), 4 points.
  - **Tamale:** the 0.5° box (−1.09, 9.15, −0.59, 9.65), 4 points.
- **Target.** The CHIRPS risk index of the valid day, as in 2024.
- **Gauges.** Kotoka and Tema (Accra), Kumasi, and Tamale. Complete
  reports only, lag 1. Only 2025 is published so far.
- **Real source failures in the data.** BOM's archive ends on 5 July 2025
  (513 days missing). CMA is missing on 74 days, and ICON and ARPEGE on
  4. These are kept and handled as missing sources.

## Forecasts compared (no fitting)

- **F2 Median fusion:** median of the present sources (P and N1–N8). This
  is the arm chosen by the 2024 study, and it is fixed here.
- **F0 Static fusion:** the mean of the same sources (reference).
- **F5 NWP multi-model mean:** the eight weather models only.
- **P:** CHIRPS persistence as in 2024. Issue-day CHIRPS is assumed
  available at the decision, which is optimistic.
- **P2 Realistic persistence:** the CHIRPS risk from two days before the
  issue day. It is reported only, and is not in any fusion arm.
- **Single models:** ICON (the 2024 calibration-selected best source) and
  each of the other seven.

## Confirmatory hypotheses

All use the full 699-day period per region, a moving-block bootstrap
(7-day blocks, 2,000 resamples, seed 20241218) for the 95% interval of
the paired MAE difference, and a Diebold–Mariano test (Newey–West,
lag 7). Holm correction is applied over the three regions within each
hypothesis.

- **C1: fusion beats CHIRPS persistence.** F2 has a lower MAE than P.
  - *Confirmed in a region* if the 95% interval of MAE(F2) − MAE(P) lies
    below 0 **and** the Holm-adjusted one-sided p < 0.05.
  - Accra is the primary test; Kumasi and Tamale test generalisation.
- **C2: fusion beats the pre-chosen best single model.** F2 has a lower
  MAE than ICON. Same rule as C1.
- **C3: the 2024 interval transfers (Accra only).**
  - The interval is F2 ± 16.1524, the 2024 calibration-block q̂, clipped
    to 0–100.
  - *Confirmed* if coverage is within 85–95%.
  - Coverage on flood-relevant days (target ≥ 25) is reported as a main
    outcome, not a footnote.

## Pre-specified secondary analyses

1. **Disagreement-scaled interval (Accra).**
   - The interval is F2 ± q̂σ·(σ + γ), where σ is the population standard
     deviation of the present sources.
   - Fixed from the 2024 calibration block: γ = 6.0341 (the median
     non-zero σ) and q̂σ = 1.0009 (the 57th of 62 scaled residuals).
   - Coverage, event-day coverage, width and interval score are compared
     with C3's interval.
2. **Warning decisions (all regions).**
   - A warning is a forecast risk ≥ 25 and an event is a target ≥ 25. The
     same is repeated at 50.
   - For F2, F0, P, P2 and ICON: hits, misses, false alarms, POD, FAR and
     CSI, with a block-bootstrap interval for the CSI difference
     F2 − P and F2 − ICON.
   - MAE on event days only.
3. **Rainfall against gauges, in mm (all regions, 2025 complete-report
   days).**
   - Fused rainfall is the median of the present NWP models' mm. P
     rainfall is the CHIRPS issue-day mm.
   - For each forecast and each single model: Spearman correlation,
     wet-day (≥ 1 mm) CSI, and heavy-day (≥ 20 mm) POD and FAR.
4. **Season breakdown.** MAE of every forecast for the major season
   (Apr–Jul), the minor season (Sep–Nov) and the dry months (Dec–Mar and
   Aug) per region. For Tamale, which has one rainy season, the same
   month groups are used for comparability, with May–Oct also shown.
5. **Robustness to real dropout.** F2 and F0 MAE before and after BOM's
   archive ends (5 July 2025), against the same sources minus BOM over
   the whole period.

## What follows from the result

If C1 is confirmed in Accra, the live platform's rain forecast becomes
the median of the same multi-model next-day forecasts, in place of
Open-Meteo's single best_match model. This change is decided now, before
the result is known, and is made only if C1 is confirmed.

## Deviations

(none yet)
