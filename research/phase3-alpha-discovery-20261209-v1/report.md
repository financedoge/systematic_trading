# Phase 3 Unlevered Long-Only ETF Alpha Discovery Tournament

- **Audited Batch**: `ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4` (`var\governance\listed-2026-12-08-ee091175b336`)
- **Universe**: Full supported 52-ETF audited pool (100% long-only, unlevered, non-leveraged USD ETFs, `$150,000` tiered-ADV friction, integer shares)
- **Expanding Walk-Forward OOS Window**: `2013-02-14` to `2025-05-30` (3092 sessions, 21-session purge gap)
- **Untouched Holdout Window**: `2025-06-02` to `2026-12-07` (frozen final-fold selection, never used for training selection)

## 1. Stitched Expanding OOS Leaderboard vs Matched Net Controls

| Sleeve / Benchmark | Gate | OOS Excess Sharpe | OOS Raw Sharpe | OOS CAGR | RF CAGR | Excess CAGR | Max DD | Turnover/yr | Avg BIL Sweep | Dynamic vs Fixed ΔSharpe | BIL Sweep CAGR Pickup |
| --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `phase3_overnight_drift_v1` | PASS | 0.316 | 0.536 | 3.33% | 1.44% | 1.89% | 21.27% | 5.08x | 27.64% | 0.000 | 0.38% |
| `phase3_cluster_dual_tsmom_v1` | PASS | 0.293 | 0.486 | 3.37% | 1.44% | 1.93% | 13.82% | 7.90x | 19.34% | 0.008 | 0.29% |
| `phase3_damped_mom_carry_v1` | PASS | 0.275 | 0.415 | 3.79% | 1.44% | 2.35% | 24.65% | 4.52x | 7.08% | -0.022 | 0.07% |
| `phase3_carry_trend_v1` | PASS | 0.272 | 0.493 | 3.03% | 1.44% | 1.58% | 16.08% | 5.73x | 16.36% | -0.095 | 0.27% |
| `phase3_core_satellite_ensemble_v1` | PASS | 0.212 | 0.450 | 2.55% | 1.44% | 1.11% | 17.04% | 6.47x | 21.05% | -0.098 | 0.31% |
| `phase3_canary_dual_momentum_v1` | FAIL | 0.508 | 0.630 | 6.93% | 1.44% | 5.49% | 26.51% | 8.42x | 12.23% | -0.005 | 0.17% |
| `phase3_all_weather_trend_v1` | FAIL | 0.412 | 0.528 | 5.93% | 1.44% | 4.49% | 25.97% | 5.64x | 15.48% | -0.104 | 0.10% |
| `phase3_macro_ensemble_v2` | FAIL | 0.379 | 0.492 | 5.56% | 1.44% | 4.12% | 30.53% | 6.39x | 8.57% | -0.081 | 0.06% |
| Control: `bil_cash` | ref | -0.933 | 5.306 | 1.42% | 1.44% | -0.02% | 0.39% | 0.04x | 98.94% | — | — |
| Control: `spy_buy_hold` | ref | 0.744 | 0.829 | 13.50% | 1.44% | 12.06% | 33.41% | 0.04x | 0.00% | — | — |
| Control: `sixty_forty_spy_ief` | ref | 0.746 | 0.889 | 8.73% | 1.44% | 7.29% | 20.98% | 0.14x | 0.00% | — | — |
| Control: `equal_weight_pool` | ref | 0.444 | 0.563 | 6.21% | 1.44% | 4.77% | 27.79% | 0.31x | 0.00% | — | — |

> **Empirical Legacy Incumbent Context (`FR25` / Seven-Group Baseline)**: Per frozen `docs/research-state.md` (Dec 3, 2026),
> the legacy 2023–Nov 2026 monthly baseline earned `6.12%` CAGR / `1.162` zero-RF Sharpe / `4.72%` max DD (with ~`5.0%` BIL RF during 2023–2025, implying ~`1.1%` excess CAGR and ~`0.2–0.3` excess Sharpe) while legacy selected-linear earned `4.47%` CAGR (below BIL). Treat `FR25` strictly as empirical incumbent context alongside `BIL`, `SPY`, `60/40`, and `52-ETF Equal-Weight`.

## 2. Untouched Holdout (`2025-06-02` to `2026-12-07`), Friction Stress & Winner Withholding

