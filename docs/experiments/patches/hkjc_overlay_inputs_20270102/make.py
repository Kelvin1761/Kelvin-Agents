"""EXP-20270102-22：四個後置組件做 TabICL 獨立輸入欄。本機砌表同打包；唔入隊、唔上傳、唔改正式引擎。

  python3 make.py columns              # 逐場時點計六欄 → <OUT>/columns/（features.csv.gz＋manifest.json）
  python3 make.py pack [--synthetic]   # 三張主判單（O、A，逐折）＋四張拆解單（A 減一組，三折）→ <OUT>/pack/

欄定義全部叫現役模組，唔重寫：
  z_pfig_figw／z_pfig_missing     performance_figure.figures_as_of(日)＋figure_w(…, _weight(排位))，冇數＝NaN／1
  z_incident_wide／_medical       incident_history.horse_flags（上仗旗含 W／M；外隊馬中性）
  z_age_years_over                horse_age.years_over；dev 馬匹頁存檔冇馬齡，照 EXP-20261119-01 研究代理
                                  （hkjc_samedist_venue/build_age.py：賽事年份 − 進口年份 + 3 新馬／4 其他；冇就當 6）
  z_debut_trainer_z               debut_trainer.rate(練馬師, 日)["z"]，只限引擎判初出（F2 debut 欄），其他 0
全部只用日期嚴格早過今場嘅資料（同日排除）；冇任何賠率；資料源全部係已核 dev 包（≤ 2024-07-31）。
基線 context ＝ EXP-20261229-08 乾淨表（study.source("clean")，SHA 核對），O 臂同佢逐欄一樣。
"""
import argparse
import gzip
import inspect
import json
import re
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "hkjc_tabicl_clean_20261229"))
import study  # noqa: E402  (puts the HKJC folders and run_tabicl on sys.path)
import pack_f2  # noqa: E402
import rebuild  # noqa: E402
from assemble import verified  # noqa: E402
from rebuild import END, PACK, REPO, SCRATCH, START, dev, digest, publish_dir  # noqa: E402
from shared_wong_choi.learning_racing_time import hkjc_card_identity  # noqa: E402
from hkjc_racing_engine import debut_trainer, horse_age, incident_history  # noqa: E402
from hkjc_racing_engine import performance_figure as pf  # noqa: E402
from hkjc_racing_engine.market_history import horse_code  # noqa: E402
from hkjc_tabicl_cloud import feats, sha256  # noqa: E402

colab_queue = pack_f2.colab_queue
EXP = "EXP-20270102-22"
OUT = SCRATCH / "hkjc-overlay-inputs-20270102"
KEY = study.KEY
# EXP-20261229-08「正式組表同上傳包」：40,010 匹、100 欄（剔兩場 WXNR 後）嘅 context SHA256。
CLEAN_CONTEXT = "a8bd29bf12c9d1027f9e2f75bda3bbbe454fedfbcbedf61a7ab8a0d6cf7cc624"
GROUPS = {
    "pfig": ("z_pfig_figw", "z_pfig_missing"),
    "incident": ("z_incident_wide", "z_incident_medical"),
    "age": ("z_age_years_over",),
    "debut": ("z_debut_trainer_z",),
}
NEW = [c for cols in GROUPS.values() for c in cols]
ENGINE = REPO / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_racing_engine"
MODULES = ("performance_figure.py", "incident_history.py", "horse_age.py", "debut_trainer.py", "visitor.py", "market_history.py")
FOLDS = (2021, 2022, 2023)
# 每臂每折（OOF＋test 兩次 fit）L4 小時估計：EXP-20261229-03 71 欄估 0.15／0.20／0.30，F2＋新欄約 1.6 倍。
EST_HOURS = {2021: 0.25, 2022: 0.33, 2023: 0.50}
SETUP_HOURS = 1 / 6
MAIN_TIMEOUT = {2021: 3600, 2022: 4800, 2023: 6600}
DROP_TIMEOUT = 7200
PIT_TEST_DAYS = 6


def clean_context():
    try:
        df = study.source("clean")
    except ValueError as exc:
        raise SystemExit(f"⛔ 讀唔到 EXP-20261229-08 乾淨表（{exc}）：引擎指紋變咗就先用 check_engine.py 出收據，"
                         "或者喺打包嗰個 commit 開 detached worktree 再行；唔准改表。")
    if study.context_digest(df) != CLEAN_CONTEXT:
        raise SystemExit("⛔ 乾淨表 context 同 EXP-20261229-08 登記嘅唔同，O 臂唔再等於正式配方")
    return df


