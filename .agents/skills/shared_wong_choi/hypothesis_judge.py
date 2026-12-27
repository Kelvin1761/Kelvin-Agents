#!/usr/bin/env python3
"""假設驗證（自學循環 L3，Kelvin 2026-11-26；設計 docs/plans/2026-11-26-self-learning-loop.md §2 L3／§4，Astra 覆核）。

假設帳 `<WongChoiControl>/learning/hypotheses.jsonl` 入面 state = watching 嘅假設，**只用 born 之後**嘅新數據自動判一次：
  * 樣本（預先寫死）：born 之後（唔包 born 當日）有樣本嘅日子 ≥ MIN_DAYS（30），組別樣本 ≥ max(MIN_N, 功效樣本量)；
    功效樣本量 = 1.5 × p̄(1−p̄)·(2.8/0.03)²：真效應 6pp 時 ~80% 判支持、真效應 0 時 ~80% 判否決（支持要 CI 下限 > 3pp，
    即係要明顯大過 3pp；真效應啱啱 3pp 只有一半機會）。1.5 = 同場相關嘅設計效應。p̄ 只用模型預測（walk-forward 校準會間接
    受早期整體結果影響，但唔係用呢個組別自己嘅結果）—— 太早判會大部分變「未定」再鎖死。
  * 量度：組別入面「模型殘差」= 實際 − 賽前模型機率（賽馬：入頭三、校準機率 walk-forward；NBA：p_final；網球：model_prob_raw），
    按日 cluster bootstrap 95% CI；方向按假設（model_under = 殘差正、model_over = 殘差負）。
  * 判決：CI 全部喺預期方向而且超過 EFFECT（3pp）→ supported；CI 全部唔夠 3pp（包埋反方向）→ rejected；跨 3pp → undecided。
  * **判一次就鎖**（帳入面寫 verdict＋judged_at；之後唔會再判，唔延長窗口）。undecided 唔會重判；要再試就要新假設、新 born。
  * 唔夠數 = 只寫進度（盲：唔報殘差），等下次。
supported → Telegram primary「值得開預先登記 forward 測試」（AU：`au_hypothesis_forward.ARMS` 加一行）；**永遠唔自動改模型**。
每週一喺 Opus 總結之前跑（`review_ai.weekly`）。

    python3 hypothesis_judge.py [--today YYYY-MM-DD] [--telegram]
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import tempfile
from collections import defaultdict
from datetime import date as Date, timedelta
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
RACING = REPO / ".agents" / "skills" / "shared_racing" / "scripts"
for _p in (str(HERE), str(RACING), str(REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MIN_DAYS = 30
MIN_N = {"au": 200, "hkjc": 200, "nba": 300, "tennis": 300}
EFFECT = 0.03
DESIGN_EFFECT = 1.5      # 同場馬／同場波嘅腿互相相關（Sol）：樣本量乘 1.5
BOOT = 2000


def hk_today():
    scripts = REPO / ".agents" / "skills" / "hkjc_racing" / "hkjc_wong_choi_auto" / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from hkjc_racing_engine.live_priors import hk_today as today
    return today()


def control_root() -> Path:
    for var in ("WONGCHOI_CONTROL_STATE_ROOT", "WC_TEST_CONTROL_ROOT"):
        override = os.environ.get(var, "").strip()
        if override:
            return Path(override).expanduser()
    if os.environ.get("PYTEST_CURRENT_TEST"):
        # pytest 跑緊測試而冇設控制根時，唔可以讀寫生產 hypotheses.jsonl
        return Path(tempfile.gettempdir()) / f"wc-hypothesis-judge-pytest-{os.getpid()}"
    return Path.home() / "WongChoiData" / "WongChoiControl"


def ledger_path() -> Path:
    return control_root() / "learning" / "hypotheses.jsonl"


# ---------------------------------------------------------------- 數據（同覆盤同一套組別定義）

def racing_rows(platform: str, since: str, until: str, *, sealed_au_atoms=False, sealed_hkjc_atoms=False) -> list[dict]:
    """sealed_au_atoms：False＝唔驗；True＝驗晒所有封存組別；集合＝只驗呢啲（其餘封存組別剔走，唔使見證）。"""
    from learning_snapshot_observer import observation_batch
    with observation_batch():
        return _racing_rows(platform, since, until, sealed_au_atoms=sealed_au_atoms, sealed_hkjc_atoms=sealed_hkjc_atoms)


def _racing_rows(platform: str, since: str, until: str, *, sealed_au_atoms=False, sealed_hkjc_atoms=False) -> list[dict]:
    """born 之後（since 唔包）到 until 嘅每匹馬：hit3、p_top3、cohorts。同 post_review 同一套機率同組別。"""
    import model_probability as M
    import post_review as PR
    root = M.default_root(platform)
    core = PR._core()
    nxt = (Date.fromisoformat(until) + timedelta(days=1)).isoformat()
    kwargs = {"fail_offline": True} if platform == "au" or (platform == "hkjc" and sealed_hkjc_atoms) else {}
    races, _ = M.collect(platform, root, until=nxt, **kwargs)
    # 假設量緊純引擎嘅偏差：混合排名開咗之後要扣返，唔可以中途換模型（機率同校準都一樣）
    races = M.engine_races([r for r in races if r.get("published_at")])
    wf = M.walk_forward(races, platform)
    # 同校準／覆盤同一份逐場合資格清單（`M.eligible`）
    want = [r for r in M.eligible(races, platform) if since < r["date"] <= until and r["date"] in wf]
    meetings = {r["meeting"] for r in want}
    detail = {}
    snapshots = {}
    for m in M.meeting_list(platform, root):
        if m.name in meetings:
            if platform == "au" and sealed_au_atoms is not False:
                # 新組別唔喺覆盤度計（離線會被吞）；下面按 family 範圍直接由快照驗，離線即拋。
                token = PR._SKIP_NEW_ATOMS.set(True)
                try:
                    got, recon = PR.meeting_detail(platform, m, core, snapshot_out=snapshots)
                finally:
                    PR._SKIP_NEW_ATOMS.reset(token)
                if (recon or {}).get("reason") == "offline":
                    from wongchoi_paths import SnapshotArchiveOffline
                    raise SnapshotArchiveOffline(f"snapshot offline: {m.name}")
            elif platform == "hkjc" and sealed_hkjc_atoms is not False:
                got, recon = PR.meeting_detail(platform, m, core, snapshot_out=snapshots)
                if recon.get("reason") == "offline" and sealed_hkjc_atoms:
                    from wongchoi_paths import SnapshotArchiveOffline
                    raise SnapshotArchiveOffline(f"snapshot offline: {m.name}")
            else:
                got, recon = PR.meeting_detail(platform, m, core)
                if platform == "au" and (recon or {}).get("reason") == "offline":
                    from wongchoi_paths import SnapshotArchiveOffline
                    raise SnapshotArchiveOffline(f"snapshot offline: {m.name}")
            detail.update({(m.name, race, n): v for (race, n), v in got.items()})
    rows = []
    for r in want:
        for x in PR.race_probs(r, wf[r["date"]], platform):
            d = detail.get((r["meeting"], r["race"], x["n"]))
            if d and d.get("rank"):
                row = {"date": r["date"], "y": x["hit3"], "p": x["p_top3"], "cohorts": set(d.get("cohorts") or []),
                       "event_id": f'{platform}|{r["meeting"]}|{r["race"]}|{x["n"]}'}
                if platform == "au" and sealed_au_atoms is not False:
                    row["cohorts"] = verified_quarterly_au_cohorts(
                        row["cohorts"], snapshots.get(r["meeting"]),
                        {"meeting": r["meeting"], "race": int(r["race"]), "horse_no": int(x["n"])},
                        allowed=None if sealed_au_atoms is True else frozenset(sealed_au_atoms))
                if platform == "hkjc" and sealed_hkjc_atoms is not False:
                    row["cohorts"] = verified_quarterly_hkjc_cohorts(
                        row["cohorts"], snapshots.get(r["meeting"]),
                        {"meeting": r["meeting"], "race": int(r["race"]), "horse_no": int(x["n"])},
                        allowed=None if sealed_hkjc_atoms is True else frozenset(sealed_hkjc_atoms))
                if x.get("m_top3") is not None:
                    row["p_mkt"] = x["m_top3"]
                rows.append(row)
    return rows


QUARTERLY_SEALED_AU_ATOMS = frozenset({
    "venue:同場未上過名", "prep:休後第三仗", "trip:大幅縮程",
})

QUARTERLY_SEALED_HKJC_ATOMS = frozenset({
    "draw:1檔", "days:隔 ≤14 日", "days:隔 15–35 日",
    "days:隔 36–89 日", "days:休 ≥90 日",
})


def verified_quarterly_hkjc_cohorts(cohorts, snapshot, key, *, allowed=None):
    """Rebuild enabled HKJC atoms from witnessed, byte-bound prerace evidence."""
    from learning_sealed_extract import validate_sealed_extract
    from learning_snapshot_observer import WitnessOffline
    labels = set(cohorts) - QUARTERLY_SEALED_HKJC_ATOMS
    candidates = QUARTERLY_SEALED_HKJC_ATOMS if allowed is None else QUARTERLY_SEALED_HKJC_ATOMS & frozenset(allowed)
    if not candidates or snapshot is None:
        return labels
    try:
        manifest = (snapshot / 'manifest.json').read_bytes()
        seal = json.loads((snapshot / 'Race_Start_Times.sealed.json').read_bytes())
        names = {f"Race_{key['race']}_Logic.json", 'Race_Start_Times.sealed.json', 'Extraction_Readiness.json'}
        for entry in seal['source'].values():
            name = entry['name']
            if not isinstance(name, str) or Path(name).name != name:
                return labels
            names.add(name)
        sources = {name: (snapshot / name).read_bytes() for name in names}
        ok, _, evidence = validate_sealed_extract(
            'hkjc', None, {'meeting': key['meeting'], 'race': key['race']},
            manifest_bytes=manifest, sources=sources, extractor_id='hkjc-v1')
        if not ok or evidence['observed_at'] is None:
            return labels
        for atom in candidates:
            ok, _, evidence = validate_sealed_extract('hkjc', atom, key, manifest_bytes=manifest,
                                                       sources=sources, extractor_id='hkjc-v1')
            if ok and evidence['observed_at'] is not None:
                labels.add(atom)
    except WitnessOffline:
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return labels


def verified_quarterly_au_cohorts(cohorts, snapshot, key, *, allowed=None):
    """Keep these labels only when the selected snapshot proves each atom.

    allowed：只驗呢啲封存組別（family 用到嘅）；其餘封存組別一律剔走、唔觸發見證，
    所以見證離線唔會阻住冇用新組別嘅 family。"""
    from learning_sealed_extract import verified_au_atoms, AU_NEW_ATOMS
    labels = set(cohorts)
    sealed = QUARTERLY_SEALED_AU_ATOMS | frozenset(AU_NEW_ATOMS)
    present = labels & sealed
    labels -= present
    new_atoms = frozenset(AU_NEW_ATOMS)
    # 舊封存組別：由標籤嚟，要見到先驗；新組別：唔靠覆盤標籤，直接按範圍由快照驗。
    scope = (QUARTERLY_SEALED_AU_ATOMS | new_atoms) if allowed is None else frozenset(allowed)
    candidates = (present & scope - new_atoms) | (scope & new_atoms)
    if not candidates:
        return labels
    return labels | verified_au_atoms(snapshot, key, candidates)


def sports_rows(domain: str, since: str, until: str) -> list[dict]:
    import post_review_sports as S
    trail = (Date.fromisoformat(until) - Date.fromisoformat(since)).days
    rows = S.nba_rows(until, trail)[0] if domain == "nba" else S.tennis_rows(until, trail)
    if domain == "tennis":
        rows = S.tennis_cohort_rows(rows)
    result = []
    for x in rows:
        if since < x["date"] <= until:
            row = {"date": x["date"], "y": x["hit3"], "p": x["p_top3"], "cohorts": set(x["cohorts"])}
            if "featured_cohorts" in x:
                row["cohorts"] = set(x["featured_cohorts"])
                row["featured_snapshot"] = True
            if x.get("key") is not None and x["key"] != "":
                row["event_id"] = f'{domain}|{x["date"]}|{x["key"]}' if domain == "nba" else f'{domain}|{x["key"]}'
            if x.get("m_top3") is not None:
                row["p_mkt"] = x["m_top3"]
            result.append(row)
    return result


def rows_for(domain: str, since: str, until: str, needed=None) -> list[dict]:
    """needed：呢條假設要驗嘅 HKJC 封存組別；None＝驗晒（舊行為），空集＝唔觸發見證。"""
    if domain == "hkjc":
        return racing_rows(domain, since, until,
                           sealed_hkjc_atoms=True if needed is None else frozenset(needed))
    if domain == "au":
        return racing_rows(domain, since, until, sealed_au_atoms=True if needed is None else frozenset(needed))
    return sports_rows(domain, since, until)


# ---------------------------------------------------------------- 判

def cohort_row_allowed(row: dict, conditions) -> bool:
    return not row.get("featured_snapshot") or "featured:精選" in conditions


def judge(h: dict, rows: list[dict], seed: int = 11) -> dict:
    cond = set(h.get("cohort") or [])
    xs = [r for r in rows if cond and cond <= r["cohorts"]
          and cohort_row_allowed(r, cond)]
    by_day = defaultdict(list)
    for r in xs:
        by_day[r["date"]].append(r["y"] - r["p"])
    days, n = len(by_day), len(xs)
    # 預先定功效樣本量（Astra）：80% 功效分辨 3pp，n ≥ p̄(1−p̄)·(2.8/0.03)²；p̄ 只用模型預測（冇睇結果，唔破盲）
    pbar = float(np.mean([r["p"] for r in xs])) if xs else 0.3
    need_n = max(MIN_N.get(h.get("domain"), 300),
                 int(np.ceil(DESIGN_EFFECT * pbar * (1 - pbar) * (2.8 / EFFECT) ** 2)))
    progress = {"days": days, "n": n, "need_days": MIN_DAYS, "need_n": need_n}
    if days < MIN_DAYS or n < need_n:
        return {"state": "watching", "progress": progress}            # 盲：唔報殘差
    keys = sorted(by_day)
    sums = np.array([sum(by_day[d]) for d in keys])
    cnts = np.array([len(by_day[d]) for d in keys])
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(keys), size=(BOOT, len(keys)))
    est = sums[idx].sum(1) / cnts[idx].sum(1)
    sign = 1 if h.get("direction") == "model_under" else -1
    lo, hi = np.quantile(sign * est, [0.025, 0.975])
    mean = float(sign * sums.sum() / cnts.sum())
    if lo > EFFECT:
        verdict = "supported"
    elif hi < EFFECT:
        verdict = "rejected"
    else:
        verdict = "undecided"
    return {"state": verdict, "progress": progress,
            "result": {"directional_resid_pp": round(100 * mean, 2), "ci_pp": [float(100 * lo), float(100 * hi)],
                       "effect_pp": round(100 * EFFECT, 1), "rule": "CI 全部 > 3pp 支持；全部 < 3pp 否決；跨 3pp 未定（判一次就鎖）"}}


def _read_ledger(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _basis(h: dict) -> tuple:
    """計算所用嘅條件；落筆前要核對帳面仍然一樣（retag 可能喺計算期間改咗 cohort／born）。"""
    return (h.get("domain"), tuple(h.get("cohort") or []), h.get("direction"), h.get("born"))


def _effective_state(h: dict) -> str:
    """舊 covered 冇有效 arm（冇 arm／arm 對唔上）當 watching 去判，唔好永遠冇人驗。"""
    if h.get("state") != "covered":
        return h.get("state")
    import review_ai
    return review_ai.effective_state(h)


def run(today: str | None = None, telegram: bool = False, rows_fn=rows_for, ledger: Path | None = None) -> dict:
    """先喺鎖外面計（讀成個窗口要幾分鐘，唔好阻住 review_ai.register），之後攞鎖重讀帳、只更新仲係 watching 嘅。"""
    default_today = today or Date.today().isoformat()
    path = Path(ledger) if ledger is not None else ledger_path()
    if not path.exists():
        return {"judged": [], "watching": 0}
    entries = _read_ledger(path)
    hk_date = today or (hk_today().isoformat() if any(h.get("domain") == "hkjc" for h in entries) else default_today)
    todo = [h for h in entries
            if _effective_state(h) == "watching" and not h.get("judged_at") and str(h.get("born") or "") < (hk_date if h.get("domain") == "hkjc" else default_today)
            and h.get("born")]
    cache: dict[tuple, list] = {}
    updates: dict[str, dict] = {}
    basis: dict[str, tuple] = {}
    snapshot_rows: dict[str, list] = {}
    for h in todo:
        today = hk_date if h.get("domain") == "hkjc" else default_today
        if h.get("domain") == "hkjc":
            needed = frozenset(h.get("cohort") or ()) & QUARTERLY_SEALED_HKJC_ATOMS
        elif h.get("domain") == "au":
            from learning_sealed_extract import AU_NEW_ATOMS
            needed = frozenset(h.get("cohort") or ()) & (QUARTERLY_SEALED_AU_ATOMS | frozenset(AU_NEW_ATOMS))
        else:
            needed = None
        key = (h.get("domain"), h["born"], needed)
        basis[h["id"]] = _basis(h)
        if key not in cache:
            try:
                # 只驗呢條假設用到嘅封存組別：見證離線唔會卡住無關假設。
                cache[key] = (rows_for(h["domain"], h["born"], today, needed=needed)
                              if rows_fn is rows_for and needed is not None
                              else rows_fn(h["domain"], h["born"], today))
            except Exception as exc:  # noqa: BLE001 —— 一個 domain 讀唔到唔阻其他
                updates[h["id"]] = {"last_error": f"{type(exc).__name__}: {exc}", "checked_at": today}
                continue
        out = judge(h, cache[key])
        upd = {"progress": out["progress"], "checked_at": today, "last_ok": today}
        if out["state"] != "watching":
            snapshot_rows[h["id"]] = cache[key]
            upd.update(state=out["state"], result=out["result"], judged_at=today)
        updates[h["id"]] = upd
    lock = open(path.with_suffix(".lock"), "w")
    fcntl.flock(lock, fcntl.LOCK_EX)            # 同 review_ai.register 同一把鎖；入面只做讀寫，好快
    try:
        hyps = _read_ledger(path)
        judged = []
        for h in hyps:
            upd = updates.get(h.get("id"))
            if not upd or _effective_state(h) != "watching" or h.get("judged_at"):
                continue                          # 計緊嗰陣已經俾人改咗 → 唔覆蓋
            if basis.get(h.get("id")) != _basis(h):
                continue                          # 條件（domain／cohort／direction／born）改咗 → 唔寫，下次重算
            if "last_ok" in upd:
                h.pop("last_error", None)
            if upd.get("judged_at"):
                import hashlib
                snapshot = {"version": 1, "id": h["id"], "domain": h["domain"],
                            "born": h["born"], "cohort": h["cohort"], "direction": h["direction"],
                            "judged_at": upd["judged_at"], "result": upd["result"],
                            "progress": upd["progress"], "rows": snapshot_rows[h["id"]]}
                raw = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, allow_nan=False, default=str).encode()
                digest = hashlib.sha256(raw).hexdigest()
                folder = path.parent / "judge_snapshots"
                folder.mkdir(parents=True, exist_ok=True)
                snapshot_path = folder / (digest + ".json")
                if snapshot_path.exists():
                    if hashlib.sha256(snapshot_path.read_bytes()).hexdigest() != digest:
                        raise RuntimeError(f"判決快照內容同檔名 SHA 唔符：{snapshot_path}")
                else:
                    fd, tmp_snapshot = tempfile.mkstemp(dir=folder, prefix=".judge-")
                    try:
                        with os.fdopen(fd, "wb") as out:
                            out.write(raw)
                            out.flush()
                            os.fsync(out.fileno())
                        os.replace(tmp_snapshot, snapshot_path)
                    finally:
                        if os.path.exists(tmp_snapshot):
                            os.unlink(tmp_snapshot)
                upd["evidence_snapshot"] = {"path": str(snapshot_path.relative_to(path.parent.parent)), "sha256": digest}
            h.update(upd)
            if upd.get("judged_at"):
                judged.append(h)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".hypotheses.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("".join(json.dumps(h, ensure_ascii=False) + "\n" for h in hyps))
        os.replace(tmp, path)
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()
    telegram_status = None                      # None = 今次冇要求發／冇嘢要發
    if telegram and judged:
        sys.path.insert(0, str(RACING))
        import racing_telegram as T
        sent = T.send_message(telegram_text(judged), audience="primary")
        telegram_status = sent.get("status") if isinstance(sent, dict) else None
        if not (isinstance(sent, dict) and sent.get("ok") is True and telegram_status == "sent"):
            # judged_at 已寫，下次唔會再發：唔可以當成功靜靜吞咗。
            telegram_status = str(telegram_status or "unconfirmed")
            print(f"假設判定 Telegram 未送出（{telegram_status}）：{', '.join(str(h.get('id')) for h in judged)}",
                  file=sys.stderr)
        supported = {h["id"] for h in judged if h.get("state") == "supported"}
        if supported:
            try:
                if str(HERE) not in sys.path:
                    sys.path.insert(0, str(HERE))
                import learning_decisions
                drafts = []
                for candidate in learning_decisions.dashboard_summary(path.parent.parent)["pending"]:
                    if candidate["id"] not in supported:
                        continue
                    message = learning_decisions.proposal_text(candidate)
                    drafts.append({
                        "id": candidate["id"],
                        "selector": candidate["selector"],
                        "digest": candidate["digest"],
                        "domain": candidate["domain"],
                        "message": message,
                        "status": "draft_not_sent",
                    })
                if drafts:
                    # 唔准真發新嘅研究建議 Telegram，只寫通知草稿／記錄俾總指揮或 UI 處理。
                    draft_path = path.parent / "study_notification_drafts.jsonl"
                    with draft_path.open("a", encoding="utf-8") as dfh:
                        for entry in drafts:
                            dfh.write(json.dumps(entry, ensure_ascii=False, allow_nan=False) + "\n")
                        dfh.flush()
                        os.fsync(dfh.fileno())
            except (OSError, TypeError, KeyError, ValueError, AttributeError) as exc:
                print(f"研究建議通知草稿未完成 ({type(exc).__name__})", file=sys.stderr)
    return {"judged": judged, "watching": sum(1 for h in hyps if _effective_state(h) == "watching"),
            "telegram_status": telegram_status}


def telegram_text(judged: list[dict]) -> str:
    zh = {"supported": "✅ 支持", "rejected": "❌ 否決", "undecided": "➖ 未定"}
    lines = ["研究結果｜只計提出假設後嘅新賽事，唔會自動改模型"]
    for h in judged:
        r = h.get("result") or {}
        lines.append(f"{zh.get(h['state'], h['state'])}｜{h.get('domain')}｜{h.get('title') or h.get('id')}　"
                     f"{r.get('directional_resid_pp')}pp [{(r.get('ci_pp') or [None, None])[0]}, {(r.get('ci_pp') or [None, None])[1]}]"
                     f"（{h['progress']['days']} 日、{h['progress']['n']}）")
    if any(h["state"] == "supported" for h in judged):
        lines.append("有支持嘅項目會另列研究建議。接受後會繼續驗證。")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--today")
    ap.add_argument("--telegram", action="store_true")
    a = ap.parse_args(argv)
    r = run(a.today, a.telegram)
    print(f"判咗 {len(r['judged'])} 個；仲觀察緊 {r['watching']} 個")
    for h in r["judged"]:
        print(f"  {h['id']}: {h['state']} {h.get('result')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
