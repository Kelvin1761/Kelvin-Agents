"""Read-only display of model estimates and paper tickets. Never writes a seal."""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .model_prob_display import REPO, SHARED, _mp, calibrated, calibration_days, frozen_hk_probabilities, load_params
from .race_snapshot import card_version, score_key, score_source

_ERRORS = (OSError, ValueError, TypeError, AttributeError, KeyError, RuntimeError,
           ImportError, ArithmeticError, IndexError, StopIteration)


class UncalibratedModel(ValueError):
    """呢場出分嘅模型未有自己嘅校準；唔准借另一個模型嘅參數補位。"""

    def __init__(self, days, needed):
        super().__init__("insufficient calibration")
        self.days, self.needed = days, needed


def _stamp(value):
    at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if at.utcoffset() is None:
        raise ValueError("missing timezone")
    return at


def _field(race):
    if str(SHARED) not in sys.path:
        sys.path.insert(0, str(SHARED))
    from fixed_q_evidence import _number
    horses = race["horses"]
    field = {_number(h["horse_number"]): h for h in horses}
    if len(field) != len(horses) or any(
        h.get("scratched") or h.get("is_scratched") or h.get("withdrawn") for h in horses
    ):
        raise ValueError("field changed")
    names = {_name(h.get("horse_name")) for h in horses}
    if not field or min(field) < 1 or len(names) != len(field) or "" in names:
        raise ValueError("incomplete identities")
    return field


def _name(text):
    return " ".join(str(text or "").casefold().split())


def _au_scripts():
    scripts = str(REPO / ".agents/skills/au_racing/au_wong_choi_auto/scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)


def _start(race, day, region, venue=None):
    """A late WA meeting can already be tomorrow in Sydney."""
    start = datetime.fromtimestamp(race["start_time"], timezone.utc)
    zones = {"Asia/Hong_Kong"}
    if region == "au":
        _au_scripts()
        from au_venue_state import STATE_TIMEZONES, venue_state_exact
        zone = STATE_TIMEZONES.get(venue_state_exact(venue or ""))
        # For an unknown track accept only a date common to all supported zones.
        zones = {zone} if zone else set(STATE_TIMEZONES.values())
    if {start.astimezone(ZoneInfo(z)).date() for z in zones} != {date.fromisoformat(day)}:
        raise ValueError("meeting day mismatch")
    return start


def _rank_order(field, sealed=None):
    from fixed_q_evidence import _number
    ranks = {n: _number(h["rank"]) for n, h in field.items()}
    if sorted(ranks.values()) != list(range(1, len(field) + 1)):
        raise ValueError("ranking not unique")
    if sealed is not None and any(
        ranks[n] != _number(sealed[str(n)]["python_auto"]["rank"]) for n in field
    ):
        raise ValueError("sealed ranking differs")
    return sorted(ranks, key=ranks.get)


def _gap(field, region):
    from leader_gap import classify_gap
    first, second = _rank_order(field)[:2]
    return {**classify_gap(field[first]["ability_score"], field[second]["ability_score"], region),
            "leader": first, "second": second}


FIT_MAX_AGE_DAYS = 4


def _not_converged(path, key):
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        return saved["status"] == "not_converged" and saved["key"] == list(key)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return False


def au_fit(folder, day):
    """今日嘅校準；朝早未計好就借最近一份（最多四日前），`borrowed_day` 寫明日期。

    重計一次要兩分幾鐘，而逐日校準數幾乎唔變。只作顯示：唔寫檔，封存同紙上紀錄照舊只用當日嗰份。
    """
    root = Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or Path.home() / "WongChoiData/WongChoiControl")
    _au_scripts()
    from au_exotic_probability import _cache_key, _stored_fit
    home, key = root / "au_exotic_lambda", _cache_key(day, Path(folder).parent)
    fit = _stored_fit(home / (day + ".json"), key)
    if fit is not None:
        return fit
    if _not_converged(home / (day + ".json"), key):
        raise ValueError("fit did not converge")      # 計過但唔收斂：唔好靜靜借舊日嗰份扮冇事
    for back in range(1, FIT_MAX_AGE_DAYS + 1):
        old = (date.fromisoformat(day) - timedelta(days=back)).isoformat()
        # 只係日子可以唔同；資料根同 code 指紋一定要同今日一樣
        fit = _stored_fit(home / (old + ".json"), (old, *key[1:]))
        if fit is not None:
            return {**fit, "borrowed_day": old}
    raise ValueError("incompatible fit")


