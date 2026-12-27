"""K168：同一份 21:00 候選池，只換揀腳機率（A 現行／B I240 混合），比里程碑三腳 SGM。

草稿工具。冇接排程、冇改正式推介；凍結檔未填齊（I240 贏家、樣本數、登記日）就唔會封印、唔會判。
流程：seal_day（21:00 整晚一次過封）→ quote_open（同時問價）→ close_day（報價窗完，鎖報價）→ 賽後 result → judge。
每一步只加檔，唔改舊檔。日期、時間、場次、來源 hash 全部由實際快照同預測檔讀出嚟，唔收呼叫方自己報。
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
import sys
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import numpy as np

HERE = Path(__file__).resolve().parent
MIX = HERE.parent / "nba_mix_20261226"
NBA = HERE.parents[3] / ".agents/skills/nba"
SHARED = HERE.parents[3] / ".agents/skills/shared_wong_choi"
for folder in (NBA, MIX, SHARED):
    sys.path.insert(0, str(folder))
import mix_blend  # noqa: E402
import mix_sgm  # noqa: E402
from nba_daily_auto.nba_bonus_sgm import REFUND, choose  # noqa: E402
from nba_daily_auto.nba_market_ledger import _aware  # noqa: E402
from nba_engine.books import MIN_SGM_PRICE  # noqa: E402
from nba_engine.legs import CATEGORY, MARKET, _find, build_legs  # noqa: E402
from nba_engine.slips.joint import outcomes as independent  # noqa: E402
from nba_engine.slips.payout import expected_value, profit  # noqa: E402
from nba_identity import player_name_key  # noqa: E402
from nba_start_time import trusted_game  # noqa: E402

LEGS, PRECISION = 3, 4                      # 正式快照嘅 p_final 係四位小數；B 一定要同一精度先公平
WINDOW = timedelta(minutes=90)
ROLES = ("formal", "current", "new")        # formal = 正式全池 A；current／new = 共同候選池
MONEY = ("plain", "refund", "bonus_bet")
INPUTS = ("history", "roster", "injuries")   # 新模型每個球員逐項資料時間
DRAWS, SEED, MIN_DAYS = 10_000, 20261226, 60
CORR_DAYS, CORR_PAIRS, CORR_SHRINK = 10, 500, 500      # 建議值；登記時一齊凍結
LAST_SEALED_DAY = date(2026, 12, 31)        # 12 月係 I240 確認期，呢個程式永遠唔讀
SYDNEY = ZoneInfo("Australia/Sydney")


class K168Error(ValueError):
    """唔合格就成個停，唔會靜靜掉走。"""


def _time(value, name):
    try:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        at = None
    if at is None or at.utcoffset() is None:
        raise K168Error(f"{name} 要係帶時區嘅時間")
    return at


def _sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def code_sha():
    files = [HERE / "k168.py", MIX / "mix_sgm.py", MIX / "mix_blend.py", MIX / "mix_data.py",
             NBA / "nba_daily_auto/nba_bonus_sgm.py",
             NBA / "nba_daily_auto/nba_market_ledger.py", NBA / "nba_minutes.py", SHARED / "nba_start_time.py",
             NBA / "nba_availability.py", NBA / "nba_identity.py", NBA / "nba_schedule.py",
             *(NBA / "nba_engine" / f for f in ("banker.py", "books.py", "legs.py", "model.py", "config.json",
                                                 "minutes_m3_coef.json", "slips/policies.py", "slips/selection.py", "slips/payout.py", "slips/joint.py"))]
    return hashlib.sha256("".join(hashlib.sha256(f.read_bytes()).hexdigest() for f in files).encode()).hexdigest()


# --- 凍結檔 -------------------------------------------------------------------
def check_freeze(f, pilot=False):
    """I240 贏家、樣本數同登記時間缺一樣都唔開。

    試行（`"pilot": true`）只畀 `power_k168.structure()` 量單嘅形狀：可以未有樣本數，但永遠判唔到，亦入唔到正式樣本（封印 hash 唔同）。
    """
    names = ("candidate", "coef", "model_version", "training_cutoff", "i240_evidence", "registered_at", "code_sha")
    if f.get("pilot"):
        if not pilot:
            raise K168Error("試行封印唔准入判決")
    else:
        names += ("n_pairs", "min_days", "minimum_effect")
    missing = [n for n in names if f.get(n) in (None, "", {}, [])]
    if missing:
        raise K168Error("凍結檔未填齊：" + "、".join(missing))
    if f["candidate"] not in mix_blend.REFERENCE:
        raise K168Error("候選要係 I240 有新模型嗰三個之一")
    registered, cutoff = _time(f["registered_at"], "registered_at").astimezone(SYDNEY).date(), date.fromisoformat(f["training_cutoff"])
    if registered < LAST_SEALED_DAY or cutoff >= registered:
        raise K168Error("登記日唔可以早過 2026-12-31，訓練截止要早過登記日")
    if not f.get("pilot") and (type(f["n_pairs"]) is not int or f["n_pairs"] < 1 or type(f["min_days"]) is not int or f["min_days"] < MIN_DAYS):
        raise K168Error(f"樣本數要係正整數，比賽日最少 {MIN_DAYS}")
    if f["code_sha"] != code_sha():
        raise K168Error("程式同登記嗰陣唔同")
    return f


def _window(day):
    """正式快照同封印嘅時段：比賽日前一晚悉尼 21:00–22:00（同 `nba_sgm_edge.record` 一樣）。"""
    start = datetime.combine(date.fromisoformat(day) - timedelta(days=1), time(21), tzinfo=SYDNEY)
    return start, start + timedelta(hours=1)


def _after_registration(day, freeze):
    """成個 21:00 時段都要喺登記之後；淨係比賽日遲過登記日唔夠，嗰張單可能登記前一晚已經揀好。"""
    if date.fromisoformat(day) <= LAST_SEALED_DAY or _window(day)[0] < _time(freeze["registered_at"], "registered_at"):
        raise K168Error(f"{day} 唔係登記之後先決定嘅新賽事")


def _check_times(day, latest, decision, tip):
    start, end = _window(day)
    if not start <= decision < end:
        raise K168Error("決定時間唔喺比賽日前一晚 21:00 時段")
    if not latest <= decision < tip:
        raise K168Error("要 最遲輸入時間 ≤ 決定時間 < 開賽時間")
    if tip.astimezone(SYDNEY).date().isoformat() != day:
        raise K168Error("日期同開賽嘅悉尼日期唔夾")


# --- 機率 ---------------------------------------------------------------------
def tail(pmf, line):
    """凍結分佈嘅 P(X ≥ N)。"""
    p = np.asarray(pmf, float)
    if p.ndim != 1 or not np.isfinite(p).all() or (p < 0).any() or abs(p.sum() - 1) > 1e-6:
        raise K168Error("新模型分佈唔啱")
    if line != int(line) or line < 1:
        raise K168Error("里程碑線要係正整數")
    return float(max(0.0, 1 - p[:int(line)].sum()))


def blend(freeze, stat, price, p_s4, p_new):
    """I240 凍結係數，同 `mix_blend.predict` 同一條式。"""
    source = {"market_new": (1 / price, p_new), "market_s4_new": (1 / price, p_s4, p_new),
              "by_stat": (1 / price, p_s4, p_new)}[freeze["candidate"]]
    x = [float(mix_blend.logit(v)) for v in source]
    if freeze["candidate"] == "by_stat":
        w, x = freeze["coef"][stat], [1.0, *x]
    else:
        w, x = freeze["coef"]["all"], [float(stat == s) for s in mix_blend.STATS] + x
    if len(w) != len(x):
        raise K168Error("係數數目唔啱")
    return float(mix_blend.sigmoid(np.dot(w, x)))


# --- 封印 ---------------------------------------------------------------------
def _read(folder, entries, name):
    """只收 manifest 有登記、hash 對得上嘅位元組。"""
    raw = (Path(folder) / name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != (entries.get(name) or {}).get("sha256"):
        raise K168Error(f"{name} 同快照 manifest 唔夾")
    return raw


def load_manifest(folder, now):
    """21:00 production 快照身份：角色、比賽日、建立時間、時段。時間由 manifest 讀，唔由呼叫方講。"""
    raw = (Path(folder) / "manifest.json").read_bytes()
    m = json.loads(raw)
    day, created = str(m.get("target_date")), _time(m.get("created_at"), "manifest created_at")
    start, end = _window(day)
    if m.get("snapshot_role") != "production" or not start <= created <= now < end:
        raise K168Error("要比賽日前一晚 21:00 時段嘅正式快照")
    names = [x["name"] for x in m["files"]]
    if len(set(names)) != len(names) or not isinstance(m.get("game_tags"), list):
        raise K168Error("manifest 檔案清單唔啱")
    return {"day": day, "created": created, "tags": sorted(m["game_tags"]), "blocked": sorted(m.get("blocked_game_tags") or []),
            "entries": {x["name"]: x for x in m["files"]}, "sha256": hashlib.sha256(raw).hexdigest()}


def _market_player_ids(odds, package, legs):
    """所有有支援盤口嘅球員，包括因歷史不足冇建立腳嘅球員。"""
    ids = {}
    players = package.get("players") or {}
    for category, entries in (odds.get("player_props") or {}).items():
        if category not in CATEGORY:
            continue
        for name in entries:
            matches = [_find(roster or [], name) for roster in players.values()]
            matches = [p for p in matches if p]
            if len(matches) > 1:
                raise K168Error("有盤球員名單身份不明")
            if matches:
                ids[name] = str(matches[0].get("player_id") or "") or None
    for leg in legs:
        found = _find(players.get(leg.team) or [], leg.player) or {}
        ids[leg.player] = str(found.get("player_id") or "") or None
    return ids


def load_snapshot(folder, manifest, tag):
    """讀一場嘅賽前檔，同正式 Bet Return 單一樣核對；唔掂任何賽後資料。球員 ID 只來自呢份賽前名單。"""
    if tag not in manifest["tags"]:
        raise K168Error("呢場唔喺快照清單")
    read = lambda name: _read(folder, manifest["entries"], name)  # noqa: E731
    odds_name, game_name, report = f"Sportsbet_Odds_{tag}.json", f"nba_game_data_{tag}.json", f"Game_{tag}_Full_Analysis.md"
    odds, package, side = (json.loads(read(n)) for n in (odds_name, game_name, f"{report}.market_legs.json"))
    try:
        trusted = trusted_game(read(game_name), read(odds_name), tag, manifest["day"])
    except (ValueError, KeyError, TypeError) as exc:
        raise K168Error("開賽時間或者場次身份未核實") from exc
    try:
        tip_seal = json.loads(read("Tip_Off_Times.sealed.json"))
        entry = tip_seal["games"][tag]
        sources = tip_seal["sources"][tag]
        start = _time(trusted["start"], "start")
        if (tag in tip_seal.get("no_trusted_start", []) or entry["event_id"] != tag
                or entry["espn_event_id"] != trusted["espn_event_id"]
                or side.get("away") != trusted["away"] or side.get("home") != trusted["home"]
                or str(side.get("sportsbet_event_id") or "") != trusted["event_id"]
                or _time(side["game_date"], "side start") != start
                or any(sources[n] != hashlib.sha256(read(n)).hexdigest() for n in (game_name, odds_name))):
            raise K168Error("開賽封印同場次來源唔夾")
        starts = [start, _time(trusted["book_start"], "book start")]
        if entry.get("schedule_start_utc"):
            starts.append(_time(entry["schedule_start_utc"], "schedule start"))
        if any(abs((t - start).total_seconds()) > 900 for t in starts) or _time(entry["start_utc"], "sealed start") != min(starts):
            raise K168Error("開賽封印時間唔夾")
    except (KeyError, TypeError, ValueError) as exc:
        raise K168Error("缺少有效正式開賽封印") from exc
    if hashlib.sha256(read(report)).hexdigest() != side.get("report_sha256"):
        raise K168Error("報告同快照唔夾")
    legs, _ = build_legs(odds, package)
    frozen = {(x["player"], x["market"], x["line"]): x["p_final"] for x in side["legs"]}
    built = {(l.player, MARKET[l.stat], l.line): None if l.p_final is None else round(l.p_final, PRECISION) for l in legs}
    if built != frozen or len(frozen) != len(side["legs"]) or len(built) != len(legs):
        raise K168Error("快照入面嘅腳對唔上")
    meta = package.get("meta") or {}
    seen = meta.get("availability") or {}
    if seen.get("status") != "verified":
        raise K168Error("名單同傷病來源未核實")
    listed = _time(seen.get("captured_at_max") or seen.get("captured_at"), "名單時間")
    ids = _market_player_ids(odds, package, legs)
    files = manifest["entries"]
    source = lambda at, name: {"asof": at.isoformat(), "sha256": files[name]["sha256"]}  # noqa: E731
    odds_at = _aware(odds.get("extraction_time"), naive_tz=SYDNEY)      # 抽取器寫悉尼本地時間，冇時區
    if odds_at is None or max(odds_at, listed) > manifest["created"]:
        raise K168Error("賠率或者名單時間缺失，或者遲過快照")
    return {"legs": legs, "frozen": frozen, "phase": meta.get("season_phase"), "player_ids": ids,
            "tip": min(starts),
            "sources": {"odds": source(odds_at, odds_name), "roster": source(listed, game_name), "injuries": source(listed, game_name),
                        "production_snapshot": {"asof": manifest["created"].isoformat(), "sha256": manifest["sha256"]}}}


def load_predictions(path, freeze, manifest, now):
    """新模型賽前預測檔（格式見協議「接駁規格」）。綁死呢份快照、模型版本同歷史檔。"""
    path = Path(path)
    raw = path.read_bytes()
    p = json.loads(raw)
    if (p.get("model_version"), p.get("training_cutoff")) != (freeze["model_version"], freeze["training_cutoff"]):
        raise K168Error("預測唔係登記嗰個模型")
    if p.get("manifest_sha256") != manifest["sha256"] or p.get("target_date") != manifest["day"]:
        raise K168Error("預測唔屬於呢份快照")
    created, asof = _time(p.get("created_at"), "預測 created_at"), _time(p["history"]["asof"], "歷史檔 asof")
    digest = hashlib.sha256((path.parent / p["history"]["path"]).read_bytes()).hexdigest()
    if digest != p["history"]["sha256"]:
        raise K168Error("歷史檔 hash 唔夾")
    if not asof <= created or not manifest["created"] <= created <= now:
        raise K168Error("預測要喺快照之後、決定之前出，歷史檔要再早")
    return {"games": p["games"], "sources": {"new_model": {"asof": created.isoformat(), "sha256": hashlib.sha256(raw).hexdigest()},
                                             "new_model_history": {"asof": asof.isoformat(), "sha256": digest}}, "created": created}


def _forecasts(rows, ids, created):
    """→ ID → 預測。賽前有盤嘅球員個個都要喺名單度；預測唔到要寫原因，唔准靜靜唔見咗。

    呢條係防賽後選樣：舊砌檔程式先篩「實際有上陣」先出預測，臨場冇上陣嗰啲會無聲消失。
    """
    out = {}
    for r in rows:
        pid = r["player_id"]
        if not isinstance(pid, str) or not pid or pid in out:
            raise K168Error("預測名單嘅球員 ID 要係字串兼唔重複")
        if not r.get("no_prediction_reason"):
            if not isinstance(r.get("distributions"), dict) or not r["distributions"]:
                raise K168Error(f"{pid} 冇預測分佈，要寫明原因")
            asof = [_time(r["inputs_asof"].get(n), f"{pid} {n} asof") for n in INPUTS]
            if max(asof) > created:
                raise K168Error(f"{pid} 有輸入遲過預測")
        out[pid] = r
    gone = sorted(p for p, pid in ids.items() if pid and pid not in out)
    if gone:
        raise K168Error("預測名單漏咗賽前有盤嘅球員：" + "、".join(gone))
    for player, pid in ids.items():
        if pid and player_name_key(out[pid].get("player") or "") != player_name_key(player):
            raise K168Error("預測球員名同賽前名單唔夾")
    return out


def _key(player_id, stat, line):
    return f"{player_id}~{stat}~{float(line):g}"


def seal_game(freeze, manifest, tag, snap, predictions, decision):
    """一場三張單：正式全池 A、共同池 A、共同池 B。由 `seal_day` 叫。

    冇 ID、冇新模型分佈嘅腳兩邊都唔入共同池，但照留喺 `dropped`、照結算。冇上陣嘅腳一樣留低，賽後先算作廢。
    """
    day, tip, legs, frozen, player_ids = manifest["day"], snap["tip"], snap["legs"], snap["frozen"], snap["player_ids"]
    _after_registration(day, freeze)
    sources = {**snap["sources"], **predictions["sources"]}
    latest = max(_time(s["asof"], f"{n} asof") for n, s in sources.items())
    _check_times(day, latest, decision, tip)
    ids = [v for v in player_ids.values() if v]
    if len(set(ids)) != len(ids):
        raise K168Error("兩個球員用同一個 ID")
    if tag not in predictions["games"]:
        raise K168Error("預測檔冇呢場")
    forecast = _forecasts(predictions["games"][tag], player_ids, predictions["created"])
    needs_s4 = freeze["candidate"] != "market_new"         # 市場＋新模型根本唔用 p_s4
    candidates, dropped, new = [], [], {}
    for l in legs:
        frozen_key, pid = (l.player, MARKET[l.stat], l.line), player_ids.get(l.player)
        row = forecast.get(pid) or {}
        minutes = row.get("minutes")
        if minutes is not None and (isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not math.isfinite(minutes) or not 0 < minutes <= 48):
            raise K168Error("預計上陣時間無效")
        p, pmf = frozen.get(frozen_key), (row.get("distributions") or {}).get(l.stat)
        # 正式 return_selection 冇機率嗰啲腳本身都唔會用，所以唔當「新模型令佢消失」
        why = ("冇正式機率" if p is None else "冇球員 ID" if not pid else "冇新模型預測" if row.get("no_prediction_reason") or pmf is None
               else "冇 p_s4" if needs_s4 and l.p_s4 is None else "冇預計上陣時間" if not row.get("minutes") else None)
        base = {"key": _key(pid or "?" + l.player, l.stat, l.line), "player_id": pid, "player": l.player, "team": l.team,
                "stat": l.stat, "line": l.line}
        if why:
            dropped.append({**base, "reason": why})
            continue
        new[frozen_key] = round(blend(freeze, l.stat, l.price, l.p_s4, tail(pmf, l.line)), PRECISION)
        candidates.append({**base, "price": l.price, "p_current": p, "p_new": new[frozen_key],
                           "a_formula": l.live_formula, "minutes_pred": float(row["minutes"])})
    if len({c["key"] for c in candidates + dropped}) != len(legs):
        raise K168Error("候選腳重複")
    shared = [l for l in legs if (l.player, MARKET[l.stat], l.line) in new]

    def ticket(pool, probability):
        # 正式 return_selection 缺值會靜靜用返 leg.p_final；呢度要求每條腳都有自己嗰邊嘅機率
        if any((l.player, MARKET[l.stat], l.line) not in probability for l in pool):
            raise K168Error("有腳冇呢一邊嘅機率，唔准用另一邊頂上")
        combo = choose(pool, LEGS, snap["phase"], probability)
        if not combo:
            return None
        out = [{"key": _key(player_ids.get(l.player) or "?" + l.player, l.stat, l.line), "player": l.player, "team": l.team,
                "stat": l.stat, "market": MARKET[l.stat], "line": l.line, "side": "over", "price": l.price,
                "p": probability[l.player, MARKET[l.stat], l.line]} for l in combo]
        return {"id": "|".join(sorted(x["key"] for x in out)), "legs": out}

    body = {"rule": "k168", "date": day, "game": tag, "phase": snap["phase"], "decision_at": decision.isoformat(),
            "tip_at": tip.isoformat(), "inputs_asof": latest.isoformat(), "sources": sources, "freeze_sha": _sha(freeze),
            "model_version": freeze["model_version"], "candidates": candidates, "dropped": dropped,
            "tickets": {"formal": ticket(legs, frozen), "current": ticket(shared, frozen), "new": ticket(shared, new)}}
    return {**body, "sha": _sha(body)}


def seal_day(freeze, folder, predictions, root, clock=lambda: datetime.now(timezone.utc)):
    """整晚一次過封入同一個檔：快照清單每一場都有封印或者封唔到嘅原因，之後少一場都會見到。第一次寫咗就算。"""
    check_freeze(freeze, pilot=True)
    now = clock()
    manifest = load_manifest(folder, now)
    _after_registration(manifest["day"], freeze)
    forecast = load_predictions(predictions, freeze, manifest, now)
    games = {tag: {"skipped": "快照已封鎖呢場"} for tag in manifest["blocked"]}
    for tag in manifest["tags"]:
        if tag not in games:
            games[tag] = {"seal": seal_game(freeze, manifest, tag, load_snapshot(folder, manifest, tag), forecast, now)}
    return _write_day(root, freeze, manifest["day"], games, decision_at=now.isoformat(), manifest_sha256=manifest["sha256"])


def skip_day(freeze, root, day, reason, clock=lambda: datetime.now(timezone.utc)):
    """冇賽事或者嗰晚封唔到，都要留低一日；唔可以靜靜跳過。"""
    check_freeze(freeze, pilot=True)
    if not isinstance(reason, str) or not reason.strip():
        raise K168Error("要寫原因")
    now = clock()
    _after_registration(day, freeze)
    if now < _window(day)[0]:
        raise K168Error("未到封印時間，唔可以跳過")
    return _write_day(root, freeze, day, {}, reason=reason, written_at=now.isoformat())


def _write_day(root, freeze, day, games, **extra):
    body = {"date": day, "freeze_sha": _sha(freeze), "games": games, **extra}
    saved = write_once(Path(root) / f"{day}.day.json", {**body, "sha": _sha(body)})
    if saved.get("date") != day or saved.get("freeze_sha") != body["freeze_sha"]:
        raise K168Error("已有日檔唔屬於呢份登記")
    return saved


def write_once(path, value):
    """原子新檔；已經有就用返舊嗰份，內容唔同都唔覆寫。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".k168-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(value, out, ensure_ascii=False, sort_keys=True, allow_nan=False)
            out.flush()
            os.fsync(out.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            pass
    finally:
        os.unlink(tmp)
    return json.loads(path.read_text(encoding="utf-8"))


# --- 報價 ---------------------------------------------------------------------
def _valid(price):
    return isinstance(price, (int, float)) and not isinstance(price, bool) and math.isfinite(price) and price > 1


def first_quote(seal, quotes, ticket):
    """→ (狀態, 價, 時間)。決定後 90 分鐘內、開賽前第一個有效價；低過 2 倍就定咗，唔會等到有靚價。"""
    if ticket is None:
        return "no_candidate", None, None
    decision, tip = _time(seal["decision_at"], "decision_at"), _time(seal["tip_at"], "tip_at")
    pending = {q["request_id"] for q in quotes if q.get("ticket") == ticket["id"] and q.get("request_state") == "started"}
    pending -= {q["request_id"] for q in quotes if q.get("ticket") == ticket["id"] and q.get("request_state") == "finished"}
    if pending:
        return "quote_uncertain", None, None
    good = []
    for q in quotes:
        if q["seal_sha"] != seal["sha"]:
            raise K168Error("報價唔屬於呢份封印")
        if q.get("request_state") == "started":
            continue
        at = _time(q["received_at"], "received_at")
        if q["ticket"] == ticket["id"] and _valid(q["price"]) and decision <= at <= decision + WINDOW and at < tip:
            good.append((at, q["price"]))
    if not good:
        return "quote_failed", None, None
    at = min(x[0] for x in good)
    prices = {p for t, p in good if t == at}
    if len(prices) != 1:
        raise K168Error("同一張單同一刻有兩個價")
    price = prices.pop()
    return ("ok" if price >= MIN_SGM_PRICE else "below_2"), price, at


def quote_open(seal, path, ask, clock=lambda: datetime.now(timezone.utc)):
    """未有有效價嘅單同時各問一次，同一張單只問一次。之後可以再叫，直到 90 分鐘完。ask(legs) → 價，或者拋錯。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    decision, tip = _time(seal["decision_at"], "decision_at"), _time(seal["tip_at"], "tip_at")

    def one(ticket):
        asked = clock()
        try:
            price, error = ask(ticket["legs"]), None
            if not _valid(price):
                price, error = None, "冇有效價"
        except Exception as exc:  # noqa: BLE001 — 外部報價錯只記類別，唔可以令另一張單冇得問
            price, error = None, type(exc).__name__
        return {"seal_sha": seal["sha"], "ticket": ticket["id"], "asked_at": asked.isoformat(),
                "received_at": clock().isoformat(), "price": price, "error": error}

    with path.open("a+", encoding="utf-8") as log:
        fcntl.flock(log, fcntl.LOCK_EX)
        log.seek(0)
        quotes = [json.loads(line) for line in log if line.strip()]
        now = clock()
        tickets = {t["id"]: t for t in seal["tickets"].values() if t}.values()
        todo = [t for t in tickets if first_quote(seal, quotes, t)[0] == "quote_failed"]
        if not todo or not decision <= now <= decision + WINDOW or now >= tip:
            return quotes
        requests = {t["id"]: os.urandom(16).hex() for t in todo}
        def append(row):
            log.write(json.dumps(row, ensure_ascii=False) + "\n")
            log.flush()
            os.fsync(log.fileno())
            quotes.append(row)
        for t in todo:
            append({"seal_sha": seal["sha"], "ticket": t["id"], "request_id": requests[t["id"]], "request_state": "started"})
        with ThreadPoolExecutor(len(todo)) as pool:
            futures = {pool.submit(one, t): t for t in todo}
            for future in as_completed(futures):
                row = future.result()
                row.update(request_id=requests[futures[future]["id"]], request_state="finished")
                append(row)
    return quotes


def close_day(root, day, clock=lambda: datetime.now(timezone.utc)):
    """報價窗完咗先收數，逐場鎖住報價內容。之後再補嘅報價會令判決停。"""
    root = Path(root)
    record = json.loads((root / f"{day}.day.json").read_text(encoding="utf-8"))
    now, sealed = clock(), {tag: g for tag, g in record["games"].items() if "seal" in g}
    if sealed and now <= _time(record["decision_at"], "decision_at") + WINDOW:
        raise K168Error("報價窗未完，唔可以收數")
    quotes = {}
    for tag in sealed:
        path = root / f"{day}.{tag}.quotes.jsonl"
        with path.open("a+", encoding="utf-8") as log:       # 等埋仲問緊價嗰個寫完
            fcntl.flock(log, fcntl.LOCK_EX)
            log.seek(0)
            quotes[tag] = _sha([json.loads(line) for line in log if line.strip()])
    return write_once(root / f"{day}.closed.json", {"day_sha": record["sha"], "closed_at": now.isoformat(), "quotes": quotes})


# --- 結算同回報 ----------------------------------------------------------------
def check_result(seal, result):
    """賽果要遲過開賽，兼夾齊封印入面每一條腳（包括共同池剔走嗰啲）。冇上陣要寫 void，漏咗唔會當冇事。"""
    if result["seal_sha"] != seal["sha"]:
        raise K168Error("賽果唔屬於呢份封印")
    if _time(result["settled_at"], "settled_at") <= _time(seal["tip_at"], "tip_at"):
        raise K168Error("結算時間早過開賽")
    legs = {c["key"]: c for c in seal["candidates"] + seal["dropped"]}
    if set(result["outcomes"]) != set(legs):
        raise K168Error("賽果同封印嘅腳唔齊；冇上陣都要寫 void")
    for key, out in result["outcomes"].items():
        pid = legs[key]["player_id"]
        played = result["minutes"].get(pid) if pid else None
        if out not in ("hit", "miss", "void", "unresolved"):
            raise K168Error("賽果唔認得")
        if played is not None and (isinstance(played, bool) or not isinstance(played, (int, float)) or not math.isfinite(played) or played < 0):
            raise K168Error(f"{pid} 上陣時間無效")
        if out in ("hit", "miss") and pid and (played is None or played <= 0):
            raise K168Error(f"{pid} 有賽果但冇有效上陣時間（ID 要用字串）")
        if out == "void" and pid and played != 0:
            raise K168Error(f"{pid} 有上陣或者冇資料；作廢需要已核實零分鐘")
    groups = {}
    for key, outcome in result["outcomes"].items():
        leg = legs[key]
        if leg.get("player_id") and leg.get("stat") and outcome in ("hit", "miss"):
            groups.setdefault((leg["player_id"], leg["stat"]), []).append((leg["line"], outcome))
    for lines in groups.values():
        if any(low <= high for low, outcome in lines if outcome == "miss"
               for high, higher_outcome in lines if higher_outcome == "hit"):
            raise K168Error("同一球員項目嘅賽果線互相矛盾")


def state(ticket, result):
    """同正式 `nba_bonus_sgm.settle_pick` 一樣：有腳冇上陣 = 成張退回。"""
    got = [((result or {}).get("outcomes") or {}).get(x["key"]) for x in ticket["legs"]]
    if "void" in got:
        return "void"
    if any(x not in ("hit", "miss") for x in got):
        return "pending"
    return ("win", "one_miss", "loss", "loss")[got.count("miss")]


def money(what, price):
    if what == "void":
        return dict.fromkeys(MONEY, 0.0)
    return {"plain": profit(what, price), "refund": profit(what, price, REFUND),
            "bonus_bet": price - 1 if what == "win" else 0.0}


def values(p3, p2, price):
    return {"plain": expected_value(p3, price), "refund": expected_value(p3, price, p2, REFUND), "bonus_bet": (price - 1) * p3}


def bootstrap(days, change, draws=DRAWS, seed=SEED, weights=None):
    """按比賽日成對重抽，比率 = 差額總和 ÷ 對數。weights 只供模擬重用同一組抽樣。"""
    _, inv = np.unique(np.asarray(days), return_inverse=True)
    total, count = np.bincount(inv, change), np.bincount(inv)
    if weights is None:
        weights = day_weights(len(count), draws, seed)
    s = (weights @ total) / (weights @ count)
    lo, hi = np.percentile(s, [2.5, 97.5])
    return {"mean": float(np.sum(change) / len(inv)), "ci95": [float(lo), float(hi)], "days": len(count), "n": len(inv)}


def day_weights(n, draws=DRAWS, seed=SEED):
    return np.random.default_rng(seed).multinomial(n, np.full(n, 1 / n), draws).astype(float)


# --- 相關（只報，唔用嚟重排腳） ----------------------------------------------------
def history_correlation(rows, before):
    """只用 `before` 之前已結算嘅舊賽事。未夠最低歷史 → None，用獨立估計並標明。兩邊用同一個估計。"""
    days = defaultdict(list)
    for r in rows:
        if r["result"] and _time(r["result"]["settled_at"], "settled_at") < before:
            for c in r["seal"]["candidates"]:
                out, actual = r["result"]["outcomes"].get(c["key"]), r["result"]["minutes"].get(c["player_id"])
                if out in ("hit", "miss") and actual and 0 < c["p_current"] < 1:
                    days[r["seal"]["date"]].append((r["seal"]["game"], c["player_id"], c["team"], c["stat"], c["p_current"],
                                                    out, float(actual), c["minutes_pred"]))
    if len(days) < CORR_DAYS:
        return None
    moments = []
    for day in sorted(days):
        game, player, team, stat, p, out, actual, predicted = map(np.array, zip(*days[day]))
        d = {"game": game, "player": player, "team": team, "stat": stat, "outcome": out, "y": (out == "hit").astype(float),
             "minutes_actual": actual, "minutes_pred": predicted}
        moments.append(mix_sgm._day_moments(d, p, range(len(p))))
    m = {k: sum(x[k] for x in moments) for k in moments[0]}
    if m["mn"][1:].min() < CORR_PAIRS:
        return None
    try:
        with np.errstate(divide="ignore", invalid="ignore"):
            c = mix_sgm.correlation(m)
    except mix_sgm.InputError:
        return None
    keep = m["mn"] / (m["mn"] + CORR_SHRINK)           # 向 0 收縮：對數越少收得越多
    return {**c, "minutes": c["minutes"] * np.r_[1, keep[1:]], "rest": c["rest"] * np.r_[1, keep[1:]]}


def joint(ticket, corr):
    legs = [SimpleNamespace(player=x["player"], team=x["team"], stat=x["stat"], p_final=x["p"]) for x in ticket["legs"]]
    return mix_sgm.joint(legs, corr) if corr else independent([l.p_final for l in legs])[:2]


# --- 評估 ---------------------------------------------------------------------
def _expand(freeze, days, pilot=False):
    """→ (已收數場次, 停喺邊)。由登記後第一晚起逐日連續計，中間缺日或者未收數就停喺嗰度，唔會跳過去判。"""
    check_freeze(freeze, pilot)
    out, records = [], []
    expected = _time(freeze["registered_at"], "registered_at").astimezone(SYDNEY).date()
    for d in days:
        r = d["day"]
        if r["sha"] != _sha({k: v for k, v in r.items() if k != "sha"}) or r["freeze_sha"] != _sha(freeze):
            raise K168Error("封印改過，或者唔係呢份登記")
        _after_registration(r["date"], freeze)
        expected += timedelta(days=1)
        while True:
            try:
                _after_registration(expected.isoformat(), freeze)
                break
            except K168Error:
                expected += timedelta(days=1)
        name = expected.isoformat()
        if r["date"] != name:
            if r["date"] < name:
                raise K168Error("日期重複或者次序錯誤")
            return out, f"{name} 冇封存紀錄", records
        records.append(r)
        record, closed = d["day"], d["closed"]
        sealed = {tag: g["seal"] for tag, g in record["games"].items() if "seal" in g}
        if set(d["quotes"]) - set(sealed) or set(d["results"]) - set(sealed):
            raise K168Error("有報價或者賽果唔屬於封存清單")
        if not sealed:          # 冇賽事或者成晚封唔到：冇報價好收，原因已經喺紀錄
            continue
        if closed is None:
            return out, f"{name} 未收數", records
        if closed["day_sha"] != record["sha"] or closed["quotes"] != {t: _sha(d["quotes"].get(t, [])) for t in sealed}:
            raise K168Error(f"{name} 收數之後報價改過")
        if _time(closed["closed_at"], "closed_at") <= _time(record["decision_at"], "decision_at") + WINDOW:
            raise K168Error("報價窗未完就收數")
        for tag, s in sorted(sealed.items()):
            if s["sha"] != _sha({k: v for k, v in s.items() if k != "sha"}) or s["freeze_sha"] != record["freeze_sha"]:
                raise K168Error("封印改過，或者唔係呢份登記")
            if (s["date"], s["game"], s["decision_at"]) != (name, tag, record["decision_at"]):
                raise K168Error("封印同當日清單唔夾")
            _check_times(name, *(_time(s[n], n) for n in ("inputs_asof", "decision_at", "tip_at")))
            result = d["results"].get(tag)
            if result:
                check_result(s, result)
            tickets = {}
            for role in ROLES:
                t = s["tickets"][role]
                status, price, at = first_quote(s, d["quotes"].get(tag, []), t)
                tickets[role] = {"status": status, "price": price, "quoted_at": at, "ticket": t}
                if status == "ok":
                    tickets[role]["state"] = state(t, result)
            out.append({"date": name, "seal": s, "result": result, "tickets": tickets})
        if not pilot and judgment_day(out, freeze["n_pairs"], freeze["min_days"]):
            return out, None, records
    return out, None, records


def is_pair(g, a="current", b="new"):
    return g["tickets"][a]["status"] == g["tickets"][b]["status"] == "ok"


def judgment_day(games, n_pairs, min_days):
    """第一日同時夠對數同日數。只睇有冇合資格真報價，唔睇賽果，所以揀唔到停喺邊。"""
    pairs, days = 0, set()
    for day in sorted({g["date"] for g in games}):
        today = sum(is_pair(g) for g in games if g["date"] == day)
        pairs += today
        days |= {day} if today else set()
        if pairs >= n_pairs and len(days) >= min_days:
            return day
    return None


def _paid(t, kind):
    return money(t["state"], t["price"])[kind] if t["status"] == "ok" else 0.0


def _formulas(seal):
    """共同池 A 三腳各自用邊條正式公式；唔係 m3 嗰啲，I240 贏 p_ms4 嘅結論搬唔過嚟。"""
    by = {c["key"]: c["a_formula"] for c in seal["candidates"]}
    return [by[x["key"]] for x in seal["tickets"]["current"]["legs"]]


def _difference(games, a="current", b="new", kinds=MONEY):
    if not games:
        return None
    return {k: bootstrap([g["date"] for g in games], np.array([_paid(g["tickets"][b], k) - _paid(g["tickets"][a], k) for g in games]))
            for k in kinds}


def _arm(tickets, days):
    live = [(t, d) for t, d in zip(tickets, days) if t["state"] != "void"]
    out = {"tickets": len(tickets), "void": len(tickets) - len(live)}
    if live:
        out.update(hit=float(np.mean([t["state"] == "win" for t, _ in live])),
                   one_miss=float(np.mean([t["state"] == "one_miss" for t, _ in live])),
                   price=float(np.mean([t["price"] for t, _ in live])),
                   returns={k: bootstrap([d for _, d in live], np.array([_paid(t, k) for t, _ in live])) for k in MONEY})
    return out


def _calibration(tickets):
    live = [t for t in tickets if t["state"] != "void"]
    if not live:
        return None
    hit = np.array([[t["state"] == "win", t["state"] == "one_miss", t["state"] == "loss"] for t in live], float)
    out = {"actual": hit[:, :2].mean(0).round(4).tolist(), "used_independent_fallback": sum(not t["correlated"] for t in live)}
    for name in ("joint", "independent"):
        p = np.array([(*t[name], 1 - sum(t[name])) for t in live])
        out[name] = {"predicted": p[:, :2].mean(0).round(4).tolist(),
                     "log_loss": float(-(hit * np.log(np.clip(p, 1e-6, 1))).sum(1).mean())}
    return out


def _nightly(games, promo_days):
    """每晚一張：全晚共同截止 = 決定後 90 分鐘。各自由自己有真價嘅單入面揀連退款 EV 最高，唔限雙方都有價嘅場。"""
    out, skipped = [], Counter()
    for day in sorted({g["date"] for g in games}):
        tonight = [g for g in games if g["date"] == day]
        if promo_days is not None and day not in promo_days:
            skipped["當日冇退款推廣"] += 1
            continue
        if len({g["seal"]["decision_at"] for g in tonight}) != 1:
            skipped["當晚唔係同一個決定時間"] += 1
            continue
        if min(_time(g["seal"]["tip_at"], "tip_at") for g in tonight) <= _time(tonight[0]["seal"]["decision_at"], "decision_at") + WINDOW:
            skipped["共同截止之前已有開賽"] += 1
            continue
        best = {}
        for a in ("current", "new"):
            ok = [g["tickets"][a] for g in tonight if g["tickets"][a]["status"] == "ok"]
            best[a] = max(ok, key=lambda t: (values(*t["joint"], t["price"])["refund"], t["ticket"]["id"])) if ok else {"status": "none"}
        if any(t["status"] != "ok" for t in best.values()):
            skipped["有一邊成晚冇單"] += 1
            continue
        out.append({"date": day, "tickets": best})
    return {"nights": len(out), "skipped": dict(skipped), "new_minus_current": _difference(out),
            "arms": {a: _arm([g["tickets"][a] for g in out], [g["date"] for g in out]) for a in ("current", "new")}}


def evaluate(freeze, days, promo_days=None):
    """未夠數或者未結算只報進度，唔出任何賺蝕數字，避免邊睇邊等。"""
    games, held, records = _expand(freeze, days)
    pairs = [g for g in games if is_pair(g)]
    progress = {"pairs": len(pairs), "need_pairs": freeze["n_pairs"], "days": len({g["date"] for g in pairs}), "need_days": freeze["min_days"]}
    stop = judgment_day(games, freeze["n_pairs"], freeze["min_days"])
    if stop is None:
        return {"verdict": None, "why": held or "未夠數", "progress": progress}
    games = [g for g in games if g["date"] <= stop]
    # 正式全池只係旁報：佢有腳查唔到賽果，唔可以拖住主判
    if any(g["result"] is None or g["tickets"][a].get("state") == "pending" for g in games for a in ("current", "new")):
        return {"verdict": None, "why": "判決樣本未結算齊", "progress": progress}
    for g in games:
        corr = history_correlation(games, _time(g["seal"]["decision_at"], "decision_at"))
        for t in g["tickets"].values():
            if t["status"] == "ok":
                t["joint"], t["correlated"] = joint(t["ticket"], corr), corr is not None
                t["independent"] = independent([x["p"] for x in t["ticket"]["legs"]])[:2]
    pairs = [g for g in games if is_pair(g)]
    main = _difference(pairs, kinds=("plain",))["plain"]
    lo, hi = main["ci95"]
    verdict = "支持新揀法" if lo > 0 else "支持現行" if hi < 0 else "未分到，維持現行"
    pair_days = [g["date"] for g in pairs]
    arms = {a: _arm([g["tickets"][a] for g in pairs], pair_days) for a in ("current", "new")}
    own = (arms["new"].get("returns") or {}).get("plain")
    formal = [g for g in games if is_pair(g, "formal", "current")]
    settled = [g for g in formal if g["tickets"]["formal"]["state"] != "pending"]
    return {
        "verdict": verdict, "judged_to": stop, "progress": progress, "primary_plain_new_minus_current": main,
        "note": "新揀法自己仍然蝕：只係減少虧損，唔係盈利" if verdict == "支持新揀法" and own and own["mean"] <= 0 else None,
        "report_only": {
            "every_pair": {"new_minus_current": _difference(pairs, kinds=("refund", "bonus_bet")), "arms": arms,
                           "same_ticket": sum(g["tickets"]["current"]["ticket"]["id"] == g["tickets"]["new"]["ticket"]["id"] for g in pairs)},
            "every_game_no_ticket_is_zero": _difference(games),
            "formal_pool_minus_shared_pool": {
                "games_formal_only": sum(g["tickets"]["formal"]["ticket"] is not None and g["tickets"]["current"]["ticket"] is None for g in games),
                "changed": sum((g["tickets"]["formal"]["ticket"] or {}).get("id") != (g["tickets"]["current"]["ticket"] or {}).get("id") for g in games),
                "difference": _difference(settled, "current", "formal"), "formal_unresolved": len(formal) - len(settled),
                "dropped_legs": dict(Counter(x["reason"] for g in games for x in g["seal"]["dropped"]))},
            "one_a_night_if_always_promo": _nightly(games, None),
            "one_a_night_real_promo": _nightly(games, promo_days) if promo_days is not None else "未有可靠推廣紀錄，唔報",
            "status": {a: dict(Counter(g["tickets"][a]["status"] for g in games)) for a in ROLES},
            "a_formula_of_chosen_legs": dict(Counter(f for g in games if g["tickets"]["current"]["ticket"] for f in _formulas(g["seal"]))),
            "not_sealed": {"games": dict(Counter(g["skipped"] for r in records for g in r["games"].values() if "skipped" in g)),
                           "days": dict(Counter(r["reason"] for r in records if "reason" in r))},
            # 成段一條作廢都冇 = 好可能有人賽後剔走咗冇上陣嘅球員
            "candidate_legs_void": sum(v == "void" for g in games for v in g["result"]["outcomes"].values()),
            "one_sided": sum((g["tickets"]["current"]["status"] == "ok") != (g["tickets"]["new"]["status"] == "ok") for g in games),
            "calibration": {a: _calibration([g["tickets"][a] for g in games if g["tickets"][a]["status"] == "ok"]) for a in ("current", "new")}}}


def load(root):
    root = Path(root)
    read = lambda path: json.loads(path.read_text(encoding="utf-8")) if path.exists() else None  # noqa: E731
    for path in sorted(root.glob("*.day.json")):
        day = path.name[:-len(".day.json")]
        quotes = {p.name[len(day) + 1:-len(".quotes.jsonl")]: [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
                  for p in root.glob(f"{day}.*.quotes.jsonl")}
        results = {p.name[len(day) + 1:-len(".result.json")]: read(p) for p in root.glob(f"{day}.*.result.json")}
        yield {"day": read(path), "closed": read(root / f"{day}.closed.json"), "quotes": quotes, "results": results}


def judge(root, freeze, promo_days=None):
    """一次過判。判過就永遠返舊答案。"""
    verdict = Path(root) / "verdict.json"
    if verdict.exists():
        check_freeze(freeze)
        existing = json.loads(verdict.read_text(encoding="utf-8"))
        if existing.get("freeze_sha") != _sha(freeze):
            raise K168Error("判決唔屬於呢份登記")
        return existing
    out = evaluate(freeze, load(root), promo_days)
    return write_once(verdict, {**out, "freeze_sha": _sha(freeze)}) if out["verdict"] else out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="K168 判決（登記之後先用得）")
    ap.add_argument("root")
    ap.add_argument("freeze")
    args = ap.parse_args()
    try:
        print(json.dumps(judge(args.root, json.loads(Path(args.freeze).read_text(encoding="utf-8"))), ensure_ascii=False, indent=1))
    except K168Error as exc:
        raise SystemExit(f"停：{exc}")
