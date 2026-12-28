"""Standalone independent A adjudicator (Python 3.9 + numpy). No training or repo imports."""

import argparse
import csv
import io
from collections import Counter, defaultdict
from datetime import date
import gzip
import hashlib
from itertools import combinations
import json
import math
from pathlib import Path

import numpy as np

FAMILY, SEED, DRAWS = 7, 20261228, 4000
SEASONS = tuple(range(2022, 2027))
STATS = ("PTS", "REB", "AST", "FG3M")


def nll(p, hit):
    if not isinstance(p, (float, int)) or not math.isfinite(p) or not 0 <= p <= 1:
        raise ValueError("invalid probability")
    return -math.log(max(1e-6, min(1 - 1e-6, p if hit else 1 - p)))


def ci(rows, family=FAMILY, draws=DRAWS):
    """rows = [day total, denominator]; ratio of sums, resample whole days."""
    a = np.array(rows, dtype=float)
    if len(a) < 2 or np.any(a[:, 1] <= 0):
        raise ValueError("insufficient scorable days")
    rng = np.random.default_rng(SEED)
    ratios = []
    for start in range(0, draws, 128):
        batch = a[rng.integers(0, len(a), (min(128, draws - start), len(a)))].sum(1)
        ratios.extend(batch[:, 0] / batch[:, 1])
    return (a[:, 0].sum() / a[:, 1].sum(), *np.percentile(ratios, [2.5 / family, 100 - 2.5 / family]))


def verdict(rows):
    by_year = {}
    for year in SEASONS:
        obs = [v for (y, d), v in sorted(rows.items()) if y == year]
        if not obs:
            raise ValueError("missing scorable season")
        by_year[year] = sum(r[0] for r in obs) / sum(r[1] for r in obs)
    mean, lo, hi = ci([v for _, v in sorted(rows.items())])
    return dict(
        delta=mean,
        ci=[lo, hi],
        seasons=by_year,
        days=len(rows),
        n=sum(n for s, n in rows.values()),
        passed=bool(lo > 0 and sum(v > 0 for v in by_year.values()) >= 4),
    )


