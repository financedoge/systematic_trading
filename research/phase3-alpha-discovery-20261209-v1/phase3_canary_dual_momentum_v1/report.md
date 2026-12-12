# Experiment Report: Phase 3 Round 2A: Canary-Protected Macro Dual Momentum (Damped-Vol) (`phase3_canary_dual_momentum_v1`)

- **Run ID**: `phase3_canary_dual_momentum_v1-20261212T143146Z-b8290f8b`
- **Spec SHA-256**: `f9746d1d4b5d76c723258c4e85675306090e88eafc57ff109957a6f9493e484c`
- **Governed Batch**: `ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4`
- **OOS Window**: `2013-02-14` to `2025-05-30` (3092 sessions)
- **Walk-Forward Gate**: `FAIL` | Stage: `candidate`

## Primary OOS vs Controls (Net of Tiered Costs, Excess over RF)

| Policy | Excess Sharpe | Raw Sharpe | CAGR | RF CAGR | Excess CAGR | Max DD | Turnover/yr |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Stitched OOS Primary | 0.508 | 0.630 | 6.93% | 1.44% | 5.49% | 26.51% | 8.42x |
| Matched Fixed-Interval (monthly_fixed) | 0.513 | 0.634 | 7.02% | 1.44% | 5.58% | 26.51% | 6.43x |
| Zero-Cash-Sweep Ablation (0% idle cash) | 0.495 | 0.617 | 6.76% | 1.44% | 5.32% | 26.71% | 7.15x |
| Control: `bil_cash` | -0.933 | 5.306 | 1.42% | 1.44% | -0.02% | 0.39% | 0.04x |
| Control: `spy_buy_hold` | 0.744 | 0.829 | 13.50% | 1.44% | 12.06% | 33.41% | 0.04x |
| Control: `sixty_forty_spy_ief` | 0.746 | 0.889 | 8.73% | 1.44% | 7.29% | 20.98% | 0.14x |
| Control: `equal_weight_pool` | 0.444 | 0.563 | 6.21% | 1.44% | 4.77% | 27.79% | 0.31x |

## Walk-Forward Gate Checks

- `governed_batch_verified`: **PASS** (`{"passed": true, "actual": "ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4"}`)
- `weakest_etf_inspected`: **PASS** (`{"passed": true, "actual": 5}`)
- `dynamic_vs_fixed_evaluated`: **PASS** (`{"passed": true, "actual": "monthly_fixed"}`)
- `oos_excess_sharpe`: **PASS** (`{"passed": true, "actual": 0.5079915338251743, "threshold": "> 0.0"}`)
- `oos_excess_cagr_positive`: **PASS** (`{"passed": true, "actual": 0.054856563860394836, "threshold": "> 0.0 (beats BIL net)"}`)
- `oos_max_drawdown`: **FAIL** (`{"passed": false, "actual": 0.2650701024338208, "threshold": "<= 0.25"}`)
- `cost_1_5x_delay2_robust`: **PASS** (`{"passed": true, "actual_cagr": 0.06013870398301724, "actual_excess_sharpe": 0.43088460770298415}`)
- `winner_withholding_top1`: **PASS** (`{"passed": true, "actual_excess_sharpe": 0.4232348613657569}`)

## Weakest Risky ETFs (Mandatory Inspection)

- `oos` -> `PPLT` | Net contrib: `-5.77 pp` | Chart: `weakest_oos.png`
- `2012_2019_pre_covid` -> `EWA` | Net contrib: `-2.51 pp` | Chart: `weakest_2012_2019_pre_covid.png`
- `2020_2021_covid` -> `PPLT` | Net contrib: `-3.51 pp` | Chart: `weakest_2020_2021_covid.png`
- `2022_rate_shock` -> `XLU` | Net contrib: `-2.97 pp` | Chart: `weakest_2022_rate_shock.png`
- `2023_2026_high_rates` -> `SLV` | Net contrib: `-3.17 pp` | Chart: `weakest_2023_2026_high_rates.png`