| Sleeve | Holdout Cell | Holdout Excess Sharpe | Holdout CAGR | Holdout Excess CAGR | Holdout Max DD | 1.5x Cost Sharpe | 2.0x Cost Sharpe | +2d Delay Sharpe | Ex-Top1 Sharpe | Ex-Top3 Sharpe |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `phase3_overnight_drift_v1` | `overnight_w63_p00__monthly_fixed` | 0.612 | 8.50% | 4.87% | 7.07% | 0.281 | 0.247 | 0.322 | 0.214 | 0.117 |
| `phase3_cluster_dual_tsmom_v1` | `dual_tsmom_k8_c2__monthly_fixed` | 0.657 | 9.88% | 6.25% | 9.61% | 0.246 | 0.199 | 0.242 | 0.247 | 0.158 |
| `phase3_damped_mom_carry_v1` | `damped_k8_buf6_c75__l1_drift_20` | 0.713 | 15.29% | 11.66% | 20.34% | 0.256 | 0.236 | 0.305 | 0.191 | 0.060 |
| `phase3_carry_trend_v1` | `carry_trend_189_h50__l1_drift_12` | -0.231 | 2.14% | -1.49% | 7.31% | 0.235 | 0.197 | 0.283 | 0.187 | 0.036 |
| `phase3_core_satellite_ensemble_v1` | `ensemble_40_35_25__monthly_fixed` | 0.603 | 7.94% | 4.31% | 6.95% | 0.164 | 0.116 | 0.226 | 0.149 | 0.065 |
| `phase3_canary_dual_momentum_v1` | `canary_broad_k6__monthly_or_l1_25` | 0.926 | 23.82% | 20.20% | 14.15% | 0.478 | 0.448 | 0.461 | 0.423 | 0.332 |
| `phase3_all_weather_trend_v1` | `all_weather_pure_sweep__l1_drift_20` | 0.876 | 22.84% | 19.21% | 21.17% | 0.391 | 0.371 | 0.443 | 0.306 | 0.212 |
| `phase3_macro_ensemble_v2` | `macro_ens_40_35_25__l1_drift_20` | 1.145 | 30.44% | 26.81% | 16.36% | 0.357 | 0.335 | 0.425 | 0.330 | 0.198 |
| Control: `bil_cash` | `monthly_ref` | -2.370 | 3.56% | -0.07% | 0.30% | — | — | — | — | — |
| Control: `spy_buy_hold` | `monthly_ref` | 0.823 | 14.90% | 11.27% | 11.35% | — | — | — | — | — |
| Control: `sixty_forty_spy_ief` | `monthly_ref` | 0.681 | 9.46% | 5.83% | 6.89% | — | — | — | — | — |
| Control: `equal_weight_pool` | `monthly_ref` | 1.130 | 16.16% | 12.53% | 10.12% | — | — | — | — | — |

## 3. Chronological Era Stability (Net Excess Sharpe / Net CAGR / Max DD)

| Sleeve | 2012_2019_pre_covid | 2020_2021_covid | 2022_rate_shock | 2023_2026_high_rates |
| --- | ---: | ---: | ---: | ---: |
| `phase3_cluster_dual_tsmom_v1` | Sh 0.46 / 3.40% / DD 10.23% | Sh 0.42 / 3.87% / DD 13.82% | Sh -0.76 / -3.79% / DD 7.75% | Sh 0.16 / 6.00% / DD 7.17% |
| `phase3_carry_trend_v1` | Sh 0.54 / 3.57% / DD 8.62% | Sh 0.16 / 1.20% / DD 16.08% | Sh -1.06 / -3.43% / DD 5.95% | Sh 0.16 / 5.81% / DD 5.15% |
| `phase3_overnight_drift_v1` | Sh 0.48 / 3.31% / DD 15.63% | Sh 0.68 / 5.89% / DD 15.08% | Sh -0.66 / -1.84% / DD 4.46% | Sh -0.17 / 3.48% / DD 7.60% |
| `phase3_core_satellite_ensemble_v1` | Sh 0.49 / 3.14% / DD 9.97% | Sh 0.16 / 1.07% / DD 14.74% | Sh -1.52 / -5.79% / DD 6.30% | Sh 0.16 / 5.80% / DD 6.29% |
| `phase3_canary_dual_momentum_v1` | Sh 0.63 / 5.77% / DD 14.02% | Sh 0.85 / 14.95% / DD 21.12% | Sh 0.28 / 4.59% / DD 14.01% | Sh 0.05 / 4.81% / DD 12.67% |
| `phase3_all_weather_trend_v1` | Sh 0.43 / 4.27% / DD 15.29% | Sh 0.67 / 11.62% / DD 23.03% | Sh 0.15 / 2.61% / DD 13.07% | Sh 0.25 / 7.49% / DD 13.16% |
| `phase3_damped_mom_carry_v1` | Sh 0.26 / 2.36% / DD 15.97% | Sh 0.47 / 6.07% / DD 19.29% | Sh -0.18 / -1.86% / DD 14.05% | Sh 0.37 / 8.57% / DD 9.93% |
| `phase3_macro_ensemble_v2` | Sh 0.45 / 4.50% / DD 16.30% | Sh 0.59 / 10.21% / DD 24.90% | Sh 0.10 / 1.77% / DD 16.81% | Sh 0.18 / 6.45% / DD 13.03% |