def sources():
    """已核 dev 包入面引擎本身讀嘅四個來源；任何一個過咗 dev 截止日就拒絕。"""
    R = pf.load_results(PACK)
    if R.empty or R.date.max() > END or R.date.min() >= START:
        raise ValueError("賽果表要有 2020-09 之前熱身、冇 dev 之後日子")
    incidents = incident_history.load_table(PACK / "HKJC_Sections/incident_history.json")
    if not incidents or max(d for runs in incidents["horses"].values() for d, _ in runs) > END:
        raise ValueError("事件報告表冇或者過咗 dev")
    events = debut_trainer.load_events(PACK / "HKJC_Sections/debut_trainer.json")
    if not events or max(e[0] for e in events) > END:
        raise ValueError("初出練馬師表冇或者過咗 dev")
    imports = {}
    with gzip.open(PACK / "parsed/horses.jsonl.gz", "rt", encoding="utf-8") as stream:
        for line in stream:
            r = json.loads(line)
            if "profile" not in r:
                raise ValueError("dev 包馬匹頁冇 profile，推唔到馬齡代理；唔准改讀含 holdout 嘅原檔")
            category = (r["profile"] or {}).get("進口類別") or ""
            imports[str(r["horse_id"]).upper()] = "新馬" in category
    digests = {p: digest(PACK / p) for p in ("HKJC_Sections/incident_history.json",
                                              "HKJC_Sections/debut_trainer.json", "parsed/horses.jsonl.gz")}
    info = dict(results_rows=len(R), results_first=str(R.date.min()), results_last=str(R.date.max()),
                results_races=int(R.race.nunique()), sha256=digests)
    return R, incidents, events, imports, info


def proxy_age(hid, day, imports):
    """EXP-20261119-01 回放代理（build_age.py 第 16–17、27 行）：冇 ID／冇進口類別 → None（horse_age 當中性）。"""
    hid = str(hid or "").upper()
    m = re.fullmatch(r"HK_(\d{4})_[A-Z]\d{3}", hid)
    if not m or hid not in imports:
        return None
    return int(day[:4]) - int(m.group(1)) + (3 if imports[hid] else 4)


def drop_caches(day):
    # figures_as_of 按日子快取成個賽果歷史；唔清 352 日會食晒 8GB。
    for cache in (pf._CACHE, pf._SEG_CACHE, pf._DIST_CACHE):
        cache.pop(day, None)


def day_columns(day, races, R, incidents, events, imports):
    """races：[((meeting, number), {n: 排位 entry＋is_debut})]。返回 {(meeting, number, n): 六欄}。"""
    drop_caches(day)
    table = pf.figures_as_of(day, R)
    out = {}
    for (meeting, number), entries in races:
        flags = incident_history.horse_flags(entries, day, incidents)
        for n, h in entries.items():
            fw = pf.figure_w(table.get(horse_code(h) or ""), pf._weight(h))
            info = debut_trainer.rate(str(h.get("trainer") or "").strip(), day, events) if h["is_debut"] else None
            out[(meeting, number, n)] = dict(
                z_pfig_figw=np.nan if fw is None else float(fw),
                z_pfig_missing=float(fw is None),
                z_incident_wide=float("W" in flags[n]),
                z_incident_medical=float("M" in flags[n]),
                z_age_years_over=float(horse_age.years_over({"_data": {"age": proxy_age(h.get("hkjc_horse_id"), day, imports)}})),
                z_debut_trainer_z=float(info["z"]) if info else 0.0,
            )
    drop_caches(day)
    return out


def same(a, b):
    return a.keys() == b.keys() and all(
        all((np.isnan(x) and np.isnan(y)) or x == y for x, y in ((a[k][c], b[k][c]) for c in NEW)) for k in a)


def pit_selftest(days, R, incidents, events, imports):
    """時點自證：(1) 將所有來源截到今場之前再計，要一模一樣；(2) 喺今日塞假事件報告（W＋M）同假初出紀錄，都唔准郁。"""
    checked = []
    for day, races in days:
        full = day_columns(day, races, R, incidents, events, imports)
        inc = {"horses": {k: [r for r in v if r[0] < day] for k, v in incidents["horses"].items()}}
        ev = [e for e in events if e[0] < day]
        cut = day_columns(day, races, R[R.date < day], inc, ev, imports)
        poison_inc = {"horses": {k: v + [[day, "WM"]] for k, v in inc["horses"].items()}}
        trainers = {str(h.get("trainer") or "").strip() for _, es in races for h in es.values()}
        poison = day_columns(day, races, R[R.date < day], poison_inc, ev + [[day, t, 1] for t in trainers], imports)
        if not (same(full, cut) and same(full, poison)):
            raise ValueError(f"{day} 欄值用咗今場或者之後嘅資料")
        checked.append(day)
    return checked