def summarize(path, expected):
    days = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))
    coverage = Counter()
    seen = set()

    def record(metric, value):
        group = days[metric][year, day]
        group[0] += value
        group[1] += 1

    with gzip.open(path, "rt") as f:
        for line in f:
            row = json.loads(line)
            game, day, year = row["game"], row["day"], row["year"]
            if game in seen or expected.get(game) != [day, year] or year not in SEASONS:
                raise ValueError("game identity or duplicate")
            date.fromisoformat(day)
            seen.add(game)
            audit = row["audit"]
            if not all(type(n) is int and n >= 0 for n in audit.values()):
                raise ValueError("invalid feature coverage")
            coverage["outside_band"] += row["outside"]
            coverage.update({"feature/" + k: v for k, v in audit.items()})
            legs = {}
            entities = set()
            history = {}
            for pid, stat, k, p, band, risk, state, team, l10 in row["legs"]:
                key = (pid, stat, k)
                if (
                    (pid, stat) in entities
                    or type(pid) is not int
                    or type(k) is not int
                    or k <= 0
                    or stat not in STATS
                    or not 0.65 <= p <= 0.88
                    or not 0 <= l10 <= 1
                    or state not in ("H", "M", "V", "U")
                    or not isinstance(team, int)
                ):
                    raise ValueError("invalid player milestone")
                entities.add((pid, stat))
                legs[key] = (p, state)
                history[key] = l10
                for arm, q in [("band", band), ("risk", risk)]:
                    gain = nll(p, state == "H") - nll(q, state == "H")
                    coverage["changed/" + arm] += abs(q - p) > 1e-10
                    if state in ("H", "M"):
                        record(arm, gain)
                coverage["leg/" + state] += 1
            if (
                type(row["outside"]) is not int
                or row["outside"] < 0
                or len(entities) + row["outside"] != 4 * audit.get("eligible", 0)
            ):
                raise ValueError("more milestones than eligible players")
            ordered = sorted(legs, key=lambda k: (abs(legs[k][0] - 0.765), k[0], STATS.index(k[1]), k[2]))
            representatives = {}
            for key in ordered:
                representatives.setdefault(key[0], key)
            pool = list(representatives.values())[:8]
            sizes = set()
            for size, ref, pick, independent, corr, selected in row["tickets"]:
                if size not in (2, 3, 4) or size in sizes or size != 3 and pick != ref:
                    raise ValueError("ticket kind")
                canonical = max(combinations(pool, size), key=lambda c: math.fsum(history[k] for k in c))
                if tuple(map(tuple, ref)) != canonical or any(tuple(k) not in pool for k in pick):
                    raise ValueError("inconsistent L10 reference or selection pool")
                sizes.add(size)
                psets, states = [], []
                for ids in (ref, pick):
                    if len(ids) != size or len({k[0] for k in ids}) != size:
                        raise ValueError("ticket identity")
                    ps, ys = zip(*(legs[tuple(k)] for k in ids))
                    psets.append(ps)
                    states.append("V" if "V" in ys else "U" if "U" in ys else str(min(ys.count("M"), 2)))
                a, b = psets
                if (
                    max(abs(v - w) for v, w in zip(sorted(a), sorted(b))) > 0.0100000001
                    or not -1e-12 <= math.prod(a) - math.prod(b) <= 0.0050000001
                ):
                    raise ValueError("unmatched difficulty")
                full = math.prod(a)
                one = full * sum((1 - p) / p for p in a)
                if not np.allclose(independent, [full, one, 1 - full - one], atol=1e-10, rtol=0):
                    raise ValueError("incorrect independent comparator")
                for probs in (corr, selected):
                    if len(probs) != 3 or not all(0 <= v <= 1 for v in probs) or abs(sum(probs) - 1) > 1e-8:
                        raise ValueError("joint probabilities")
                yr, yp = states
                coverage[f"ref{size}/" + yr] += 1
                if yr not in ("V", "U"):
                    for j, metric in enumerate(("all", "one")):
                        gain = nll(independent[j], yr == str(j)) - nll(corr[j], yr == str(j))
                        record("joint" if (size, j) == (3, 0) else f"{size}/{metric}", gain)
                if size == 3:
                    coverage["changed/joint"] += abs(independent[0] - corr[0]) > 1e-10
                    coverage["changed/selection"] += pick != ref
                    coverage["pick3/" + yp] += 1
                    # Whole-ticket void is a returned stake, zero issued-ticket wins.
                    # Worst-case unresolved reference wins / unresolved candidate loses.
                    if ref == pick:
                        gain = 0
                    else:
                        gain = int(yp == "0") - int(yr in ("0", "U"))
                    record("selected_hit", gain)
                    if yr not in ("V", "U") and yp not in ("V", "U"):
                        record("selection", nll(corr[0], yr == "0") - nll(selected[0], yp == "0"))
            if sizes != {s for s in (2, 3, 4) if len({k[0] for k in legs}) >= s}:
                raise ValueError("missing ticket size")
    if seen != set(expected):
        raise ValueError("missing scheduled games")
    result = {arm: verdict(days[arm]) for arm in ("band", "risk", "joint", "selection")}
    result["selection"]["hit_gate"] = verdict(days["selected_hit"])
    result["selection"]["passed"] &= result["selection"]["hit_gate"]["passed"]
    for arm, r in result.items():
        r["passed"] = r["passed"] and coverage["changed/" + arm] > 0
    if coverage["leg/U"] > 0.1 * sum(coverage["leg/" + k] for k in "HMVU"):
        for r in result.values():
            r["passed"] = False
        coverage["unresolved_limit_exceeded"] = 1
    return dict(
        experiment="EXP-20261228-04",
        games=len(seen),
        coverage=dict(coverage),
        arms=result,
        secondary={k: ci([v for _, v in sorted(obs.items())]) for k, obs in days.items() if k not in result},
    )


