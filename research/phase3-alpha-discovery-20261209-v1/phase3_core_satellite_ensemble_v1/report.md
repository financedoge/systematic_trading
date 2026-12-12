# Experiment Report: Phase 3 Sleeve 4: Multi-Sleeve Core-Satellite Ensemble (TSMOM + Carry + Overnight) (`phase3_core_satellite_ensemble_v1`)

- **Run ID**: `phase3_core_satellite_ensemble_v1-20261212T143132Z-8b6f42b3`
- **Spec SHA-256**: `d37841d40311c5c3543027c8e233672af49dc5c72cdeb258df1be539fe4b915c`
- **Governed Batch**: `ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4`
- **OOS Window**: `2013-02-14` to `2025-05-30` (3092 sessions)
- **Walk-Forward Gate**: `PASS` | Stage: `wf_pass`

## Primary OOS vs Controls (Net of Tiered Costs, Excess over RF)

| Policy | Excess Sharpe | Raw Sharpe | CAGR | RF CAGR | Excess CAGR | Max DD | Turnover/yr |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Stitched OOS Primary | 0.212 | 0.450 | 2.55% | 1.44% | 1.11% | 17.04% | 6.47x |
| Matched Fixed-Interval (monthly_fixed) | 0.310 | 0.534 | 3.26% | 1.44% | 1.82% | 19.34% | 4.33x |
| Zero-Cash-Sweep Ablation (0% idle cash) | 0.161 | 0.400 | 2.24% | 1.44% | 0.80% | 17.38% | 5.58x |
| Control: `bil_cash` | -0.933 | 5.306 | 1.42% | 1.44% | -0.02% | 0.39% | 0.04x |
| Control: `spy_buy_hold` | 0.744 | 0.829 | 13.50% | 1.44% | 12.06% | 33.41% | 0.04x |
| Control: `sixty_forty_spy_ief` | 0.746 | 0.889 | 8.73% | 1.44% | 7.29% | 20.98% | 0.14x |
| Control: `equal_weight_pool` | 0.444 | 0.563 | 6.21% | 1.44% | 4.77% | 27.79% | 0.31x |

## Walk-Forward Gate Checks

- `governed_batch_verified`: **PASS** (`{"passed": true, "actual": "ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4"}`)
- `weakest_etf_inspected`: **PASS** (`{"passed": true, "actual": 5}`)
- `dynamic_vs_fixed_evaluated`: **PASS** (`{"passed": true, "actual": "monthly_fixed"}`)
- `oos_excess_sharpe`: **PASS** (`{"passed": true, "actual": 0.21180940769236767, "threshold": "> 0.0"}`)
- `oos_excess_cagr_positive`: **PASS** (`{"passed": true, "actual": 0.011137151141053847, "threshold": "> 0.0 (beats BIL net)"}`)
- `oos_max_drawdown`: **PASS** (`{"passed": true, "actual": 0.17044541115551692, "threshold": "<= 0.25"}`)
- `cost_1_5x_delay2_robust`: **PASS** (`{"passed": true, "actual_cagr": 0.02356098994714384, "actual_excess_sharpe": 0.17901907847671023}`)
- `winner_withholding_top1`: **PASS** (`{"passed": true, "actual_excess_sharpe": 0.1487909365637391}`)

## Weakest Risky ETFs (Mandatory Inspection)

- `oos` -> `USO` | Net contrib: `-3.04 pp` | Chart: `weakest_oos.png`
- `2012_2019_pre_covid` -> `EWU` | Net contrib: `-1.25 pp` | Chart: `weakest_2012_2019_pre_covid.png`
- `2020_2021_covid` -> `EMB` | Net contrib: `-3.48 pp` | Chart: `weakest_2020_2021_covid.png`
- `2022_rate_shock` -> `XLU` | Net contrib: `-2.03 pp` | Chart: `weakest_2022_rate_shock.png`
- `2023_2026_high_rates` -> `DBC` | Net contrib: `-1.17 pp` | Chart: `weakest_2023_2026_high_rates.png`