def load_cards():
    manifest = study.registered()
    path = rebuild.OUT / "dev-cards.jsonl.gz"
    if digest(path) != manifest["source_sha256"][str(path)]:
        raise ValueError("排位 cache 同 EXP-20261229-08 表唔一致")
    with gzip.open(path, "rt") as stream:
        return {(meeting, int(number)): text for meeting, number, text in map(json.loads, stream)}


def stats(z):
    season = z.date.map(lambda d: int(d[:4]) - (d[5:7] < "09"))
    out = {}
    for c in NEW:
        v = z[c]
        out[c] = dict(non_null=round(float(v.notna().mean()), 4), nonzero=round(float((v.fillna(0) != 0).mean()), 4),
                      sd=round(float(v.std()), 4),
                      nonzero_by_season={str(s): round(float((g.fillna(0) != 0).mean()), 4) for s, g in v.groupby(season)})
        if not out[c]["sd"] > 0 or out[c]["nonzero"] < 0.005:
            raise ValueError(f"{c} 係死欄（幾乎全部一樣）：先查管線，唔好當冇效")
    return out


def columns(_args):
    df = clean_context()
    keys = verified(rebuild.OUT / "tables/runner_keys.csv.gz", study.registered())
    ids = df[[*KEY, "debut", "x_wt", "x_n_past"]].merge(
        keys[[*KEY, "meeting", "number", "id"]], on=KEY, how="left", validate="one_to_one")
    if ids.meeting.isna().any():
        raise ValueError("有出賽馬配唔到場次身份")
    cards = load_cards()
    R, incidents, events, imports, source_info = sources()
    rows, days, weight_diff = [], [], 0
    for day, g in ids.groupby("date", sort=True):
        dev(day)
        races = []
        for (meeting, number), rg in g.groupby(["meeting", "number"], sort=True):
            _, text = hkjc_card_identity(cards[(meeting, int(number))].encode(), meeting, int(number))
            _, meta = rebuild._parse_racecard_meta(text)
            entries = {}
            for r in rg.itertuples():
                e = meta.get(str(int(r.n)))
                if not e or str(e.get("hkjc_horse_id") or "").upper() != str(r.id).upper():
                    raise ValueError(f"{meeting} R{number} #{r.n} 排位身份同 runner_keys 唔同")
                weight_diff += bool(np.isfinite(r.x_wt) and e.get("weight") is not None and float(e["weight"]) != float(r.x_wt))
                entries[int(r.n)] = {**e, "is_debut": bool(r.debut)}
            races.append(((meeting, int(number)), entries))
        values = day_columns(day, races, R, incidents, events, imports)
        days.append((day, races))
        for r in g.itertuples():
            rows.append({"date": r.date, "race": r.race, "n": r.n, **values[(r.meeting, int(r.number), int(r.n))]})
        if len(days) % 25 == 0:
            print("days", len(days), day, flush=True)
    z = pd.DataFrame(rows)[[*KEY, *NEW]]
    if len(z) != len(df) or not z[KEY].merge(df[KEY], on=KEY, validate="one_to_one").shape[0] == len(df):
        raise ValueError("新欄同乾淨表行數唔齊")
    picks = [days[int(i)] for i in np.linspace(0, len(days) - 1, PIT_TEST_DAYS)]
    checked = pit_selftest(picks, R, incidents, events, imports)
    debut = pd.crosstab(ids.debut.astype(bool), ids.x_n_past.eq(0)).to_dict()
    bad = [c for c in NEW if colab_queue.PRICE_PARTS.search(c) or colab_queue.PRICE_TOKENS.intersection(c.split("_"))]
    if bad:
        raise ValueError(f"欄名似賠率：{bad}")
    head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        stage = Path(temp) / "columns"
        stage.mkdir()
        path = stage / "features.csv.gz"
        z.to_csv(path, index=False, compression={"method": "gzip", "mtime": 0})
        info = dict(
            experiment=EXP, rows=len(z), races=int(z.race.nunique()), days=len(days), columns=NEW, groups=GROUPS,
            sha256={path.name: digest(path)}, clean_context=CLEAN_CONTEXT, repo_head=head,
            modules={m: digest(ENGINE / m) for m in MODULES}, sources=source_info, stats=stats(z),
            pit_selftest_days=checked, card_weight_vs_x_wt_mismatch=int(weight_diff),
            debut_flag_vs_no_past_runs={str(k): {str(a): int(b) for a, b in v.items()} for k, v in debut.items()},
            age_proxy_found=round(float(np.mean([proxy_age(i, d, imports) is not None for i, d in zip(ids.id, ids.date)])), 4),
            upload_authorized=False,
        )
        (stage / "manifest.json").write_text(json.dumps(info, ensure_ascii=False, indent=2, sort_keys=True))
        publish_dir(stage, OUT / "columns")
    print(json.dumps({k: info[k] for k in ("rows", "races", "days", "stats", "pit_selftest_days",
                                            "card_weight_vs_x_wt_mismatch", "age_proxy_found")}, ensure_ascii=False, indent=1))