def published_reference(path, expected, counts):
    """Published -47 all-range control. Only its predeclared integer lines can be compared exactly."""
    rows = defaultdict(dict)
    totals = Counter()
    seen = set()
    with gzip.open(path, "rt") as f:
        for r in csv.DictReader(f):
            year, g, pid, s = int(r["season"]), r["game_id"], int(r["player_id"]), r["stat"]
            key = (g, pid, s)
            if key in seen or year not in counts or s not in STATS or expected.get(g) != [r["date"], year]:
                raise ValueError("published -47 identity mismatch")
            seen.add(key)
            totals[year, s] += 1
            lines = {}
            for j in range(3):
                k, p = int(r[f"l{j}"]), float(r[f"p{j}_avg"])
                if (
                    not 1 <= k <= (90, 40, 32, 18)[STATS.index(s)]
                    or not 0 <= p <= 1
                    or (k in lines and lines[k] != p)
                ):
                    raise ValueError("invalid published -47 milestone")
                lines[k] = p
            band = [(k, p) for k, p in lines.items() if 0.65 <= p <= 0.88]
            if band:
                rows[year][key] = (int(r["y"]), band)
    if totals != {(year, s): n for year, n in counts.items() for s in STATS}:
        raise ValueError("incomplete published -47 rows")
    return rows


def compare_reference(content, refs, expected, daily, events):
    """Align exact player, game, stat and integer line. Do not impute an unpublished reference."""
    with np.load(io.BytesIO(content), allow_pickle=False) as z:
        g, pid, y, risk, band = [z[k] for k in ("game", "player", "actual", "risk", "band")]
        n = len(g)
        if (
            not n
            or pid.shape != (n,)
            or y.shape != (n, 4)
            or risk.shape != (n, 4)
            or band.shape != (4,)
            or not np.isfinite(risk).all()
            or not np.isfinite(band).all()
            or (y < -2).any()
            or len(set(zip(g, pid))) != n
        ):
            raise ValueError("invalid full-distribution alignment")
        years = {expected[str(gid)][1] for gid in np.unique(g)}
        if len(years) != 1:
            raise ValueError("mixed distribution folds")
        (year,) = years
        # Join numeric tails on exact archived threshold, use original coefs (no local refitting).
        eligible = refs[year]
        matched = 0
        lines_by_stat = {}
        baselines = {}
        by_game = Counter(map(str, g))
        index = {(str(game), int(player)): i for i, (game, player) in enumerate(zip(g, pid))}
        for j, s in enumerate(STATS):
            t = z[s]
            if (
                t.shape != (n, (90, 40, 32, 18)[j] + 1)
                or not np.isfinite(t).all()
                or (t < 0).any()
                or (t > 1).any()
                or not (t[:, 0] == 1).all()
                or (np.diff(t, axis=1) > 0).any()
            ):
                raise ValueError("invalid historical distribution")
            distance = np.where((t[:, 1:] >= 0.65) & (t[:, 1:] <= 0.88), np.abs(t[:, 1:] - 0.765), np.inf)
            nearest = np.argmin(distance, axis=1) + 1
            lines_by_stat[s] = np.where(np.isfinite(distance.min(axis=1)), nearest, 0)
            baselines[s] = t[np.arange(n), nearest]
            for i, (gid, player) in enumerate(zip(g, pid)):
                old = eligible.get((str(gid), int(player), s))
                if old is None:
                    continue
                if y[i, j] < 0:
                    continue
                actual, lines = old
                if actual != y[i, j]:
                    raise ValueError("published -47 outcome mismatch")
                matched += 1
                day = expected[str(gid)][0]
                for k, q in lines:
                    base = float(t[i, k])
                    hit = actual >= k
                    for arm, off in [("band", band[j]), ("risk", risk[i, j])]:
                        # Scalar form of a fixed logit offset, retaining endpoint mass.
                        v = (
                            base
                            if base in (0.0, 1.0)
                            else 1 / (1 + math.exp(max(-700, min(700, math.log((1 - base) / base) - off))))
                        )
                        group = daily[arm][year, day]
                        group[0] += nll(q, hit) - nll(v, hit)
                        group[1] += 1
        count = 0
        for raw in gzip.GzipFile(fileobj=io.BytesIO(events)):
            row = json.loads(raw)
            if row["year"] != year or row["audit"].get("eligible", 0) != by_game[row["game"]]:
                raise ValueError("issuance and full-distribution cohort disagree")
            for player, s, k, p, pa, pb, state, *_ in row["legs"]:
                i = index[row["game"], player]
                j = STATS.index(s)
                actual = y[i, j]
                outcome = "V" if actual == -1 else "U" if actual == -2 else "H" if actual >= k else "M"
                if k != lines_by_stat[s][i] or abs(p - baselines[s][i]) > 1e-10 or outcome != state:
                    raise ValueError("issued line, base or settlement disagrees with frozen distribution")
                for supplied, shift in ((pa, band[j]), (pb, risk[i, j])):
                    calc = 1 / (1 + math.exp(max(-700, min(700, math.log((1 - p) / p) - shift))))
                    if not math.isclose(calc, supplied, abs_tol=1e-10):
                        raise ValueError("issued candidate probability disagrees")
                count += 1
        if count != sum(np.count_nonzero(v) for v in lines_by_stat.values()):
            raise ValueError("omitted issued milestones")
        return year, dict(matched=matched, published_band=len(eligible))


