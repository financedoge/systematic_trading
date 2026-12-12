# Experiment Report: Phase 3 Round 2D: Unlevered Macro Multi-Sleeve Ensemble (Canary + All-Weather + Damped Mom-Carry) (`phase3_macro_ensemble_v2`)

- **Run ID**: `phase3_macro_ensemble_v2-20261212T143223Z-aaace1cb`
- **Spec SHA-256**: `3ff7ab733ac537cf6ef038ead80bc7acdb1300103db7bd9bf0405233f7c81a0b`
- **Governed Batch**: `ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4`
- **OOS Window**: `2013-02-14` to `2025-05-30` (3092 sessions)
- **Walk-Forward Gate**: `FAIL` | Stage: `candidate`

## Primary OOS vs Controls (Net of Tiered Costs, Excess over RF)

| Policy | Excess Sharpe | Raw Sharpe | CAGR | RF CAGR | Excess CAGR | Max DD | Turnover/yr |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Stitched OOS Primary | 0.379 | 0.492 | 5.56% | 1.44% | 4.12% | 30.53% | 6.39x |
| Matched Fixed-Interval (monthly_fixed) | 0.460 | 0.572 | 6.70% | 1.44% | 5.26% | 30.53% | 5.17x |
| Zero-Cash-Sweep Ablation (0% idle cash) | 0.374 | 0.487 | 5.50% | 1.44% | 4.06% | 30.71% | 5.76x |
| Control: `bil_cash` | -0.933 | 5.306 | 1.42% | 1.44% | -0.02% | 0.39% | 0.04x |
| Control: `spy_buy_hold` | 0.744 | 0.829 | 13.50% | 1.44% | 12.06% | 33.41% | 0.04x |
| Control: `sixty_forty_spy_ief` | 0.746 | 0.889 | 8.73% | 1.44% | 7.29% | 20.98% | 0.14x |
| Control: `equal_weight_pool` | 0.444 | 0.563 | 6.21% | 1.44% | 4.77% | 27.79% | 0.31x |

## Walk-Forward Gate Checks

- `governed_batch_verified`: **PASS** (`{"passed": true, "actual": "ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4"}`)
- `weakest_etf_inspected`: **PASS** (`{"passed": true, "actual": 5}`)
- `dynamic_vs_fixed_evaluated`: **PASS** (`{"passed": true, "actual": "monthly_fixed"}`)
- `oos_excess_sharpe`: **PASS** (`{"passed": true, "actual": 0.37865219911152975, "threshold": "> 0.0"}`)
- `oos_excess_cagr_positive`: **PASS** (`{"passed": true, "actual": 0.041239995349511505, "threshold": "> 0.0 (beats BIL net)"}`)
- `oos_max_drawdown`: **FAIL** (`{"passed": false, "actual": 0.30532945387196586, "threshold": "<= 0.25"}`)
- `cost_1_5x_delay2_robust`: **PASS** (`{"passed": true, "actual_cagr": 0.059019461508396986, "actual_excess_sharpe": 0.40305672572327045}`)
- `winner_withholding_top1`: **PASS** (`{"passed": true, "actual_excess_sharpe": 0.32987649604062075}`)

## Weakest Risky ETFs (Mandatory Inspection)

- `oos` -> `USO` | Net contrib: `-5.01 pp` | Chart: `weakest_oos.png`
- `2012_2019_pre_covid` -> `SLV` | Net contrib: `-3.90 pp` | Chart: `weakest_2012_2019_pre_covid.png`
- `2020_2021_covid` -> `VGK` | Net contrib: `-2.57 pp` | Chart: `weakest_2020_2021_covid.png`
- `2022_rate_shock` -> `XLU` | Net contrib: `-3.24 pp` | Chart: `weakest_2022_rate_shock.png`
- `2023_2026_high_rates` -> `SLV` | Net contrib: `-5.82 pp` | Chart: `weakest_2023_2026_high_rates.png`