def template():
    body = (HERE / "run.py").read_text(encoding="utf-8")
    if body.count("PLAN = None  # replaced by make.py") != 1:
        raise ValueError("run.py PLAN placeholder changed")
    for line, src in (
        ("from hkjc_tabicl_cloud import feats, sha256", inspect.getsource(feats) + "\n\n" + inspect.getsource(sha256)),
        ("from run_tabicl import prob", inspect.getsource(study.prob)),
    ):
        if body.count(line) != 1:
            raise ValueError("run.py template changed")
        body = body.replace(line, src)
    return body


def job_plan():
    jobs = {}
    for fold in FOLDS:
        hours = 2 * EST_HOURS[fold] + SETUP_HOURS
        jobs[f"hkov-main-{fold}"] = dict(arms=["O", "A"], folds=[fold], timeout=MAIN_TIMEOUT[fold], est_hours=round(hours, 2),
                                         title=f"{EXP} 香港新模型加四組後置欄 主判 {fold}/{(fold + 1) % 100:02d}")
    for group in GROUPS:
        hours = sum(EST_HOURS.values()) + SETUP_HOURS
        jobs[f"hkov-drop-{group}"] = dict(arms=["D" + group], folds=list(FOLDS), timeout=DROP_TIMEOUT, est_hours=round(hours, 2),
                                          title=f"{EXP} 香港新模型 A 減 {group}（只作描述）")
    return jobs


