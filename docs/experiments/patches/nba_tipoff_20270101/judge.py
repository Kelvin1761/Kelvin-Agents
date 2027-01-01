"""Registered judge. Reads one successful attempt and the manifest sealed before launch."""

import argparse
import csv
from collections import defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import sys

if "WC_REPO_ROOT" in os.environ:
    PATCHES = Path(os.environ["WC_REPO_ROOT"]) / "docs/experiments/patches"
else:
    PATCHES = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PATCHES))
from nba_absence_share_20261231 import judge_sealed_ref as ref

AVAILABILITY_RULE = "box-missing-noncoach-roster9-asof-v2"
FAMILY = ("AS", "A", "S")
FLAGS = ("promoted", "benched", "absent")
ARMS = ("L", "A", "S", "AS")


def record_digest(records):
    h = hashlib.sha256()
    for row in sorted(records):
        h.update(("|".join(map(str, row)) + "\n").encode())
    return h.hexdigest()


def read(path, manifest, smoke=False):
    acc, players = ref.Acc(), {}
    with ref.opener(str(path)) as fh:
        reader = csv.DictReader(fh)
        need = {
            "date",
            "game_id",
            "player_id",
            "season",
            "stat",
            "y",
            "MIN",
            "l0",
            "l1",
            "l2",
            *FLAGS,
            *(f"{k}_{a}" for k in ("p0", "p1", "p2", "mu", "nll", "em") for a in ARMS),
        }
        if len(reader.fieldnames or []) != len(need) or set(reader.fieldnames or []) != need:
            raise ValueError("prediction schema or arms differ")
        for r in reader:
            ref.check_row(r)
            t, s, d = int(r["season"]), r["stat"], r["date"]
            if t not in manifest["tests"] or d in ref.HOLD or d > "2026-11-30":
                raise ValueError("unexpected evaluation season/date")
            gid, pid, minutes, y = (int(r[k]) for k in ("game_id", "player_id", "MIN", "y"))
            if minutes <= 0 or y < 0 or any(r[k] not in ("0", "1") for k in FLAGS):
                raise ValueError("invalid label or subgroup")
            flags = tuple(int(r[k]) for k in FLAGS)
            lines = [int(r["l" + str(j)]) for j in range(3)]
            if flags[:2] == (1, 1) or lines != sorted(lines) or lines[0] < 1:
                raise ValueError("inconsistent subgroup or thresholds")
            meta = (d, t, minutes, *flags)
            saved, stats = players.setdefault((gid, pid), (meta, {}))
            if saved != meta or s in stats:
                raise ValueError("duplicate player-stat or inconsistent player metadata")
            stats[s] = y
            acc.per[t, s] += 1
            acc.days.add(d)
            scopes = ["all", "stat:" + s, f"season:{t}", *(k for k in FLAGS if r[k] == "1")]
            for scope in scopes:
                acc.n["ll", scope][d] += 1
            for metric in ("nll", "mae", "min"):
                if metric != "min" or s == "PTS":
                    acc.n[metric, "all"][d] += 1
            for arm in ARMS:
                ll = ref.ll3(r, arm)
                for scope in scopes:
                    acc.s["ll", scope, arm][d] += ll
                nll, mu, em = (float(r[k + "_" + arm]) for k in ("nll", "mu", "em"))
                if not all(math.isfinite(v) and v >= 0 for v in (nll, mu, em)):
                    raise ValueError("invalid distribution summary")
                acc.s["nll", "all", arm][d] += nll
                acc.s["mae", "all", arm][d] += abs(mu - y)
                if s == "PTS":
                    acc.s["min", "all", arm][d] += abs(em - minutes)
    rows = defaultdict(list)
    for (gid, pid), ((d, t, minutes, *flags), stats) in players.items():
        if set(stats) != set(ref.STATS):
            raise ValueError("incomplete four-stat player-game")
        targets = "|".join(map(str, [minutes, *(stats[s] for s in ref.STATS)]))
        rows[t].append((gid, pid, d, targets, *flags))
    if not rows:
        raise ValueError("empty predictions")
    if not smoke:
        if dict(acc.per) != {(t, s): n for t, n in ref.EXPECT.items() for s in ref.STATS}:
            raise ValueError("incomplete five-season cohort")
        if {str(t): record_digest(v) for t, v in rows.items()} != manifest["keys"]:
            raise ValueError("player-game identities, labels or groups differ from sealed inputs")
    return acc


def evaluate(acc):
    days = sorted(acc.days)
    w = ref.weights(days)

    def diff(arm, scope="all", metric="ll"):
        return ref.delta(acc, metric, scope, arm, "L", days, w)

    aa = diff("L")
    if any(aa[k] != 0 for k in ("lo", "hi", "d")) or ref.classify(aa, {}, {}, 1) == "PASS":
        raise ValueError("A/A self-check failed")
    overall = {a: diff(a) for a in FAMILY}
    adjusted = ref.holm({a: v["p"] for a, v in overall.items()})
    verdict = {}
    for a in FAMILY:
        seasons = {t: ref.point(acc, "ll", f"season:{t}", a, "L") for t in ref.EXPECT}
        stats = {s: diff(a, "stat:" + s) for s in ref.STATS}
        verdict[a] = ref.classify(overall[a], seasons, stats, adjusted[a])
        print(
            f"{a} − L：{ref.show(overall[a])}，單邊 p {overall[a]['p']:.5f}，Holm {adjusted[a]:.5f}，{ref.LABEL[verdict[a]]}"
        )
        print("逐季：" + "、".join(f"{t} {v:+.5f}" for t, v in seasons.items()))
        print("逐項：" + "、".join(f"{s} {ref.show(v)}" for s, v in stats.items()))
        print("只報：" + "、".join(f"{k} {ref.show(diff(a, metric=k))}" for k in ("nll", "mae", "min")))
        for k in FLAGS:
            print(f"{k}（球員場次 {sum(acc.n['ll', k].values()) // 4}）：{ref.show(diff(a, k))}")
    label = "值得再驗" if verdict["AS"] == "PASS" else ref.LABEL[verdict["AS"]]
    print(f"判決：{label}（AS 對 L。名單由賽後 box 還原，近三季抽查嘅缺名主力約一成未對到官方下午 5 時名單）")
    return verdict


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("attempt", type=Path)
    ap.add_argument("manifest", type=Path)
    ap.add_argument("--smoke", action="store_true")
    a = ap.parse_args()
    spec = json.loads(a.manifest.read_text())
    if spec.get("availability_rule") != AVAILABILITY_RULE:
        raise ValueError("stale availability manifest")
    summary = json.loads((a.attempt / "summary.json").read_text())
    if (
        summary["exp"] != "EXP-20270101-01"
        or summary["arms"] != list(ARMS)
        or summary["smoke"] != a.smoke
        or spec["smoke"] != a.smoke
        or spec["files"] != summary["files"]
        or spec["tests"] != summary["tests"]
        or spec["tests"] != ([2026] if a.smoke else list(ref.EXPECT))
    ):
        raise ValueError("wrong job, mode, fold or sealed inputs")
    pred = a.attempt / "pred.csv.gz"
    if hashlib.sha256(pred.read_bytes()).hexdigest() != summary["pred_sha256"]:
        raise ValueError("mismatched prediction file and summary")
    acc = read(pred, spec, a.smoke)
    if sum(acc.per.values()) != summary["rows"]:
        raise ValueError("inconsistent summary")
    if a.smoke:
        print(f"試行 {summary['rows']} 項，四臂、三線同四個項目齊；冇計正式結果")
    else:
        evaluate(acc)


if __name__ == "__main__":
    main()