## 4. Pairwise Stitched OOS Daily Excess-Return Correlations (Orthogonality Check)

| Series | `phase3_cluster_dual_tsmom_v1` | `phase3_carry_trend_v1` | `phase3_overnight_drift_v1` | `phase3_core_satellite_ensemble_v1` | `phase3_canary_dual_momentum_v1` | `phase3_all_weather_trend_v1` | `phase3_damped_mom_carry_v1` | `phase3_macro_ensemble_v2` | `SPY_excess` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `phase3_cluster_dual_tsmom_v1` | 1.000 | 0.790 | 0.837 | 0.943 | 0.827 | 0.815 | 0.863 | 0.845 | 0.567 |
| `phase3_carry_trend_v1` | 0.790 | 1.000 | 0.781 | 0.867 | 0.740 | 0.774 | 0.772 | 0.778 | 0.666 |
| `phase3_overnight_drift_v1` | 0.837 | 0.781 | 1.000 | 0.889 | 0.763 | 0.761 | 0.807 | 0.777 | 0.548 |
| `phase3_core_satellite_ensemble_v1` | 0.943 | 0.867 | 0.889 | 1.000 | 0.808 | 0.825 | 0.859 | 0.839 | 0.618 |
| `phase3_canary_dual_momentum_v1` | 0.827 | 0.740 | 0.763 | 0.808 | 1.000 | 0.868 | 0.872 | 0.939 | 0.601 |
| `phase3_all_weather_trend_v1` | 0.815 | 0.774 | 0.761 | 0.825 | 0.868 | 1.000 | 0.893 | 0.935 | 0.740 |
| `phase3_damped_mom_carry_v1` | 0.863 | 0.772 | 0.807 | 0.859 | 0.872 | 0.893 | 1.000 | 0.906 | 0.651 |
| `phase3_macro_ensemble_v2` | 0.845 | 0.778 | 0.777 | 0.839 | 0.939 | 0.935 | 0.906 | 1.000 | 0.680 |
| `SPY_excess` | 0.567 | 0.666 | 0.548 | 0.618 | 0.601 | 0.740 | 0.651 | 0.680 | 1.000 |

## 5. Mandatory Weakest Risky ETF Inspection (Lowest Cumulative Net Contribution, Cash/BIL Excluded)

