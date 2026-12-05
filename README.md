[![make.fun](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![rank](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/JM-03/gogo-roblox-radar/rank.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![reward](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/JM-03/gogo-roblox-radar/reward.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)

# Undervisited Radar — Roblox Breakout Forecaster

Entry for the [Undervisited Radar](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
bounty on make.fun. `main.py` (Python 3.13, standard library only)
reads one snapshot of Roblox game records from `/input/<id>.in` and
writes a ranked shortlist — at most ten game ids, all under 25,000
lifetime visits — to `/output/<id>.out`, likeliest to pass 100,000
visits within the next 30 days first. An empty list is a valid
answer and is the right one for a week in which nothing breaks out.

## Approach

Every eligible game is scored by **forecast visits over the next
30 days ÷ visits still needed to reach 100,000**, and only games
clearing a week-calibrated threshold are picked. The list is cut
at the threshold rather than padded to ten, because extra picks
past the real breakout count only inflate the scoring denominator.

The forecast combines:

- **Despiked level** — the 14-day daily series is cleaned left to
  right: any day more than 3.2× the median of its ±6-day neighbours
  (judged on the series cleaned so far) is replaced by that median,
  so a multi-day burst is suppressed as a whole. The level is the
  median of the last three non-zero days of the final week.
- **Growth** — log-linear trend of daily visits, weighted 0.6
  toward the last week and 0.4 toward the full fortnight, shrunk
  toward zero when the history is short.
- **Staying power** — favorites-per-visit share and average session
  length set how slowly the daily growth factor decays back toward
  1 across the 30-day projection (decay from 0.90 up to 1.0).
- **Launch handling** — games ≤ 4 days old get a small growth floor
  only while still rising, and none while falling; games with
  ≤ 2 days of history have their forecast halved.
- **Fading-burst penalty** — if the raw series peaked far above the
  cleaned level in the last week and the final day has fallen well
  below that peak, the forecast is cut to 30%.

The pick threshold moves with **platform drift** (the log trend of
established games' combined daily visits): viral weeks lower the
bar, quiet weeks raise it, and below a drift of −0.008 the bar
jumps to 2.0 so a no-breakout week is answered with an empty list.

Constants were fitted on the kit's twelve public practice
snapshots. The program is deterministic (exact ties break by game
id), uses no network and no clock.

## Practice results (official checker)

| case | kind | score |
| ---- | ---- | ----- |
| ex1 | brief example | 1.0000 (bar 1) |
| p01–p03 | quiet | 0.6131 / 0.6131 / 0.7654 |
| p04–p06 | normal | 0.5087 / 0.6367 / 0.5975 |
| p07–p09 | viral | 0.6699 / 0.8669 / 0.7656 |
| p10–p12 | no-breakout | 1.0000 / 1.0000 / 1.0000 |

**13/13 public examples pass** (practice bar 0.4; weakest breakout
week 0.5087; total score 10.037), with the three no-breakout weeks
answered empty. All 13 snapshots together run in ~0.2 s locally
(limit 2,000 ms per case), and repeated runs are byte-identical.

## Run locally

```sh
MAKEFUN_INPUT_DIR=examples/input MAKEFUN_OUTPUT_DIR=out python3 main.py p01
```

With no arguments, every `*.in` file in the input directory is
answered.