def _au_dist(field, fit, day, mid):
    from ticket_preview import distribution

    ids = sorted(field)
    probs = [field[i]["model_probability"] for i in ids]
    if any(p["top3"] is None for p in probs):
        raise ValueError("blend calibration not ready")
    if not all(p["model_id"] == mid and p["field_n"] == len(ids)
               and date.fromisoformat(p["fit_until"]) < date.fromisoformat(day) for p in probs):
        raise ValueError("model or field changed")
    if len({p["fit_until"] for p in probs}) != 1:
        raise ValueError("mixed calibration")
    win = [float(p["win"]) for p in probs]
    total = sum(win)
    if not math.isclose(total, 1., abs_tol=len(ids) * .00005 + 1e-9):
        raise ValueError("incomplete model probabilities")
    # Published probabilities are rounded to four decimals. Restore unit mass.
    return distribution(ids, [p / total for p in win], [p["top3"] for p in probs], fit, day)


def _hk_dist(race, field, snap, day, start, calibrations, fit):
    """Read current immutable pre-race logic even if a previous ticket seal went stale."""
    mp = _mp()
    from ticket_preview import distribution

    folder, manifest = snap
    if (not manifest["immutable_prediction_snapshot"] or _stamp(manifest["created_at"]) >= start
            or folder.is_symlink()):
        raise ValueError("invalid pre-race snapshot")
    filename = f"Race_{int(race['race_number'])}_Logic.json"
    hashes = [r["sha256"] for r in manifest["files"] if r["name"] == filename]
    raw = (folder / filename).read_bytes()
    if hashes != [hashlib.sha256(raw).hexdigest()]:
        raise ValueError("logic digest mismatch")
    logic = json.loads(raw)
    horses = logic["horses"]
    ids = sorted(field)
    if set(horses) != set(map(str, ids)) or any(
            _name(horses[str(i)]["horse_name"]) != _name(field[i]["horse_name"]) for i in ids):
        raise ValueError("verified snapshot differs from current runners")
    auto = [horses[str(i)]["python_auto"] for i in ids]
    if not all(math.isclose(float(h["ability_score"]), float(field[i]["ability_score"]), abs_tol=.005)
               for i, h in zip(ids, auto)):
        raise ValueError("model or scores differ")
    version = card_version(race)
    if version and score_key(dict(zip(ids, (h["ability_score_raw"] for h in auto)))) != version["key"]:
        raise ValueError("card and snapshot come from different scoring runs")
    effective = mp.effective_model_id(logic)
    params = calibrations.get(effective)
    scores = [float(h["ability_score_raw"]) for h in auto]
    if params is None:
        days = calibration_days(effective)
        if days is not None and days < mp.WARMUP_DAYS:
            if effective == mp.blended_model_id():
                return _hk_frozen_dist(field, horses, ids, scores, day, days, fit)
            raise UncalibratedModel(days, mp.WARMUP_DAYS)
        raise ValueError("no usable calibration for this model")
    probs = calibrated(ids, scores, params, "hkjc", day)
    if set(probs) != set(ids):
        raise ValueError("model probabilities unavailable")
    for i in ids:
        field[i]["model_probability"] = probs[i]
    if not fit or fit["model_id"] != params["model_id"]:
        raise ValueError("no joint calibration")
    try:
        order = _rank_order(field, horses)
    except _ERRORS:
        order = []  # Preserve valid Q/QP probabilities when the triplet ranks cannot be bound.
    return distribution(ids, mp.win_probs(scores, params["beta_win"]),
                        mp.top3_probs(scores, params, "hkjc"), fit, day), order


