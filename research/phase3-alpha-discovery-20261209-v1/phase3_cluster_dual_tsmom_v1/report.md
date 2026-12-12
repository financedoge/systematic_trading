# Experiment Report: Phase 3 Sleeve 1: Cluster-Capped Excess-over-BIL Dual TSMOM (`phase3_cluster_dual_tsmom_v1`)

- **Run ID**: `phase3_cluster_dual_tsmom_v1-20261212T143053Z-c89d95c8`
- **Spec SHA-256**: `e9dbc86db25dbebac6e47a66bbf4fa36c80000b2c799b827dd841f40f08b5dcc`
- **Governed Batch**: `ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4`
- **OOS Window**: `2013-02-14` to `2025-05-30` (3092 sessions)
- **Walk-Forward Gate**: `PASS` | Stage: `wf_pass`

## Primary OOS vs Controls (Net of Tiered Costs, Excess over RF)

| Policy | Excess Sharpe | Raw Sharpe | CAGR | RF CAGR | Excess CAGR | Max DD | Turnover/yr |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Stitched OOS Primary | 0.293 | 0.486 | 3.37% | 1.44% | 1.93% | 13.82% | 7.90x |
| Matched Fixed-Interval (monthly_fixed) | 0.284 | 0.461 | 3.46% | 1.44% | 2.02% | 23.87% | 5.11x |
| Zero-Cash-Sweep Ablation (0% idle cash) | 0.255 | 0.449 | 3.09% | 1.44% | 1.65% | 13.82% | 6.89x |
| Control: `bil_cash` | -0.933 | 5.306 | 1.42% | 1.44% | -0.02% | 0.39% | 0.04x |
| Control: `spy_buy_hold` | 0.744 | 0.829 | 13.50% | 1.44% | 12.06% | 33.41% | 0.04x |
| Control: `sixty_forty_spy_ief` | 0.746 | 0.889 | 8.73% | 1.44% | 7.29% | 20.98% | 0.14x |
| Control: `equal_weight_pool` | 0.444 | 0.563 | 6.21% | 1.44% | 4.77% | 27.79% | 0.31x |

## Walk-Forward Gate Checks

- `governed_batch_verified`: **PASS** (`{"passed": true, "actual": "ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4"}`)
- `weakest_etf_inspected`: **PASS** (`{"passed": true, "actual": 5}`)
- `dynamic_vs_fixed_evaluated`: **PASS** (`{"passed": true, "actual": "monthly_fixed"}`)
- `oos_excess_sharpe`: **PASS** (`{"passed": true, "actual": 0.2926621004354, "threshold": "> 0.0"}`)
- `oos_excess_cagr_positive`: **PASS** (`{"passed": true, "actual": 0.01933038368546014, "threshold": "> 0.0 (beats BIL net)"}`)
- `oos_max_drawdown`: **PASS** (`{"passed": true, "actual": 0.13822877062898808, "threshold": "<= 0.25"}`)
- `cost_1_5x_delay2_robust`: **PASS** (`{"passed": true, "actual_cagr": 0.026505960178585974, "actual_excess_sharpe": 0.19587992697902604}`)
- `winner_withholding_top1`: **PASS** (`{"passed": true, "actual_excess_sharpe": 0.2468451787554198}`)

## Weakest Risky ETFs (Mandatory Inspection)

- `oos` -> `EWU` | Net contrib: `-2.29 pp` | Chart: `weakest_oos.png`
- `2012_2019_pre_covid` -> `PPLT` | Net contrib: `-1.32 pp` | Chart: `weakest_2012_2019_pre_covid.png`
- `2020_2021_covid` -> `EMB` | Net contrib: `-3.27 pp` | Chart: `weakest_2020_2021_covid.png`
- `2022_rate_shock` -> `XLU` | Net contrib: `-1.97 pp` | Chart: `weakest_2022_rate_shock.png`
- `2023_2026_high_rates` -> `SLV` | Net contrib: `-2.08 pp` | Chart: `weakest_2023_2026_high_rates.png`
