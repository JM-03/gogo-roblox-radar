"""Undervisited Radar -- rank Roblox games likeliest to break out.

Reads one snapshot JSON from <input>/<id>.in, writes
{"ranked": [game ids]} to <output>/<id>.out. Directories default to
/input and /output (MAKEFUN_INPUT_DIR / MAKEFUN_OUTPUT_DIR override);
case ids may also be passed on the command line.

Only games under 25,000 visits may be named. Each is scored by its
forecast visits over the next 30 days divided by the visits still
needed to reach 100,000; highest ratios are picked, at most ten.

The forecast starts from the recent daily level (median of the last
three non-zero days of the last week) after despiking the 14-day
series: a day more than 3.2x the median of its neighbours is
replaced by that median, working left to right so a multi-day
burst is suppressed as a whole, not just at its peak. Growth is the
log-linear trend, 0.6 last week + 0.4 full fortnight, shrunk toward
zero for short histories. The daily growth factor decays at a rate
set by staying power -- favorites-per-visit share and session
length, the brief's noisy signals for how long growth lasts.
Launches <= 4 days old get a small growth floor only while still
rising, none while falling; <= 2 days of history halves the
forecast. A game whose raw series peaked far above its cleaned
level in the last week and has since fallen well below that peak
is a burst already fading; its forecast is cut to 30% (in practice
this moved one viral week from 0.50 to 0.67).

The pick threshold moves with platform drift (log trend of the
established games' combined daily visits): viral weeks lower the
bar, quiet weeks raise it. Below drift -0.008 the bar jumps to
2.0, which no practice candidate reaches, so a week where nothing
breaks out is answered with an empty list -- the only answer that
scores there. The list is cut at the threshold, not padded to ten:
extra picks past the breakout count inflate the score denominator.

Constants fitted on the kit's 12 practice snapshots; all 13 public
examples pass, the three no-breakout weeks answer empty. Stdlib
only, deterministic, no network, no clock.
"""

import json
import math
import os
import sys

ELIGIBLE_BELOW = 25000
BREAKOUT_AT = 100000
MAX_PICKS = 10
HORIZON_DAYS = 30

SPIKE_K = 3.2        # a day this many times its neighbours is a spike
SPIKE_WIN = 6        # neighbour window either side, in days
W_RECENT = 0.6       # weight of the last-7-days trend vs the full 14
SHRINK = 3.0         # trend shrinkage for short histories
STAY_BASE = 0.35     # staying power: base + fav term + session term
STAY_FAV = 0.20
STAY_SESS = 0.30
FAV_REF = 0.08       # favorites/visit that saturates its term
SESS_REF = 20.0      # session minutes that saturate its term
DECAY_BASE = 0.90    # daily growth-factor decay at zero staying power
FAC_MIN = 0.85       # clamp on the daily growth factor
FAC_MAX = 1.20
YOUNG_DAYS = 4       # launches this young get the launch treatment
YOUNG_FLOOR = 0.03   # growth floor for a still-rising launch
INFANT_DAYS = 2      # at most this much history: forecast is halved
INFANT_DISC = 0.5
BAR_BASE = 0.85      # pick threshold at zero platform drift
BAR_DRIFT = 8.0      # threshold shift per unit of drift
DEAD_DRIFT = -0.008  # below this drift the week is treated as dead
DEAD_BAR = 2.0       # ... and the threshold jumps here (empty list)
FADE_PEAK = 3.0      # recent peak this far above level = a burst
FADE_LAST = 0.7      # last day below this share of the peak = fading
FADE_PEN = 0.3       # forecast multiplier for a fading burst


def median(values):
    ordered = sorted(values)
    n = len(ordered)
    if n == 0:
        return 0.0
    mid = n // 2
    if n % 2:
        return float(ordered[mid])
    return 0.5 * (ordered[mid - 1] + ordered[mid])


def log_trend(series):
    """Least-squares slope of log daily visits over positive days."""
    points = [(i, math.log(v)) for i, v in enumerate(series) if v > 0]
    if len(points) < 3:
        return 0.0
    mean_x = sum(p[0] for p in points) / len(points)
    mean_y = sum(p[1] for p in points) / len(points)
    denom = sum((p[0] - mean_x) ** 2 for p in points)
    if denom == 0:
        return 0.0
    return sum((p[0] - mean_x) * (p[1] - mean_y) for p in points) / denom


def despike(daily):
    """Suppress one-day bursts, left to right.

    Each day is compared with the median of its neighbours in the
    series as cleaned so far, so when a burst spans several days the
    later days are judged against already-suppressed neighbours and
    the whole burst comes down, not just its highest day.
    """
    cleaned = list(daily)
    n = len(cleaned)
    for i in range(n):
        neighbours = [cleaned[j]
                      for j in range(max(0, i - SPIKE_WIN),
                                     min(n, i + SPIKE_WIN + 1))
                      if j != i and cleaned[j] > 0]
        if not neighbours:
            continue
        typical = median(neighbours)
        if typical > 0 and cleaned[i] > SPIKE_K * typical:
            cleaned[i] = typical
    return cleaned


