#!/usr/bin/env python3
"""Rank under-visited Roblox games by breakout likelihood.

Input : /input/<id>.in   -- one JSON snapshot of game records
Output: /output/<id>.out -- {"ranked": [up to 10 game ids]}

Directories can be overridden with MAKEFUN_INPUT_DIR /
MAKEFUN_OUTPUT_DIR, and case ids may be given on the command line.
With no arguments every ``*.in`` file in the input directory is
answered.

Idea
----
A game "breaks out" when a title still below 25,000 lifetime visits
collects enough visits in the next 30 days to reach 100,000.  So
for every eligible game this program forecasts the visits it will
collect over that horizon and ranks games by

    forecast / visits_still_needed

keeping only ratios that clear a threshold calibrated to the week
as a whole.  The list is cut at the threshold instead of being
padded to ten, because picks beyond the real breakout count only
inflate the scoring denominator.

Forecast ingredients (constants fitted on the kit's twelve public
practice snapshots):

* Level -- after despiking, the median of the last three non-zero
  days inside the final week.  Despiking walks left to right and
  replaces any day more than 3.2x the median of its +-6-day
  neighbours (judged on the series cleaned so far) with that
  median, so a multi-day burst is pulled down as a whole rather
  than only at its peak.
* Growth -- log-linear trend of daily visits, weighted 0.6 toward
  the last week and 0.4 toward the full fortnight, then shrunk
  toward zero when the history is short.
* Staying power -- favorites-per-visit share and average session
  length are the snapshot's noisy hints for how long growth
  persists; they set how fast the daily growth factor decays back
  toward 1 over the 30-day projection.
* Launches -- games at most 4 days old get a small growth floor
  only while still rising (and none while falling); games with at
  most 2 days of history have their forecast halved.
* Fading bursts -- if the raw series peaked far above the cleaned
  level during the last week and the final day has already fallen
  well below that peak, the forecast is cut to 30%: the despiked
  plateau flatters a spike that is on its way down.

Week calibration
----------------
Platform drift -- the log trend of the established (>= 25,000
visit) games' combined daily visits -- moves the pick threshold:
viral weeks lower the bar, quiet weeks raise it.  When drift
falls below -0.008 the bar jumps to 2.0, which no practice
candidate reaches, so a week in which nothing breaks out is
answered with an empty list, the only answer that scores there.

Standard library only, deterministic, no network, no clock.
"""

import json
import math
import os
import sys

# --- competition constants -------------------------------------------
ELIGIBILITY_CEILING = 25_000   # only games below this may be named
BREAKOUT_TARGET = 100_000      # lifetime visits that count as breakout
HORIZON = 30                   # days after the snapshot that are graded
MAX_PICKS = 10

# --- fitted model constants ------------------------------------------
SPIKE_RATIO = 3.2      # day / neighbour-median above this is a spike
SPIKE_WINDOW = 6       # neighbours considered on either side
RECENT_WEIGHT = 0.6    # last-week trend vs full-fortnight trend
TREND_SHRINK = 3.0     # shrinkage of growth for short histories
STAY_BASE = 0.35       # staying power = base + fav term + session term
STAY_FAV_WEIGHT = 0.20
STAY_SESSION_WEIGHT = 0.30
FAV_REFERENCE = 0.08   # favorites/visit saturating its term
SESSION_REFERENCE = 20.0  # session minutes saturating its term
DECAY_FLOOR = 0.90     # daily growth-factor decay at zero staying power
FACTOR_MIN = 0.85      # clamp for the daily growth factor
FACTOR_MAX = 1.20
YOUNG_AGE = 4          # launches this young get launch treatment
YOUNG_GROWTH_FLOOR = 0.03
INFANT_AGE = 2         # at most this old: forecast is discounted
INFANT_DISCOUNT = 0.5
BAR_AT_ZERO_DRIFT = 0.85
BAR_PER_DRIFT = 8.0
DEAD_WEEK_DRIFT = -0.008
DEAD_WEEK_BAR = 2.0
FADE_PEAK_RATIO = 3.0  # recent raw peak this far above level = burst
FADE_LAST_SHARE = 0.7  # final day below this share of peak = fading
FADE_MULTIPLIER = 0.3


