# Experiment Report: Phase 3 Round 3A: 58-ETF Permanent Core (USMV/QUAL/SPY) + Managed Futures + Hysteresis Satellite (`phase3_r3_core_satellite_mf_v1`)

- **Run ID**: `phase3_r3_core_satellite_mf_v1-20261212T152554Z-2eb698c2`
- **Spec SHA-256**: `b7f600ce692347cb80d16c01b475a4adcb2244579e2aca886b97e0d69a355751`
- **Governed Batch**: `945d3fab0c1d6576be52912e97e894c95dd4f328209aa5c63b097cc8ba4e4255`
- **OOS Window**: `2013-02-14` to `2025-05-30` (3092 sessions)
- **Walk-Forward Gate**: `PASS` | Stage: `wf_pass`

## Primary OOS vs Controls (Net of Tiered Costs, Excess over RF)

| Policy | Excess Sharpe | Raw Sharpe | CAGR | RF CAGR | Excess CAGR | Max DD | Turnover/yr |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Stitched OOS Primary | 0.667 | 0.816 | 7.66% | 1.44% | 6.22% | 20.93% | 2.36x |
| Matched Fixed-Interval (monthly_fixed) | 0.720 | 0.865 | 8.37% | 1.44% | 6.92% | 21.92% | 1.70x |
| Zero-Cash-Sweep Ablation (0% idle cash) | 0.661 | 0.810 | 7.60% | 1.44% | 6.16% | 20.93% | 1.66x |
| Control: `bil_cash` | -0.933 | 5.306 | 1.42% | 1.44% | -0.02% | 0.39% | 0.04x |
| Control: `spy_buy_hold` | 0.744 | 0.829 | 13.50% | 1.44% | 12.06% | 33.41% | 0.04x |
| Control: `sixty_forty_spy_ief` | 0.746 | 0.889 | 8.73% | 1.44% | 7.29% | 20.98% | 0.14x |
| Control: `equal_weight_pool` | 0.454 | 0.574 | 6.34% | 1.44% | 4.90% | 28.00% | 0.31x |

## Walk-Forward Gate Checks

- `governed_batch_verified`: **PASS** (`{"passed": true, "actual": "945d3fab0c1d6576be52912e97e894c95dd4f328209aa5c63b097cc8ba4e4255"}`)
- `weakest_etf_inspected`: **PASS** (`{"passed": true, "actual": 5}`)
- `dynamic_vs_fixed_evaluated`: **PASS** (`{"passed": true, "actual": "monthly_fixed"}`)
- `oos_excess_sharpe`: **PASS** (`{"passed": true, "actual": 0.666592534947867, "threshold": "> 0.0"}`)
- `oos_excess_cagr_positive`: **PASS** (`{"passed": true, "actual": 0.06216232811039757, "threshold": "> 0.0 (beats BIL net)"}`)
- `oos_max_drawdown`: **PASS** (`{"passed": true, "actual": 0.20927595354883965, "threshold": "<= 0.25"}`)
- `cost_1_5x_delay2_robust`: **PASS** (`{"passed": true, "actual_cagr": 0.07587920882259058, "actual_excess_sharpe": 0.656115154049268}`)
- `winner_withholding_top1`: **PASS** (`{"passed": true, "actual_excess_sharpe": 0.5585553658065217}`)

## Weakest Risky ETFs (Mandatory Inspection)

- `oos` -> `DBMF` | Net contrib: `-1.23 pp` | Chart: `weakest_oos.png`
- `2012_2019_pre_covid` -> `EWH` | Net contrib: `-0.86 pp` | Chart: `weakest_2012_2019_pre_covid.png`
- `2020_2021_covid` -> `VGK` | Net contrib: `-0.45 pp` | Chart: `weakest_2020_2021_covid.png`
- `2022_rate_shock` -> `QUAL` | Net contrib: `-2.64 pp` | Chart: `weakest_2022_rate_shock.png`
- `2023_2026_high_rates` -> `CTA` | Net contrib: `-0.93 pp` | Chart: `weakest_2023_2026_high_rates.png`