def _hk_frozen_dist(field, horses, ids, scores, day, days, fit):
    """混合模型未夠暖身：凍結權重獨贏＋折扣 Harville 推組合（唔借純引擎 β）。凍結檔讀唔到 = 校準不足。"""
    from ticket_preview import distribution
    try:
        probs, joint_fit, win, top3 = frozen_hk_probabilities(ids, scores, day, days=days, fit=fit)
    except _ERRORS:
        raise UncalibratedModel(days, _mp().WARMUP_DAYS) from None
    for i in ids:
        field[i]["model_probability"] = probs[i]
    try:
        order = _rank_order(field, horses)
    except _ERRORS:
        order = []
    return distribution(ids, win, top3, joint_fit, day), order


def _hk_quotes(doc, number, dist, field):
    source = doc["races"][number]
    from hkjc_exotic_shadow import matching_field
    if (number in (doc.get("quote_vetoes") or {}) or number in doc.get("failed_races", ())
            or number in doc.get("excluded_races", ())
            or not matching_field(source, field.items())):
        raise ValueError("replaced runner")
    # Keep the old archive visible only when its marginals still match.
    # Ordered Trifecta comes solely from the new model, never the old Trio.
    frozen = doc["prediction"]["races"][number]["pools"]
    same_model = True
    quotes = {}
    for key in ("Q", "QP"):
        expected = {tuple(x["combination"]): x["model_probability"] for x in frozen[key]}
        if (len(expected) != len(frozen[key]) or expected.keys() != dist[key].keys()
                or any(not math.isclose(p, expected[k], rel_tol=1e-9, abs_tol=1e-11)
                       for k, p in dist[key].items())):
            same_model = False
        pool = source["pools"][key]
        # Reuse only the raw verified price snapshot (not a previous selection
        # or its model probability). The field and prices are checked above.
        seal = pool.get("snapshot")
        if not seal:
            continue
        kind = "QIN" if key == "Q" else "QPL"
        prices = seal["snapshot"]["races"][number][kind]["odds"]
        quotes[key] = [{"combination": combo.split(","), "price_captured_at": seal["captured_at"],
                        "odds": price} for combo, price in prices.items()]
    return quotes, _stamp(source["start_at"]), _stamp(doc["sealed_at"]), same_model


def _check_au_field(source, field):
    """All archived probabilities have the same field boundary as a quotation."""
    if str(SHARED) not in sys.path:
        sys.path.insert(0, str(SHARED))
    from fixed_q_evidence import _number
    runners = {_number(r["no"]): _name(r["name"]) for r in source["runners"]}
    if len(runners) != len(source["runners"]) or runners != {i: _name(h["horse_name"]) for i, h in field.items()}:
        raise ValueError("replaced runner")


def _au_quotes(source, field):
    _check_au_field(source, field)
    # There is no supported fixed Duet/QP quotation source. Preserve its
    # model projection without presenting any unsupported price.
    quotes = {"Q": source.get("Q", []), "QP": [], "Trifecta": source.get("Trifecta", [])}
    return quotes, _stamp(source["race_start"]), _stamp(source["sealed_at"])


def _fixed_q_binding(shadow, status):
    """Detect cache drift on the one certified pair without exposing the win book."""
    from fixed_q_evidence import _digest, _number, _time, unique_row
    a, b = status["numbers"]
    if any(type(n) is not int or n <= 0 for n in (a, b)) or a >= b or status.get("diagnostic_only") is not True:
        raise ValueError("invalid verified pair")
    row = unique_row(shadow, (a, b))
    if _time(row["price_captured_at"]) != _time(status["captured_at"]):
        raise ValueError("quote clock changed")
    if status["price"] != row["price"]:
        raise ValueError("quote price changed")
    return _digest({"pool": "Q", "pair": [a, b], "quote": row["quotation_id"], "at": status["captured_at"],
                    "price": row["price"], "market": status.get("market"),
                    "start": shadow["race_start"], "seal": shadow["sealed_at"],
                    "runners": sorted((_number(x["no"]), _name(x["name"])) for x in shadow["runners"])})