def pack(args):
    df = clean_context()
    meta = json.loads((OUT / "columns/manifest.json").read_text())
    z = verified(OUT / "columns/features.csv.gz", meta)
    full = df.merge(z, on=KEY, how="left", validate="one_to_one")
    if full[NEW[1:]].isna().any().any():          # 只有 z_pfig_figw 准 NaN（冇表現數字）
        raise ValueError("新欄有行冇值")
    order = [*json.loads(study.FROZEN.read_text())["training_columns"], *NEW]
    full = full[order]
    numeric = [c for c in order if c != "date"]
    digits, broken = pack_f2.precision(full, numeric)
    identity, allowed = colab_queue.DOMAIN_COLUMNS["hkjc"]
    outside = [c for c in order if not re.fullmatch(allowed, c)]
    dest = OUT / ("pack-synthetic" if args.synthetic else "pack")
    body = template()
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        stage = Path(temp) / "pack"
        folds, refs, refused = {}, [], {}
        for lo, hi in study.SEASONS:
            fold = int(lo[:4])
            frame, label, cut = study.fold(full, lo, hi)
            frame = frame[order].sort_values(KEY)
            counts = {part: int(label.part.eq(part).sum()) for part in ("oof", "test")}
            if frame.loc[frame.date >= lo, "pos"].notna().any() or counts["test"] != int((frame.date >= lo).sum()):
                raise ValueError("only the test season may be blind")
            refs.append(label)
            for col in numeric:
                frame[col] = frame[col].map(lambda v: pack_f2.text(v, digits))
            folder = stage / "data" / str(fold)
            folder.mkdir(parents=True)
            shards = pack_f2.split_csv_under_limit(frame, folder, f"f{fold}")
            if max(p.stat().st_size for p in shards) > pack_f2.LIMIT:
                raise ValueError("shard over 10MB")
            for path in shards:
                colab_queue.colab_job.validate_queue_member(path, date.fromisoformat(hi), scan_all_values=True)
                try:   # 預期會拒：新欄同新雜湊未批（只記低，唔改名單）
                    colab_queue.validate_domain_csv(path, "hkjc", date.fromisoformat(hi), set())
                except ValueError as exc:
                    refused[f"{fold}/{path.name}"] = str(exc)
            folds[str(fold)] = dict(lo=lo, hi=hi, cut=cut, counts=counts, files={p.name: sha256(p) for p in shards},
                                    paths={p.name: str(dest / "data" / str(fold) / p.name) for p in shards})
        reference = pd.concat(refs, ignore_index=True)[[*KEY, "season", "part", "pos", "raw"]]
        reference.to_csv(stage / "reference.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
        jobs = {}
        for ident, spec in job_plan().items():
            plan = dict(job=ident, arms=spec["arms"], fold_order=spec["folds"], groups={k: list(v) for k, v in GROUPS.items()},
                        columns=order, synthetic=args.synthetic, alarm=spec["timeout"] - 300,
                        folds={str(f): {k: folds[str(f)][k] for k in ("lo", "hi", "cut", "counts", "files")} for f in spec["folds"]})
            folder = stage / "jobs" / ident
            folder.mkdir(parents=True)
            run = folder / "run.py"
            run.write_text(body.replace("PLAN = None  # replaced by make.py", "PLAN = " + repr(plan)), encoding="utf-8")
            colab_queue.colab_job.scan_sensitive_file(run)
            inputs = [p for f in spec["folds"] for p in folds[str(f)]["paths"].values()]
            if len(inputs) + 1 > 20:
                raise ValueError("too many job members")
            job = dict(script=str(dest / "jobs" / ident / "run.py"), input=inputs, output=["/content/pred.csv", "/content/summary.json"],
                       gpu="L4", gpu_fallbacks=["T4"], pip=["tabicl==2.2.1"], timeout=spec["timeout"], domain="hkjc", holdout_after=END)
            (folder / "job.json").write_text(json.dumps(job, ensure_ascii=False, indent=1))
            jobs[ident] = dict(**spec, script=sha256(run), est_cu=round(spec["est_hours"] * colab_queue.RATES["L4"], 2),
                               reserve_cu=round((spec["timeout"] + 600) / 3600 * colab_queue.RATES["L4"], 2))
        manifest = dict(
            experiment=EXP, synthetic=args.synthetic, columns=order, new_columns=NEW, groups=GROUPS,
            csv_digits=digits, csv_digits_reason=(f"%.{pack_f2.FIRST_DIGITS}g keeps every within-race order" if not broken
                                                  else f"columns whose within-race order changes at fewer digits: {broken}"),
            context_sha256=CLEAN_CONTEXT, columns_manifest=digest(OUT / "columns/manifest.json"),
            reference=digest(stage / "reference.csv.gz"), folds={k: {x: v[x] for x in ("lo", "hi", "cut", "counts", "files")}
                                                                 for k, v in folds.items()},
            jobs=jobs, columns_outside_hkjc_domain=outside, gate_refusals=refused, upload_authorized=False,
            model=pack_f2.MODEL,
        )
        (stage / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))
        publish_dir(stage, dest)
    print("csv digits", digits, "| 唔喺 hkjc DOMAIN_COLUMNS：", ", ".join(outside))
    print("守門拒收（預期；要另批）：", len(refused), "個檔")
    main_cu = sum(j["est_cu"] for k, j in jobs.items() if k.startswith("hkov-main"))
    drop_cu = sum(j["est_cu"] for k, j in jobs.items() if k.startswith("hkov-drop"))
    print(f"估 CU：主判 {main_cu:.1f}（預留 {sum(j['reserve_cu'] for k, j in jobs.items() if k.startswith('hkov-main')):.1f}）；"
          f"拆解 {drop_cu:.1f}（主判過關先開）")
    for ident, spec in jobs.items():
        print(f"# 未批唔好行：python3 .agents/scripts/colab_queue.py add --job-json {dest / 'jobs' / ident / 'job.json'} "
              f"--title '{spec['title']}' --est-cu {spec['est_cu']} --id {ident}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("columns")
    k = sub.add_parser("pack")
    k.add_argument("--synthetic", action="store_true", help="local --fake smoke pack only")
    a = p.parse_args()
    if not rebuild.ARCHIVE.parent.is_mount():
        raise SystemExit("外置碟冇掛載")
    OUT.mkdir(parents=True, exist_ok=True)
    {"columns": columns, "pack": pack}[a.command](a)


if __name__ == "__main__":
    main()