| Sleeve | Era | Weakest ETF | Net Contribution | Invested Sleeve Return | Chart |
| --- | --- | :---: | ---: | ---: | --- |
| `phase3_cluster_dual_tsmom_v1` | `oos` | `EWU` | -2.29 pp | -15.42% | `phase3_cluster_dual_tsmom_v1/weakest_oos.png` |
| `phase3_cluster_dual_tsmom_v1` | `2012_2019_pre_covid` | `PPLT` | -1.32 pp | -16.59% | `phase3_cluster_dual_tsmom_v1/weakest_2012_2019_pre_covid.png` |
| `phase3_cluster_dual_tsmom_v1` | `2020_2021_covid` | `EMB` | -3.27 pp | -16.62% | `phase3_cluster_dual_tsmom_v1/weakest_2020_2021_covid.png` |
| `phase3_cluster_dual_tsmom_v1` | `2022_rate_shock` | `XLU` | -1.97 pp | -14.44% | `phase3_cluster_dual_tsmom_v1/weakest_2022_rate_shock.png` |
| `phase3_cluster_dual_tsmom_v1` | `2023_2026_high_rates` | `SLV` | -2.08 pp | -32.93% | `phase3_cluster_dual_tsmom_v1/weakest_2023_2026_high_rates.png` |
| `phase3_carry_trend_v1` | `oos` | `EWU` | -2.57 pp | -6.11% | `phase3_carry_trend_v1/weakest_oos.png` |
| `phase3_carry_trend_v1` | `2012_2019_pre_covid` | `EWH` | -2.04 pp | -9.85% | `phase3_carry_trend_v1/weakest_2012_2019_pre_covid.png` |
| `phase3_carry_trend_v1` | `2020_2021_covid` | `EMB` | -4.24 pp | -20.75% | `phase3_carry_trend_v1/weakest_2020_2021_covid.png` |
| `phase3_carry_trend_v1` | `2022_rate_shock` | `INDA` | -1.59 pp | -18.01% | `phase3_carry_trend_v1/weakest_2022_rate_shock.png` |
| `phase3_carry_trend_v1` | `2023_2026_high_rates` | `XLE` | -0.95 pp | -15.52% | `phase3_carry_trend_v1/weakest_2023_2026_high_rates.png` |
| `phase3_overnight_drift_v1` | `oos` | `USO` | -5.12 pp | -48.26% | `phase3_overnight_drift_v1/weakest_oos.png` |
| `phase3_overnight_drift_v1` | `2012_2019_pre_covid` | `USO` | -3.17 pp | -35.99% | `phase3_overnight_drift_v1/weakest_2012_2019_pre_covid.png` |
| `phase3_overnight_drift_v1` | `2020_2021_covid` | `EMB` | -1.66 pp | -15.84% | `phase3_overnight_drift_v1/weakest_2020_2021_covid.png` |
| `phase3_overnight_drift_v1` | `2022_rate_shock` | `XLV` | -0.88 pp | -6.86% | `phase3_overnight_drift_v1/weakest_2022_rate_shock.png` |
| `phase3_overnight_drift_v1` | `2023_2026_high_rates` | `USO` | -2.15 pp | -29.51% | `phase3_overnight_drift_v1/weakest_2023_2026_high_rates.png` |
| `phase3_core_satellite_ensemble_v1` | `oos` | `USO` | -3.04 pp | -59.97% | `phase3_core_satellite_ensemble_v1/weakest_oos.png` |
| `phase3_core_satellite_ensemble_v1` | `2012_2019_pre_covid` | `EWU` | -1.25 pp | -10.08% | `phase3_core_satellite_ensemble_v1/weakest_2012_2019_pre_covid.png` |
| `phase3_core_satellite_ensemble_v1` | `2020_2021_covid` | `EMB` | -3.48 pp | -15.09% | `phase3_core_satellite_ensemble_v1/weakest_2020_2021_covid.png` |
| `phase3_core_satellite_ensemble_v1` | `2022_rate_shock` | `XLU` | -2.03 pp | -9.39% | `phase3_core_satellite_ensemble_v1/weakest_2022_rate_shock.png` |
| `phase3_core_satellite_ensemble_v1` | `2023_2026_high_rates` | `DBC` | -1.17 pp | -14.52% | `phase3_core_satellite_ensemble_v1/weakest_2023_2026_high_rates.png` |
| `phase3_canary_dual_momentum_v1` | `oos` | `PPLT` | -5.77 pp | -39.14% | `phase3_canary_dual_momentum_v1/weakest_oos.png` |
| `phase3_canary_dual_momentum_v1` | `2012_2019_pre_covid` | `EWA` | -2.51 pp | -16.98% | `phase3_canary_dual_momentum_v1/weakest_2012_2019_pre_covid.png` |
| `phase3_canary_dual_momentum_v1` | `2020_2021_covid` | `PPLT` | -3.51 pp | -25.88% | `phase3_canary_dual_momentum_v1/weakest_2020_2021_covid.png` |
| `phase3_canary_dual_momentum_v1` | `2022_rate_shock` | `XLU` | -2.97 pp | -13.63% | `phase3_canary_dual_momentum_v1/weakest_2022_rate_shock.png` |
| `phase3_canary_dual_momentum_v1` | `2023_2026_high_rates` | `SLV` | -3.17 pp | -32.72% | `phase3_canary_dual_momentum_v1/weakest_2023_2026_high_rates.png` |
| `phase3_all_weather_trend_v1` | `oos` | `SLV` | -8.02 pp | -41.22% | `phase3_all_weather_trend_v1/weakest_oos.png` |
| `phase3_all_weather_trend_v1` | `2012_2019_pre_covid` | `SLV` | -4.39 pp | -22.47% | `phase3_all_weather_trend_v1/weakest_2012_2019_pre_covid.png` |
| `phase3_all_weather_trend_v1` | `2020_2021_covid` | `VGK` | -2.63 pp | -23.29% | `phase3_all_weather_trend_v1/weakest_2020_2021_covid.png` |
| `phase3_all_weather_trend_v1` | `2022_rate_shock` | `SOXX` | -2.86 pp | -11.85% | `phase3_all_weather_trend_v1/weakest_2022_rate_shock.png` |
| `phase3_all_weather_trend_v1` | `2023_2026_high_rates` | `XLY` | -4.26 pp | -19.77% | `phase3_all_weather_trend_v1/weakest_2023_2026_high_rates.png` |
| `phase3_damped_mom_carry_v1` | `oos` | `EWJ` | -4.01 pp | -32.33% | `phase3_damped_mom_carry_v1/weakest_oos.png` |
| `phase3_damped_mom_carry_v1` | `2012_2019_pre_covid` | `EWJ` | -3.82 pp | -32.08% | `phase3_damped_mom_carry_v1/weakest_2012_2019_pre_covid.png` |
| `phase3_damped_mom_carry_v1` | `2020_2021_covid` | `EMB` | -5.16 pp | -27.49% | `phase3_damped_mom_carry_v1/weakest_2020_2021_covid.png` |
| `phase3_damped_mom_carry_v1` | `2022_rate_shock` | `INDA` | -2.66 pp | -16.64% | `phase3_damped_mom_carry_v1/weakest_2022_rate_shock.png` |
| `phase3_damped_mom_carry_v1` | `2023_2026_high_rates` | `SLV` | -2.59 pp | -24.17% | `phase3_damped_mom_carry_v1/weakest_2023_2026_high_rates.png` |
| `phase3_macro_ensemble_v2` | `oos` | `USO` | -5.01 pp | -45.84% | `phase3_macro_ensemble_v2/weakest_oos.png` |
| `phase3_macro_ensemble_v2` | `2012_2019_pre_covid` | `SLV` | -3.90 pp | -34.45% | `phase3_macro_ensemble_v2/weakest_2012_2019_pre_covid.png` |
| `phase3_macro_ensemble_v2` | `2020_2021_covid` | `VGK` | -2.57 pp | -26.52% | `phase3_macro_ensemble_v2/weakest_2020_2021_covid.png` |
| `phase3_macro_ensemble_v2` | `2022_rate_shock` | `XLU` | -3.24 pp | -19.12% | `phase3_macro_ensemble_v2/weakest_2022_rate_shock.png` |
| `phase3_macro_ensemble_v2` | `2023_2026_high_rates` | `SLV` | -5.82 pp | -37.77% | `phase3_macro_ensemble_v2/weakest_2023_2026_high_rates.png` |