def _fixed_q_status(shadow, *, day, venue, number, start, now):
    """Validate the adjacent source against the current meeting and roster."""
    evidence = shadow.get('fixed_q_evidence')
    if not evidence:
        return {'status': 'unverified'}
    if not isinstance(evidence, dict):
        return {'status': 'invalid'}
    if evidence.get('version') != 2:
        return {'status': 'unverified'}
    try:
        if str(SHARED) not in sys.path:
            sys.path.insert(0, str(SHARED))
        from fixed_q_evidence import QUOTE_WINDOW_SECONDS, bound_row, validate
        row = bound_row(shadow, evidence['combo'], evidence.get('quote_id'))
        if _stamp(shadow['race_start']) != start:
            raise ValueError('changed start')
        verified = validate(evidence, shadow, row, day=day, venue=venue,
                            race_number=number)
        quoted = _stamp(evidence['price_captured_at'])
        age = (now - quoted).total_seconds()
        status = {'status': 'stale' if now >= start or age < 0 or age > QUOTE_WINDOW_SECONDS else 'verified',
                  'numbers': list(verified['pair']), 'captured_at': evidence['price_captured_at'],
                  'diagnostic_only': True, 'price': verified['price']}
        # A valid identity alone does not imply a usable full win book.
        try:
            from fixed_q_diagnostic import quote_math
            status['market'] = quote_math(verified['odds'], verified['price'], verified['pair'])
        except _ERRORS:
            pass
        status['binding'] = _fixed_q_binding(shadow, status)
        return status
    except _ERRORS:
        return {'status': 'invalid'}


def _attach_prices(race, field, dist, start, region, doc, model_time=None, *, meta=None, now=None, hk_ranked=()):
    from ticket_preview import preview
    fixed = region == "au"
    key = "au_exotic_shadow" if fixed else "exotic_shadow"
    shadow = race.get(key) or {}
    if (fixed and shadow.get("status") == "ok") or (not fixed and doc):
        try:
            if fixed:
                quotes, original, seal = _au_quotes(shadow, field)
                if original != start:
                    raise ValueError("rescheduled race")
            else:
                quotes, original, seal, unchanged = _hk_quotes(doc, str(race["race_number"]), dist, field)
                if original != start:
                    raise ValueError("rescheduled race")
                seal = max(seal, model_time)
                if not unchanged:
                    race.pop(key, None)
            if fixed:
                meta = meta or {}
                status = shadow.get('fixed_q_status') or {'status': 'unverified'}
                status = dict(status)
                if status.get('status') in ('verified', 'stale'):
                    try:
                        from fixed_q_evidence import QUOTE_WINDOW_SECONDS, _norm
                        instant = now or datetime.now(timezone.utc)
                        age = (instant - _stamp(status['captured_at'])).total_seconds()
                        if (status.get('binding') != _fixed_q_binding(shadow, status)
                                or status['day'] != meta.get('date') or _norm(status['venue']) != _norm(meta.get('venue'))
                                or status['race_number'] != str(race.get('race_number'))
                                or _stamp(status['race_start']) != start):
                            status = {'status': 'invalid'}
                        elif age < 0 or age > QUOTE_WINDOW_SECONDS or instant >= start:
                            status = {'status': 'stale'}
                    except _ERRORS:
                        status = {'status': 'invalid'}
                if status.get('status') not in ('verified', 'stale', 'unverified'):
                    status = {'status': 'invalid'}
                    shadow['fixed_q_status'] = dict(status)
                # Use the same validated row for the Q price, EV and bonus.
                # Other prices remain in the archive, not the preview.
                allowed = []
                if status.get("status") == "verified":
                    from fixed_q_evidence import unique_row
                    allowed = [unique_row(shadow, status["numbers"])]
                output = preview(dist, quotes={**quotes, "Q": allowed},
                                 start=min(start, original), sealed=seal, fixed=True)
                # Never mix stale, unsupported or unbound quotes into an SNR
                # comparison. The only independently paired quote here is Q.
                output['fixed_q_evidence'] = {k: v for k, v in status.items()
                                              if k in ('status', 'numbers', 'captured_at', 'diagnostic_only', 'price')}
                if status['status'] == 'verified' and status.get('market'):
                    p = dist['Q'].get(tuple(status['numbers']))
                    if p is not None and math.isfinite(p) and 0 < p <= 1:
                        output['bonus'] = {'pool': 'Q', 'compared': 1, 'numbers': list(status['numbers']),
                                           'at': status['captured_at'], 'price': status['price'], 'p': p,
                                           'conversion': p * (status['price'] - 1), 'market': status['market']}
            else:
                output = preview(dist, quotes=quotes, start=min(start, original), sealed=seal, fixed=False,
                                 hk_ranked=hk_ranked)
                if not unchanged:
                    output["notice"] = "updated"
            return output
        except _ERRORS:
            race.pop(key, None)
            # Keep the verified current field, without inheriting stale prices,
            # projected outcomes, or identities, even when a number was reused.
            return {**preview(dist, quotes={}, start=start, sealed=None, fixed=fixed, hk_ranked=hk_ranked), "notice": "changed"}
    return preview(dist, quotes={}, start=start, sealed=None, fixed=fixed, hk_ranked=hk_ranked)