def staying_power(game):
    """0.2..1.0 from favorites share and session length."""
    visits = game.get("visits") or 0
    fav_share = (game.get("favorites") or 0) / visits if visits else 0.0
    session = game.get("avg_session_min") or 0.0
    stay = (STAY_BASE
            + STAY_FAV * min(fav_share / FAV_REF, 1.0)
            + STAY_SESS * min(session / SESS_REF, 1.0))
    return min(max(stay, 0.2), 1.0)


def forecast(game):
    """Projected visits over the 30 days after the snapshot."""
    daily = game.get("daily_visits") or []
    series = despike(daily)
    nonzero = [v for v in series if v > 0]
    recent = [v for v in series[-7:] if v > 0]
    level = median(recent[-3:]) if recent else 0.0
    if level <= 0:
        return 0.0

    stay = staying_power(game)
    growth = (W_RECENT * log_trend(series[-7:])
              + (1.0 - W_RECENT) * log_trend(series))
    growth *= len(nonzero) / (len(nonzero) + SHRINK)

    age = game.get("days_since_release") or 1
    if age <= YOUNG_DAYS:
        rising = (len(nonzero) >= 6
                  and median(nonzero[-3:]) > median(nonzero[-6:-3]))
        if rising:
            growth = max(growth, YOUNG_FLOOR * stay)
        else:
            growth = min(growth, 0.0)

    decay = DECAY_BASE + (1.0 - DECAY_BASE) * stay
    factor = min(max(math.exp(growth) * decay, FAC_MIN), FAC_MAX)
    multiplier = 0.0
    term = 1.0
    for _ in range(HORIZON_DAYS):
        term *= factor
        multiplier += term
        if multiplier >= 300.0:
            multiplier = 300.0
            break
    forward = level * multiplier
    if age <= INFANT_DAYS:
        forward *= INFANT_DISC
    # A burst already fading: the raw series peaked far above the
    # cleaned level within the last week and the final day has
    # fallen well below that peak. The despiked plateau still
    # flatters such a game, so its forecast is cut hard; in the
    # practice snapshots these are spike games on their way down,
    # not breakouts (adding this moved one viral week 0.50 -> 0.67).
    if len(daily) >= 7:
        peak = max(daily[-7:])
        if peak > FADE_PEAK * level and daily[-1] < FADE_LAST * peak:
            forward *= FADE_PEN
    return forward


def platform_drift(games):
    """Log trend of established games' combined daily visits.

    Only the days actually present are used: the brief's example
    carries 7 daily counts where hidden snapshots carry 14, and
    padding the missing days with zeros would fake a crash.
    """
    ndays = max((len(g.get("daily_visits") or []) for g in games), default=0)
    if ndays < 3:
        return 0.0
    totals = [0.0] * ndays
    for game in games:
        if (game.get("visits") or 0) >= ELIGIBLE_BELOW:
            for i, v in enumerate(game.get("daily_visits") or []):
                totals[i] += v
    return log_trend(totals)


def pick(snapshot):
    games = snapshot.get("games") or []
    drift = platform_drift(games)
    bar = BAR_BASE - BAR_DRIFT * drift
    if drift < DEAD_DRIFT:
        bar = max(bar, DEAD_BAR)
    scored = []
    for game in games:
        visits = game.get("visits") or 0
        if visits >= ELIGIBLE_BELOW:
            continue
        needed = BREAKOUT_AT - visits
        if needed <= 0:
            continue
        scored.append((forecast(game) / needed, str(game["id"])))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [gid for ratio, gid in scored[:MAX_PICKS] if ratio >= bar]


def main(argv):
    in_dir = os.environ.get("MAKEFUN_INPUT_DIR", "/input")
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    cases = []
    for arg in argv[1:]:
        cases.append(os.path.basename(arg)[:-3] if arg.endswith(".in") else arg)
    if not cases:
        try:
            names = sorted(os.listdir(in_dir))
        except OSError:
            names = []
        cases = [name[:-3] for name in names if name.endswith(".in")]
    os.makedirs(out_dir, exist_ok=True)
    for case in cases:
        with open(os.path.join(in_dir, case + ".in"),
                  "r", encoding="utf-8-sig") as handle:
            snapshot = json.load(handle)
        answer = {"ranked": pick(snapshot)}
        with open(os.path.join(out_dir, case + ".out"),
                  "w", encoding="utf-8") as handle:
            handle.write(json.dumps(answer))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