## 6. Next-Cycle Unlevered Orthogonal ETF Onboarding Checklist (Audited Recorder Queue)

| Symbol | Category | Fee (bps) | Inception | Why Orthogonal | Audited Onboarding Action |
| :---: | --- | ---: | :---: | --- | --- |
| `DBMF` | Unlevered Managed Futures (1x active CTA replication) | 85 | 2019-05-08 | Long/short cross-asset futures trend inside an unlevered 1x US ETF wrapper; strong 2022 inflation/rate-shock crisis alpha. | Add verified iMGP issuer page token + ISIN to config/research-etf-recorders.json and publish audited batch. |
| `KMLM` | Unlevered Managed Futures (1x rules-based trend index) | 90 | 2020-12-02 | Pure commodities/currencies/rates futures trend with zero equity exposure; low correlation to SPY and long-only bonds. | Add verified KraneShares/Mount Lucas issuer token + ISIN to config/research-etf-recorders.json and publish audited batch. |
| `CTA` | Unlevered Managed Futures (1x active systematic trend + carry) | 75 | 2022-03-08 | Systematic rates & commodities CTA with mean-reversion/carry sleeves; explicitly excludes equity futures. | Add verified Simplify issuer token + ISIN to config/research-etf-recorders.json and publish audited batch. |
| `SGOV` | 0-3 Month US Treasury Bill Cash Sweep (lower fee than BIL) | 9 | 2020-05-29 | 5 bp lower expense ratio than BIL (14 bp) for the idle cash sweep sleeve once audited history starts 2020-05-29. | Add verified iShares issuer token + ISIN to config/research-etf-recorders.json; keep BIL as pre-2020 sweep fallback. |
| `USMV` | US Minimum Volatility Equity Factor (1x unlevered) | 15 | 2011-10-18 | Defensive low-beta equity exposure with lower drawdown and cleaner vol-scaled risk parity fit than broad SPY. | Add verified iShares issuer token + ISIN to config/research-etf-recorders.json and publish audited batch. |
| `QUAL` | US Quality Equity Factor (1x unlevered) | 15 | 2013-07-16 | High-ROE, low-leverage balance-sheet quality factor; improves equity sleeve resilience during rising-rate/credit stress. | Add verified iShares issuer token + ISIN to config/research-etf-recorders.json and publish audited batch. |