QP_MIN_RUNNERS = 7      # 少過七匹馬會唔開位置 Q；歷史核對（qp_live.py）亦冇計


def _parlay_leg(race, field, dist, order, start):
    """位置 Q 一膽兩腳，連中彩機率（同一份頭三分佈計）。"""
    from ticket_preview import qp_banker
    banker, legs = qp_banker(dist["QP"], sorted(field))
    frozen = any((field[n].get("model_probability") or {}).get("basis") == "frozen_weights" for n in field)
    return {"race": int(race["race_number"]), "banker": banker, "legs": legs,
            "score_source": score_source(race), **({"basis": "frozen_weights"} if frozen else {}),
            "start_at": start.isoformat(), "field": [[n, field[n]["horse_name"]] for n in order],
            "qp": [dist["QP"][tuple(sorted((banker, n)))] for n in legs],
            "any": math.fsum(p for k, p in dist["Trifecta"].items() if banker in k and set(legs) & set(k))}


def attach_tickets(meeting, meta, race_data, *, hk_doc=None, hk_snapshots=None, card_races=None):
    """One input per meeting. Isolate malformed cards and clear cached projections."""
    region = str(meta.get("region", "")).lower()
    if region == "australia":
        region = "au"
    day = str(meta.get("date", ""))
    analysts = race_data.get("races_by_analyst") or {}
    folders = getattr(meeting, "folder_paths", None) or {}
    meta.pop("parlay_preview", None)
    if region not in ("au", "hkjc"):
        return
    fit, calibrations, mid, no_fit = None, {}, None, "awaiting_fit"
    try:
        mid = _mp().model_id(region)
        if region == "hkjc":
            daily = str(REPO / ".agents/skills/hkjc_racing/hkjc_daily_auto")
            if daily not in sys.path:
                sys.path.insert(0, daily)
            if hk_doc and hk_doc["meeting"][:10] != day:
                hk_doc = None
            stored = (hk_doc or {}).get("params") or {}
            if not _mp().is_split_calibration(stored):
                stored = {}  # 分拆之前封嘅：校準同聯合擬合都混住兩個模型
            for model in _mp().known_model_ids(region):
                live = load_params(region, model_id=model) or {}
                params = stored if stored.get("model_id") == model else live
                if (params.get("status") != "ok" or params.get("model_id") != model
                        or date.fromisoformat(params["fit_until"]) >= date.fromisoformat(day)):
                    continue
                if live.get("fit_until") == params["fit_until"] and live.get("top2"):
                    params = {**params, "top2": live["top2"]}
                calibrations[model] = params
            fit = (hk_doc or {}).get("fit") if stored else None
        else:
            fit = au_fit(next(iter(folders.values())), day)
    except _ERRORS as exc:
        fit = None
        if "did not converge" in str(exc):
            no_fit = "not_converged"
    for analyst, races in analysts.items():
        leaders, checked = [], 0
        for race in races:
            race.pop("ticket_preview", None)
            race.pop("leader_gap", None)
            if region == "hkjc":
                for h in race.get("horses") or []:
                    h.pop("model_probability", None)
            if race.get("abandoned") or not race.get("horses"):
                race.pop("exotic_shadow", None)
                race.pop("au_exotic_shadow", None)
                continue
            try:
                field = _field(race)
                start = _start(race, day, region, meta.get("venue"))
                try:
                    race["leader_gap"] = _gap(field, region)
                except _ERRORS:
                    pass  # A missing rank need not invalidate calibrated probabilities.
                model_time, hk_ranked = None, ()
                if region == "hkjc":
                    snap = (hk_snapshots or {})[analyst]
                    if Path(folders[analyst]).name[:10] != day:
                        raise ValueError("wrong meeting")
                    model_time = _stamp(snap[1]["created_at"])
                    dist, hk_ranked = _hk_dist(race, field, snap, day, start, calibrations, fit)
                else:
                    if race.get("model_blend"):
                        # 組合折扣參數用純引擎機率擬合，唔可以直接套混合機率：預覽暫停，獨立封存嘅紙上組合照留
                        race["ticket_preview"] = {"unavailable": True, "notice": "blend_uncalibrated"}
                        shadow = race.get("au_exotic_shadow")
                        if isinstance(shadow, dict) and shadow.get("status") == "ok":
                            try:
                                _, original, seal = _au_quotes(shadow, field)
                                kept = original == start and seal < start
                            except _ERRORS:
                                kept = False
                            if not kept:
                                race.pop("au_exotic_shadow", None)
                        continue
                    if fit is None:
                        shadow = race.get("au_exotic_shadow") or {}
                        if datetime.now(timezone.utc) >= start and shadow.get("status") == "ok":
                            _, original, seal = _au_quotes(shadow, field)
                            if original == start and seal < start:
                                # The sealed archive remains readable. An old preview
                                # has no independent proof of its field or prices.
                                race["ticket_preview"] = {"unavailable": True, "notice": "archived"}
                                continue
                        race.pop("au_exotic_shadow", None)
                        race["ticket_preview"] = {"unavailable": True, "notice": no_fit}
                        continue
                    dist = _au_dist(field, fit, day, mid)
                race["ticket_preview"] = _attach_prices(
                    race, field, dist, start, region, hk_doc, model_time, meta=meta, hk_ranked=hk_ranked)
                if region == "au" and fit.get("borrowed_day"):
                    race["ticket_preview"]["borrowed_fit_day"] = fit["borrowed_day"]
                if region == "hkjc":
                    # 頁面只可以照實際評分來源寫：混合冇套用就係原有模型
                    race["ticket_preview"]["score_source"] = score_source(race)
                    if any((h.get("model_probability") or {}).get("basis") == "frozen_weights"
                           for h in race["horses"]):
                        # 組合由凍結權重獨贏推，未為新模型校準：頁面要寫明
                        race["ticket_preview"]["basis"] = "frozen_weights"
                if region == "hkjc" and hk_ranked:
                    # A number can be reused for a reserve. Bind the client-side
                    # six-line comparison to the entire verified field in order.
                    race["ticket_preview"]["hk_field"] = [
                        [n, field[n]["horse_name"]] for n in hk_ranked
                    ]
                    race["ticket_preview"]["hk_race"] = str(race["race_number"])
                    checked += 1
                    if len(field) >= QP_MIN_RUNNERS:
                        leaders.append(_parlay_leg(race, field, dist, hk_ranked, start))
            except UncalibratedModel as exc:
                race.pop("exotic_shadow", None)
                race["ticket_preview"] = {"unavailable": True, "notice": "insufficient_calibration",
                                          "calibration_days": exc.days,
                                          "calibration_days_needed": exc.needed}
            except _ERRORS:
                race.pop("exotic_shadow", None)
                race.pop("au_exotic_shadow", None)
                race["ticket_preview"] = {"unavailable": True}
        # Three legs from one complete card; a partial card would silently swap picks.
        # 小馬場照計入「核對咗」，只係冇位置 Q 可以買，唔會入選。
        runnable = [r for r in races if not r.get("abandoned")]
        numbers = {str(r.get("race_number")) for r in races}
        if (region == "hkjc" and "parlay_preview" not in meta and leaders and checked == len(runnable)
                and numbers == {str(n) for n in range(1, len(races) + 1)}
                and numbers >= {str(n) for n in card_races or ()}):
            from ticket_preview import qp_parlay
            ticket = qp_parlay(leaders)
            if ticket:
                sources = {leg.get("score_source") for leg in ticket["legs"]}
                meta["parlay_preview"] = {**ticket, "analyst": analyst,
                                          "score_source": sources.pop() if len(sources) == 1 else None}
                if any(leg.get("basis") == "frozen_weights" for leg in ticket["legs"]):
                    meta["parlay_preview"]["basis"] = "frozen_weights"
