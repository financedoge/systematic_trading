# Phase 3 Round 3: 58-ETF Core-Satellite + Unlevered Managed Futures Tournament

- **Audited Batch**: `945d3fab0c1d6576be52912e97e894c95dd4f328209aa5c63b097cc8ba4e4255` (`var\governance\research-2026-12-11-24c90deb68e0`)
- **Universe**: Full supported **58-ETF** audited pool (`SUPPORTED_52_ETF_POOL` + `CTA`, `DBMF`, `KMLM`, `QUAL`, `SGOV`, `USMV`; 100% long-only unlevered USD ETFs, `$150,000` tiered-ADV friction, integer shares)
- **Expanding Walk-Forward OOS Window**: `2013-02-14` to `2025-05-30` (3092 sessions, 21-session purge gap)
- **Later Evaluation Context (Reused 2025-2026 Window)**: `2025-06-02` to `2026-12-07` — explicitly disclosed as reused development history (already inspected in Phase 3 Rounds 1-2), not a fresh holdout

## 1. Stitched Expanding OOS Leaderboard (2013-02-14 to 2025-05-30) vs Controls

| Sleeve / Benchmark | Gate (<=25% DD) | OOS Excess Sharpe | OOS Raw Sharpe | OOS CAGR | RF CAGR | Excess CAGR | Max DD | Turnover/yr | Avg BIL Sweep | Dynamic vs Fixed ΔSh | BIL Pickup |
| --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `phase3_r3_core_satellite_mf_v1` | PASS | 0.667 | 0.816 | 7.66% | 1.44% | 6.22% | 20.93% | 2.36x | 9.76% | -0.053 | 0.06% |
| `phase3_r3_core_mf_ensemble_v1` | PASS | 0.597 | 0.738 | 7.24% | 1.44% | 5.80% | 20.48% | 3.46x | 10.05% | 0.000 | 0.11% |
| `phase3_r3_all_weather_mf_v1` | PASS | 0.502 | 0.645 | 6.12% | 1.44% | 4.68% | 18.51% | 4.71x | 15.77% | -0.069 | 0.09% |
| `phase3_r3_canary_mf_v1` | PASS | 0.455 | 0.579 | 6.19% | 1.44% | 4.75% | 21.11% | 6.43x | 11.94% | 0.000 | 0.17% |
| Control: `bil_cash` | ref | -0.933 | 5.306 | 1.42% | 1.44% | -0.02% | 0.39% | 0.04x | 98.94% | — | — |
| Control: `spy_buy_hold` | ref | 0.744 | 0.829 | 13.50% | 1.44% | 12.06% | 33.41% | 0.04x | 0.00% | — | — |
| Control: `sixty_forty_spy_ief` | ref | 0.746 | 0.889 | 8.73% | 1.44% | 7.29% | 20.98% | 0.14x | 0.00% | — | — |
| Control: `equal_weight_pool` | ref | 0.454 | 0.574 | 6.34% | 1.44% | 4.90% | 28.00% | 0.31x | 0.00% | — | — |

> **Empirical Baselines for Context**: Phase 3 Round 2 best `phase3_canary_dual_momentum_v1` achieved `0.508` OOS Excess Sharpe / `6.93%` CAGR / `26.51%` Max DD (FAIL on DD gate); legacy `FR25` 2023-Nov 2026 baseline earned `6.12%` CAGR (`1.162` zero-RF Sharpe, ~`1.1%` over ~5% `BIL` RF).

## 2. Managed-Futures-Active Era (2020-06-01 to 2025-05-30) — Direct DBMF/KMLM/CTA/SGOV Impact

| Sleeve / Control | Excess Sharpe | Raw Sharpe | Net CAGR | Excess CAGR | Max DD | Corr vs DBMF Excess |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `phase3_r3_core_satellite_mf_v1` | 0.629 | 0.881 | 8.89% | 6.27% | 11.44% | 0.321 |
| `phase3_r3_core_mf_ensemble_v1` | 0.670 | 0.902 | 9.90% | 7.28% | 12.54% | 0.389 |
| `phase3_r3_all_weather_mf_v1` | 0.631 | 0.861 | 9.46% | 6.85% | 11.22% | 0.396 |
| `phase3_r3_canary_mf_v1` | 0.588 | 0.780 | 10.07% | 7.46% | 21.11% | 0.399 |
| Control: `bil_cash` | -1.814 | 9.662 | 2.58% | -0.04% | 0.19% | — |
| Control: `spy_buy_hold` | 0.757 | 0.903 | 15.51% | 12.89% | 24.25% | 0.100 |
| Control: `sixty_forty_spy_ief` | 0.523 | 0.755 | 8.09% | 5.47% | 20.96% | — |
| Control: `equal_weight_pool` | 0.559 | 0.775 | 8.92% | 6.31% | 19.13% | — |