def power(reps=400, draws=DRAWS):
    """Paired gain simulation; binary outcomes share date shocks. No historical predictions."""
    rng = np.random.default_rng(SEED)
    days = 1000
    output = {}
    for metric, n, truth, delta, discord in [
        ("leg", 200, 0.765, 0.001, 0),
        ("joint", 6, 0.45, 0.001, 0),
        ("joint_003", 6, 0.45, 0.003, 0),
        ("hit", 6, 0.45, 0.01, 0.08),
        ("hit_stress", 6, 0.45, 0.01, 0.20),
    ]:
        lo, hi = truth, 0.99
        if not discord:
            for _ in range(55):
                q = (lo + hi) / 2
                kl = truth * math.log(truth / q) + (1 - truth) * math.log((1 - truth) / (1 - q))
                if kl < delta:
                    lo = q
                else:
                    hi = q
            good = math.log(truth / q)
            bad = math.log((1 - truth) / (1 - q))
        passed = 0
        for _ in range(reps):
            sign = rng.choice([-1, 1], days)
            if discord:
                changed = rng.binomial(n, discord, days)
                wins = rng.binomial(changed, (1 + delta / discord) / 2 + sign * 0.05)
                obs = 2 * wins - changed
            else:
                hits = rng.binomial(n, truth + 0.025 * sign)
                obs = hits * good + (n - hits) * bad
            # Bootstrap the actual day statistic. Equal N allows efficient multinomial day draws.
            unique, freq = np.unique(obs, return_counts=True)
            samples = rng.multinomial(days, freq / days, size=draws)
            lower = np.percentile((samples @ unique) / (days * n), 2.5 / FAMILY)
            passed += lower > 0 and (obs.reshape(5, -1).sum(1) > 0).sum() >= 4
        output[metric] = dict(pass_count=int(passed), reps=reps, fraction=passed / reps)
    # Selection has TWO co-primary gates on the same games. Plant both effects together.
    n, before, after, discord = 6, 0.45, 0.46, 0.08
    both = (before + after - discord) / 2
    h = after * nll(after, True) + (1 - after) * nll(after, False)
    lo, hi = before, 0.99
    for _ in range(55):
        q = (lo + hi) / 2
        if before * nll(q, True) + (1 - before) * nll(q, False) < h + 0.001:
            lo = q
        else:
            hi = q
    # Order: both win, only reference wins, only candidate wins, neither.
    gains = np.array(
        [
            [nll(q, r) - nll(after, c), int(c) - int(r)]
            for r, c in ((True, True), (True, False), (False, True), (False, False))
        ]
    )
    passed = 0
    for _ in range(reps):
        plus = rng.integers(2, size=days).astype(bool)
        counts = np.empty((days, 4), dtype=int)
        for flag in (True, False):
            shared = both + (0.025 if flag else -0.025)
            probabilities = [shared, before - both, after - both, 1 - shared - discord]
            counts[plus == flag] = rng.multinomial(n, probabilities, size=int((plus == flag).sum()))
        obs = counts @ gains
        patterns, freq = np.unique(counts, axis=0, return_counts=True)
        resampled = rng.multinomial(days, freq / days, size=draws) @ (patterns @ gains)
        lower = np.percentile(resampled / (days * n), 2.5 / FAMILY, axis=0)
        directions = (obs.reshape(5, -1, 2).sum(1) > 0).sum(0)
        passed += bool((lower > 0).all() and (directions >= 4).all())
    output["selection_both"] = dict(pass_count=passed, reps=reps, fraction=passed / reps)
    return output


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("seasons", type=Path, nargs="*")
    ap.add_argument("--bundle", type=Path)
    ap.add_argument("--legacy47", type=Path)
    ap.add_argument("--power", action="store_true")
    args, _ = ap.parse_known_args()
    if args.power:
        print(json.dumps(power(), ensure_ascii=False))
    else:
        if not globals().get("EXPECTED") or len(args.seasons) != 5 or not args.bundle or not args.legacy47:
            ap.error("use the independently sealed schedule judge")
        import tempfile
        import zipfile

        if hashlib.sha256(args.legacy47.read_bytes()).hexdigest() != globals()["REFERENCE_SHA"]:
            raise ValueError("changed published full-range reference")
        refs = published_reference(args.legacy47, globals()["EXPECTED"], globals()["REFERENCE_COUNTS"])
        direct = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))
        matched = {}
        common = None
        with tempfile.TemporaryDirectory() as tmp:
            events = Path(tmp) / "all.gz"
            with events.open("wb") as out:
                for path in args.seasons:
                    with zipfile.ZipFile(path) as z:
                        if sorted(z.namelist()) != ["events.gz", "reference.npz", "seal.json"]:
                            raise ValueError("incomplete seasonal output")
                        sig, hashes = json.loads(z.read("seal.json"))
                        payload = z.read("events.gz")
                        reference = z.read("reference.npz")
                        if (
                            sig[0] != globals()["TRAIN_SHA"]
                            or (common is not None and common != sig)
                            or hashes
                            != {
                                "events.gz": hashlib.sha256(payload).hexdigest(),
                                "reference.npz": hashlib.sha256(reference).hexdigest(),
                            }
                        ):
                            raise ValueError("season attachment mismatch")
                        common = sig
                        year, coverage = compare_reference(
                            reference, refs, globals()["EXPECTED"], direct, payload
                        )
                        if year in matched:
                            raise ValueError("repeated season")
                        matched[year] = coverage
                        out.write(payload)
            report = summarize(events, globals()["EXPECTED"])
            report["events_sha"] = hashlib.sha256(events.read_bytes()).hexdigest()
        if set(matched) != set(SEASONS):
            raise ValueError("missing published comparator fold")
        report["published_coverage"] = matched
        for arm in ("band", "risk"):
            result = verdict(direct[arm])
            report["arms"][arm]["vs_published47"] = result
            report["arms"][arm]["passed"] &= result["passed"] and all(
                c["published_band"] > 0 and c["matched"] >= 0.75 * c["published_band"]
                for c in matched.values()
            )
        with zipfile.ZipFile(args.bundle) as z:
            seal = json.loads(z.read("seal.json"))
            required = {"base.json", "sgm.json", "minutes.json"} | {
                s + tail for s in STATS for tail in ("_two.json", "_direct.json")
            }
            if (
                seal[0] != common
                or set(seal[1]) != required
                or sorted(z.namelist()) != sorted(required | {"seal.json"})
                or json.loads(z.read("base.json"))["year"] != 2027
            ):
                raise ValueError("bundle belongs to another training entry")
            if any(hashlib.sha256(z.read(name)).hexdigest() != h for name, h in seal[1].items()):
                raise ValueError("bundle digest mismatch")
        report["bundle_sha"] = hashlib.sha256(args.bundle.read_bytes()).hexdigest()
        report["judge_sha"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        print(json.dumps(report, ensure_ascii=False))
        print("判決：" + ("值得再驗" if any(x["passed"] for x in report["arms"].values()) else "樣本分唔到"))
