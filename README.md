[![make.fun](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![rank](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/JM-03/gogo-roblox-radar/rank.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![reward](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/JM-03/gogo-roblox-radar/reward.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)

# Undervisited Radar — Roblox Breakout Forecaster

`main.py` (Python 3.13, stdlib only) reads one Roblox snapshot from
`/input/<id>.in` and writes a ranked shortlist of the games under 25,000
visits most likely to pass 100,000 visits within the next 30 days to
`/output/<id>.out`. Entry for the
[Undervisited Radar](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
bounty on make.fun.

## Model

For each eligible game, project its 30-day forward visits from its
14-day trajectory, then rank by projected total over the visits still
needed to reach 100,000:

- **Level**: median of the last 3 non-zero daily counts, after
  spike-cleaning (a day over 4x the median of its neighbours is
  replaced by that median — one-day spikes fade within days).
- **Growth**: recency-weighted log slope (0.7 last-7-days + 0.3
  last-14-days), shrunk toward 0 when few non-zero days exist.
- **Staying power**: favorites/visits share and session length slow
  the decay of growth (delta = 0.90 + 0.10 * stay).
- **Forward multiplier**: sum of daily growth factors over 30 days.
- **New launches** (≤ 5 days) get a small growth floor only while
  still rising; a falling launch gets none. Games with ≤ 2 days of
  history are halved (launch spikes fizzle most of the time).
- **Week calibration**: the pick threshold on projected/needed falls
  when the whole platform drifts up (viral week) and rises when it
  drifts down; below a drift of −0.008 the bar jumps to 2.0, so a
  week where nothing breaks out yields an empty list (which scores
  1 there).

## Practice results (official checker, bar 0.4)

| example | kind | score |
| ------- | ---- | ----- |
| ex1 | brief example | 1.0000 (bar 1) |
| p01–p03 | quiet | 0.6131 / 0.6131 / 0.7654 |
| p04–p06 | normal | 0.5087 / 0.6367 / 0.4791 |
| p07–p09 | viral | 0.4899 / 0.8669 / 0.6253 |
| p10–p12 | no-breakout | 1.0000 / 1.0000 / 1.0000 |

**12/12 practice snapshots pass at bar 0.4** (9 of them at 0.6 or
above). Runtime ~50 ms per snapshot (limit 2,000 ms); output is
byte-identical across runs.

## Run locally

```sh
MAKEFUN_INPUT_DIR=examples/input MAKEFUN_OUTPUT_DIR=out python3 main.py p01
```