## 3. Later Evaluation (Reused 2025-06-02 to 2026-12-07), Friction Stress & Winner Withholding

| Sleeve | Frozen Cell | Later ExSh | Later CAGR | Later ExCAGR | Later MaxDD | 1.5x Cost ExSh | 2.0x Cost ExSh | +2d Delay ExSh | Ex-Top1 ExSh | Ex-Top3 ExSh |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `phase3_r3_core_satellite_mf_v1` | `core55_mf20_g10_sat15__monthly_fixed` | 0.908 | 14.42% | 10.79% | 9.69% | 0.655 | 0.644 | 0.667 | 0.559 | 0.080 |
| `phase3_r3_core_mf_ensemble_v1` | `r3_ens_50_25_25__monthly_fixed` | 0.960 | 19.05% | 15.42% | 11.97% | 0.582 | 0.567 | 0.623 | 0.537 | 0.385 |
| `phase3_r3_all_weather_mf_v1` | `aw_mf25_pure_sweep__monthly_fixed` | 0.935 | 18.46% | 14.83% | 15.87% | 0.481 | 0.460 | 0.506 | 0.469 | 0.281 |
| `phase3_r3_canary_mf_v1` | `canary_mf_k6_buf5__monthly_fixed` | 0.565 | 14.41% | 10.78% | 18.46% | 0.430 | 0.405 | 0.453 | 0.387 | 0.270 |
| Control: `bil_cash` | `monthly_ref` | -2.370 | 3.56% | -0.07% | 0.30% | — | — | — | — | — |
| Control: `spy_buy_hold` | `monthly_ref` | 0.823 | 14.90% | 11.27% | 11.35% | — | — | — | — | — |
| Control: `sixty_forty_spy_ief` | `monthly_ref` | 0.681 | 9.46% | 5.83% | 6.89% | — | — | — | — | — |
| Control: `equal_weight_pool` | `monthly_ref` | 1.148 | 15.71% | 12.08% | 9.54% | — | — | — | — | — |

## 4. Chronological Era Stability (Net Excess Sharpe / Net CAGR / Max DD)

| Sleeve | 2012_2019_pre_covid | 2020_2021_covid | 2022_rate_shock | 2023_2026_high_rates |
| --- | ---: | ---: | ---: | ---: |
| `phase3_r3_core_satellite_mf_v1` | Sh 0.98 / 7.65% / DD 10.50% | Sh 0.84 / 12.08% / DD 20.93% | Sh -0.76 / -7.17% / DD 10.21% | Sh 0.60 / 10.72% / DD 11.44% |
| `phase3_r3_canary_mf_v1` | Sh 0.53 / 5.14% / DD 11.88% | Sh 1.01 / 17.13% / DD 18.78% | Sh -0.32 / -4.12% / DD 16.34% | Sh 0.06 / 5.02% / DD 12.05% |
| `phase3_r3_all_weather_mf_v1` | Sh 0.55 / 4.69% / DD 12.55% | Sh 0.77 / 10.63% / DD 18.51% | Sh -0.27 / -2.14% / DD 8.63% | Sh 0.49 / 10.21% / DD 11.22% |
| `phase3_r3_core_mf_ensemble_v1` | Sh 0.79 / 6.71% / DD 12.13% | Sh 0.88 / 13.19% / DD 20.48% | Sh -0.57 / -5.63% / DD 10.10% | Sh 0.48 / 9.64% / DD 11.28% |

## 5. Pairwise Full-OOS Daily Excess-Return Correlations

| Series | `phase3_r3_core_satellite_mf_v1` | `phase3_r3_canary_mf_v1` | `phase3_r3_all_weather_mf_v1` | `phase3_r3_core_mf_ensemble_v1` | `SPY_excess` |
| --- | ---: | ---: | ---: | ---: | ---: |
| `phase3_r3_core_satellite_mf_v1` | 1.000 | 0.783 | 0.849 | 0.941 | 0.887 |
| `phase3_r3_canary_mf_v1` | 0.783 | 1.000 | 0.828 | 0.914 | 0.601 |
| `phase3_r3_all_weather_mf_v1` | 0.849 | 0.828 | 1.000 | 0.929 | 0.679 |
| `phase3_r3_core_mf_ensemble_v1` | 0.941 | 0.914 | 0.929 | 1.000 | 0.795 |
| `SPY_excess` | 0.887 | 0.601 | 0.679 | 0.795 | 1.000 |

## 6. Mandatory Weakest Risky ETF Inspection (Lowest Cumulative Net Contribution, BIL/SGOV Excluded)

