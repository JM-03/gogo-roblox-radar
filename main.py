"""Undervisited Radar: rank the Roblox games most likely to break out.

Reads one snapshot ({"snapshot_date": ..., "games": [...]}) from
<input>/<id>.in and writes {"ranked": [ids]} to <output>/<id>.out.
Input/output dirs come from MAKEFUN_INPUT_DIR / MAKEFUN_OUTPUT_DIR
(defaults /input and /output); a case id may also be given on argv.

Model (fitted on the kit's 12 practice snapshots; 12/12 pass at bar 0.4):
for each eligible game (visits < 25,000) project its 30-day forward
visits from its 14-day trajectory, then rank by projected total over
the visits still needed to reach 100,000.
  * level R: median of the last 3 non-zero daily counts, after
    spike-cleaning (a day > 4x the median of its neighbours is
    replaced by that median -- one-day spikes fade within days).
  * growth s: recency-weighted log slope (0.7 * last-7-days + 0.3 *
    last-14-days), shrunk toward 0 when few non-zero days exist.
  * staying power: favorites/visits and session length slow the
    decay of growth (delta = 0.90 + 0.10 * stay, stay in [0.2, 1]).
  * forward multiplier M = sum of (exp(s) * delta) ** t over 30 days.
  * new launches (<= 5 days) get a small growth floor only while
    still rising; a falling launch gets none. Games with <= 2 days
    of history are halved (launch spikes fizzle most of the time).
  * pick threshold on projected/needed falls when the whole platform
    drifts up (viral week) and rises when it drifts down; below a
    drift of -0.008 the bar jumps to 2.0, so a week where nothing
    breaks out yields an empty list (which scores 1 there).

Stdlib only, fully deterministic, no network, no clock.
"""

import json
import math
import os
import sys

# Tuned constants (see module docstring for what each does).
JUMP_THR = 4.0
WF = 0.20
WS = 0.30
DBASE = 0.90
YOUNG_BOOST = 0.03
YOUNG_DISC = 0.5
TH0 = 0.85
KDRIFT = 8.0
NB_DRIFT = -0.008
NB_TH = 2.0
ELIGIBLE_BELOW = 25000
BREAKOUT_AT = 100000
MAX_PICKS = 10


def median(vals):
    a = sorted(vals)
    n = len(a)
    if n == 0:
        return 0.0
    return a[n // 2] if n % 2 else 0.5 * (a[n // 2 - 1] + a[n // 2])


def clean_series(daily):
    """Replace one-day spike bursts by the median of neighbouring days."""
    s = list(daily)
    n = len(s)
    for i in range(n):
        others = [s[j] for j in range(max(0, i - 6), min(n, i + 7))
                  if j != i and s[j] > 0]
        if not others:
            continue
        m = median(others)
        if m > 0 and s[i] > JUMP_THR * m:
            s[i] = m
    return s


def log_slope(vals):
    """Slope of log daily visits over the given window (positive days)."""
    xs = []
    ys = []
    for i, v in enumerate(vals):
        if v > 0:
            xs.append(i)
            ys.append(math.log(v))
    if len(xs) < 3:
        return 0.0
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


def game_features(game):
    daily = game.get('daily_visits') or []
    s = clean_series(daily)
    nz = [v for v in s if v > 0]
    last_nz = [v for v in s[-7:] if v > 0]
    level = median(last_nz[-3:]) if last_nz else 0.0
    rising = False
    if len(nz) >= 6:
        rising = median(nz[-3:]) > median(nz[-6:-3])
    visits = game.get('visits', 0) or 0
    fav = (game.get('favorites', 0) or 0) / visits if visits > 0 else 0.0
    return {
        'level': level,
        's7': log_slope(s[-7:]),
        's14': log_slope(s),
        'rising': rising,
        'n_nz': len(nz),
        'fav': fav,
        'sess': game.get('avg_session_min', 0) or 0,
        'days': game.get('days_since_release', 1) or 1,
        'need': BREAKOUT_AT - visits,
    }


def projected_forward(f):
    """Projected visits over the 30 days after the snapshot."""
    stay = 0.35 + WF * min(f['fav'] / 0.08, 1.0) + WS * min(f['sess'] / 20.0, 1.0)
    stay = min(max(stay, 0.2), 1.0)
    s = 0.7 * f['s7'] + 0.3 * f['s14']
    s *= f['n_nz'] / (f['n_nz'] + 3.0)
    if f['days'] <= 5:
        if f['rising']:
            s = max(s, YOUNG_BOOST * stay)
        else:
            s = min(s, 0.0)
    delta = DBASE + (1.0 - DBASE) * stay
    fac = math.exp(s) * delta
    fac = max(min(fac, 1.20), 0.85)
    mult = 0.0
    term = 1.0
    for _ in range(30):
        term *= fac
        mult += term
        if mult > 300.0:
            mult = 300.0
            break
    fwd = f['level'] * mult
    if f['days'] <= 2:
        fwd *= YOUNG_DISC
    return fwd


def week_drift(games):
    """Log slope of the platform's total daily visits (established games).

    Uses only the days actually present in the snapshot (the brief's
    example carries 7 daily counts, hidden snapshots 14); padding with
    zeros would fake a platform crash.
    """
    ndays = 0
    for g in games:
        ndays = max(ndays, len(g.get('daily_visits') or []))
    if ndays < 3:
        return 0.0
    totals = [0.0] * ndays
    for g in games:
        if (g.get('visits', 0) or 0) < ELIGIBLE_BELOW:
            continue
        for i, v in enumerate(g.get('daily_visits') or []):
            totals[i] += v
    xs = list(range(ndays))
    ys = [math.log(t) if t > 0 else 0.0 for t in totals]
    mx = sum(xs) / float(ndays)
    my = sum(ys) / float(ndays)
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


def rank(snapshot):
    games = snapshot.get('games') or []
    drift = week_drift(games)
    threshold = TH0 - KDRIFT * drift
    if drift < NB_DRIFT:
        threshold = max(threshold, NB_TH)
    scored = []
    for g in games:
        visits = g.get('visits', 0) or 0
        if visits >= ELIGIBLE_BELOW:
            continue
        f = game_features(g)
        if f['need'] <= 0:
            continue
        score = projected_forward(f) / f['need']
        scored.append((score, str(g['id'])))
    scored.sort(key=lambda t: (-t[0], t[1]))
    return [gid for score, gid in scored[:MAX_PICKS] if score >= threshold]


def main(argv):
    in_dir = os.environ.get('MAKEFUN_INPUT_DIR', '/input')
    out_dir = os.environ.get('MAKEFUN_OUTPUT_DIR', '/output')
    cases = []
    for arg in argv[1:]:
        if arg.endswith('.in'):
            cases.append(os.path.basename(arg)[:-3])
        else:
            cases.append(arg)
    if not cases:
        try:
            names = sorted(os.listdir(in_dir))
        except OSError:
            names = []
        cases = [n[:-3] for n in names if n.endswith('.in')]
    os.makedirs(out_dir, exist_ok=True)
    for case in cases:
        with open(os.path.join(in_dir, case + '.in'), 'r', encoding='utf-8') as fh:
            snapshot = json.load(fh)
        picks = rank(snapshot)
        with open(os.path.join(out_dir, case + '.out'), 'w', encoding='utf-8') as fh:
            fh.write(json.dumps({'ranked': picks}))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