def middle(values):
    """Median of a list of numbers (0.0 when empty)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    half = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[half])
    return (ordered[half - 1] + ordered[half]) / 2.0


def log_slope(series):
    """Least-squares slope of log visits over the positive days."""
    points = [(day, math.log(v)) for day, v in enumerate(series) if v > 0]
    if len(points) < 3:
        return 0.0
    mean_day = sum(p[0] for p in points) / len(points)
    mean_log = sum(p[1] for p in points) / len(points)
    spread = sum((p[0] - mean_day) ** 2 for p in points)
    if spread == 0:
        return 0.0
    return sum((p[0] - mean_day) * (p[1] - mean_log)
               for p in points) / spread


def despike(daily):
    """Suppress bursts sequentially, left to right.

    Each day is compared against the median of its neighbours in
    the series as cleaned so far.  Because earlier burst days have
    already been pulled down, later days of the same burst are
    judged against suppressed neighbours and come down too.
    """
    cleaned = list(daily)
    count = len(cleaned)
    for i in range(count):
        lo = max(0, i - SPIKE_WINDOW)
        hi = min(count, i + SPIKE_WINDOW + 1)
        neighbours = [cleaned[j] for j in range(lo, hi)
                      if j != i and cleaned[j] > 0]
        if not neighbours:
            continue
        typical = middle(neighbours)
        if typical > 0 and cleaned[i] > SPIKE_RATIO * typical:
            cleaned[i] = typical
    return cleaned


def staying_power(game):
    """How long growth should persist, in [0.2, 1.0]."""
    visits = game.get("visits") or 0
    fav_share = (game.get("favorites") or 0) / visits if visits else 0.0
    session = game.get("avg_session_min") or 0.0
    stay = (STAY_BASE
            + STAY_FAV_WEIGHT * min(fav_share / FAV_REFERENCE, 1.0)
            + STAY_SESSION_WEIGHT * min(session / SESSION_REFERENCE, 1.0))
    return min(max(stay, 0.2), 1.0)


def project_forward(game):
    """Forecast visits collected over the 30 days after the snapshot."""
    daily = game.get("daily_visits") or []
    cleaned = despike(daily)
    active = [v for v in cleaned if v > 0]
    recent_active = [v for v in cleaned[-7:] if v > 0]
    level = middle(recent_active[-3:]) if recent_active else 0.0
    if level <= 0:
        return 0.0

    stay = staying_power(game)
    growth = (RECENT_WEIGHT * log_slope(cleaned[-7:])
              + (1.0 - RECENT_WEIGHT) * log_slope(cleaned))
    growth *= len(active) / (len(active) + TREND_SHRINK)

    age = game.get("days_since_release") or 1
    if age <= YOUNG_AGE:
        still_rising = (len(active) >= 6
                        and middle(active[-3:]) > middle(active[-6:-3]))
        growth = max(growth, YOUNG_GROWTH_FLOOR * stay) if still_rising \
            else min(growth, 0.0)

    decay = DECAY_FLOOR + (1.0 - DECAY_FLOOR) * stay
    daily_factor = min(max(math.exp(growth) * decay, FACTOR_MIN), FACTOR_MAX)

    # Sum the decaying growth factor over the horizon, capped so a
    # runaway trend cannot produce an absurd multiplier.
    multiplier = 0.0
    term = 1.0
    for _ in range(HORIZON):
        term *= daily_factor
        multiplier += term
        if multiplier >= 300.0:
            multiplier = 300.0
            break

    forward = level * multiplier
    if age <= INFANT_AGE:
        forward *= INFANT_DISCOUNT

    # Burst already fading: raw peak far above the cleaned level in
    # the last week, final day well below that peak.
    if len(daily) >= 7:
        peak = max(daily[-7:])
        if peak > FADE_PEAK_RATIO * level and daily[-1] < FADE_LAST_SHARE * peak:
            forward *= FADE_MULTIPLIER
    return forward


def platform_drift(games):
    """Log trend of established games' combined daily visits.

    Only days actually present are used -- the brief's example has
    7 daily counts where hidden snapshots have 14, and padding the
    missing days with zeros would fake a platform crash.
    """
    ndays = max((len(g.get("daily_visits") or []) for g in games), default=0)
    if ndays < 3:
        return 0.0
    totals = [0.0] * ndays
    for game in games:
        if (game.get("visits") or 0) >= ELIGIBILITY_CEILING:
            for day, visits in enumerate(game.get("daily_visits") or []):
                totals[day] += visits
    return log_slope(totals)


def shortlist(snapshot):
    """Ranked game ids, likeliest breakout first, at most ten."""
    games = snapshot.get("games") or []
    drift = platform_drift(games)
    bar = BAR_AT_ZERO_DRIFT - BAR_PER_DRIFT * drift
    if drift < DEAD_WEEK_DRIFT:
        bar = max(bar, DEAD_WEEK_BAR)

    ratios = []
    for game in games:
        visits = game.get("visits") or 0
        if visits >= ELIGIBILITY_CEILING:
            continue
        needed = BREAKOUT_TARGET - visits
        if needed <= 0:
            continue
        ratios.append((project_forward(game) / needed, str(game["id"])))
    # Highest ratio first; game id breaks exact ties so the output
    # is byte-identical between runs regardless of input ordering.
    ratios.sort(key=lambda item: (-item[0], item[1]))
    # Cut at the bar rather than padding to MAX_PICKS: surplus picks
    # only enlarge the score denominator.
    return [gid for ratio, gid in ratios[:MAX_PICKS] if ratio >= bar]


def discover_cases(in_dir, argv):
    cases = []
    for arg in argv[1:]:
        cases.append(os.path.basename(arg)[:-3] if arg.endswith(".in") else arg)
    if not cases:
        try:
            names = sorted(os.listdir(in_dir))
        except OSError:
            names = []
        cases = [name[:-3] for name in names if name.endswith(".in")]
    return cases


def main(argv):
    in_dir = os.environ.get("MAKEFUN_INPUT_DIR", "/input")
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    for case in discover_cases(in_dir, argv):
        with open(os.path.join(in_dir, case + ".in"),
                  "r", encoding="utf-8-sig") as handle:
            snapshot = json.load(handle)
        with open(os.path.join(out_dir, case + ".out"),
                  "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"ranked": shortlist(snapshot)}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