| Sleeve | Era | Weakest ETF | Net Contribution | Invested Sleeve Return | Chart |
| --- | --- | :---: | ---: | ---: | --- |
| `phase3_r3_core_satellite_mf_v1` | `oos` | `DBMF` | -1.23 pp | -10.77% | `phase3_r3_core_satellite_mf_v1/weakest_oos.png` |
| `phase3_r3_core_satellite_mf_v1` | `2012_2019_pre_covid` | `EWH` | -0.86 pp | -20.47% | `phase3_r3_core_satellite_mf_v1/weakest_2012_2019_pre_covid.png` |
| `phase3_r3_core_satellite_mf_v1` | `2020_2021_covid` | `VGK` | -0.45 pp | -10.20% | `phase3_r3_core_satellite_mf_v1/weakest_2020_2021_covid.png` |
| `phase3_r3_core_satellite_mf_v1` | `2022_rate_shock` | `QUAL` | -2.64 pp | -20.50% | `phase3_r3_core_satellite_mf_v1/weakest_2022_rate_shock.png` |
| `phase3_r3_core_satellite_mf_v1` | `2023_2026_high_rates` | `CTA` | -0.93 pp | -5.29% | `phase3_r3_core_satellite_mf_v1/weakest_2023_2026_high_rates.png` |
| `phase3_r3_canary_mf_v1` | `oos` | `PPLT` | -5.94 pp | -42.27% | `phase3_r3_canary_mf_v1/weakest_oos.png` |
| `phase3_r3_canary_mf_v1` | `2012_2019_pre_covid` | `USO` | -2.29 pp | -16.78% | `phase3_r3_canary_mf_v1/weakest_2012_2019_pre_covid.png` |
| `phase3_r3_canary_mf_v1` | `2020_2021_covid` | `PPLT` | -3.50 pp | -30.02% | `phase3_r3_canary_mf_v1/weakest_2020_2021_covid.png` |
| `phase3_r3_canary_mf_v1` | `2022_rate_shock` | `XLU` | -4.43 pp | -21.47% | `phase3_r3_canary_mf_v1/weakest_2022_rate_shock.png` |
| `phase3_r3_canary_mf_v1` | `2023_2026_high_rates` | `XLE` | -3.49 pp | -15.71% | `phase3_r3_canary_mf_v1/weakest_2023_2026_high_rates.png` |
| `phase3_r3_all_weather_mf_v1` | `oos` | `SLV` | -4.94 pp | -37.56% | `phase3_r3_all_weather_mf_v1/weakest_oos.png` |
| `phase3_r3_all_weather_mf_v1` | `2012_2019_pre_covid` | `SLV` | -3.78 pp | -29.27% | `phase3_r3_all_weather_mf_v1/weakest_2012_2019_pre_covid.png` |
| `phase3_r3_all_weather_mf_v1` | `2020_2021_covid` | `PPLT` | -1.38 pp | -10.77% | `phase3_r3_all_weather_mf_v1/weakest_2020_2021_covid.png` |
| `phase3_r3_all_weather_mf_v1` | `2022_rate_shock` | `SOXX` | -2.29 pp | -15.14% | `phase3_r3_all_weather_mf_v1/weakest_2022_rate_shock.png` |
| `phase3_r3_all_weather_mf_v1` | `2023_2026_high_rates` | `XLE` | -1.46 pp | -10.24% | `phase3_r3_all_weather_mf_v1/weakest_2023_2026_high_rates.png` |
| `phase3_r3_core_mf_ensemble_v1` | `oos` | `EWH` | -1.79 pp | -37.43% | `phase3_r3_core_mf_ensemble_v1/weakest_oos.png` |
| `phase3_r3_core_mf_ensemble_v1` | `2012_2019_pre_covid` | `SLV` | -2.16 pp | -36.82% | `phase3_r3_core_mf_ensemble_v1/weakest_2012_2019_pre_covid.png` |
| `phase3_r3_core_mf_ensemble_v1` | `2020_2021_covid` | `VGK` | -1.63 pp | -27.42% | `phase3_r3_core_mf_ensemble_v1/weakest_2020_2021_covid.png` |
| `phase3_r3_core_mf_ensemble_v1` | `2022_rate_shock` | `XLU` | -2.14 pp | -19.94% | `phase3_r3_core_mf_ensemble_v1/weakest_2022_rate_shock.png` |
| `phase3_r3_core_mf_ensemble_v1` | `2023_2026_high_rates` | `SLV` | -1.54 pp | -16.17% | `phase3_r3_core_mf_ensemble_v1/weakest_2023_2026_high_rates.png` |
