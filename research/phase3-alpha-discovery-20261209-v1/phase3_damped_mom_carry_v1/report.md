# Experiment Report: Phase 3 Round 2C: Vol-Damped Excess Momentum + Cash Carry with Rank Hysteresis (`phase3_damped_mom_carry_v1`)

- **Run ID**: `phase3_damped_mom_carry_v1-20261212T143211Z-7a1097f7`
- **Spec SHA-256**: `281753eacf16721c186b0b9586ab83738f2b6426d1e843af96f71edd2ff4585f`
- **Governed Batch**: `ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4`
- **OOS Window**: `2013-02-14` to `2025-05-30` (3092 sessions)
- **Walk-Forward Gate**: `PASS` | Stage: `wf_pass`

## Primary OOS vs Controls (Net of Tiered Costs, Excess over RF)

| Policy | Excess Sharpe | Raw Sharpe | CAGR | RF CAGR | Excess CAGR | Max DD | Turnover/yr |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Stitched OOS Primary | 0.275 | 0.415 | 3.79% | 1.44% | 2.35% | 24.65% | 4.52x |
| Matched Fixed-Interval (monthly_fixed) | 0.298 | 0.432 | 4.12% | 1.44% | 2.68% | 30.48% | 3.41x |
| Zero-Cash-Sweep Ablation (0% idle cash) | 0.269 | 0.409 | 3.73% | 1.44% | 2.29% | 24.80% | 4.01x |
| Control: `bil_cash` | -0.933 | 5.306 | 1.42% | 1.44% | -0.02% | 0.39% | 0.04x |
| Control: `spy_buy_hold` | 0.744 | 0.829 | 13.50% | 1.44% | 12.06% | 33.41% | 0.04x |
| Control: `sixty_forty_spy_ief` | 0.746 | 0.889 | 8.73% | 1.44% | 7.29% | 20.98% | 0.14x |
| Control: `equal_weight_pool` | 0.444 | 0.563 | 6.21% | 1.44% | 4.77% | 27.79% | 0.31x |

## Walk-Forward Gate Checks

- `governed_batch_verified`: **PASS** (`{"passed": true, "actual": "ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4"}`)
- `weakest_etf_inspected`: **PASS** (`{"passed": true, "actual": 5}`)
- `dynamic_vs_fixed_evaluated`: **PASS** (`{"passed": true, "actual": "monthly_fixed"}`)
- `oos_excess_sharpe`: **PASS** (`{"passed": true, "actual": 0.27539066177048566, "threshold": "> 0.0"}`)
- `oos_excess_cagr_positive`: **PASS** (`{"passed": true, "actual": 0.023537891496618002, "threshold": "> 0.0 (beats BIL net)"}`)
- `oos_max_drawdown`: **PASS** (`{"passed": true, "actual": 0.2464720920730834, "threshold": "<= 0.25"}`)
- `cost_1_5x_delay2_robust`: **PASS** (`{"passed": true, "actual_cagr": 0.03900090495316988, "actual_excess_sharpe": 0.28464681882794657}`)
- `winner_withholding_top1`: **PASS** (`{"passed": true, "actual_excess_sharpe": 0.1910549506520704}`)

## Weakest Risky ETFs (Mandatory Inspection)

- `oos` -> `EWJ` | Net contrib: `-4.01 pp` | Chart: `weakest_oos.png`
- `2012_2019_pre_covid` -> `EWJ` | Net contrib: `-3.82 pp` | Chart: `weakest_2012_2019_pre_covid.png`
- `2020_2021_covid` -> `EMB` | Net contrib: `-5.16 pp` | Chart: `weakest_2020_2021_covid.png`
- `2022_rate_shock` -> `INDA` | Net contrib: `-2.66 pp` | Chart: `weakest_2022_rate_shock.png`
- `2023_2026_high_rates` -> `SLV` | Net contrib: `-2.59 pp` | Chart: `weakest_2023_2026_high_rates.png`
