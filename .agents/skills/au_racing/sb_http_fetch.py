#!/usr/bin/env python3
"""唔開瀏覽器攞 sportsbetform 頁面（curl_cffi），寫落同 `BrowserFetcher` 一模一樣嘅 cache。

**點解而家可以唔使 Chrome**（2026-11-17 實測，同一部機同一個 IP，每版隔 25 秒）：

| 頁面 | curl_cffi | 同瀏覽器 cache 比較 |
|---|---|---|
| `/{meetingId}/{raceId}/` 賽前 | 200 | 往績、馬匹區塊、Speedmap 全部一樣；退出馬仲**新過**22:00 嗰版（API 證實） |
| `/{meetingId}/{raceId}/` 賽後 | 200 | 當日名次／頭馬距離／SP 一樣，所有往績一樣 |
| `/{YYYY-MM-DD}/` 索引頁 | 200 | parse 到 10 個場次（之前記錄係 403） |
| `?view=Speedmap` | 200 | 一樣（除咗夜晚新退出嗰匹） |
| `/Jockey|Trainer/{id}/` | 200 | 13/13 逐格一樣 |
| `/form/<CODE>.html`（API `longFormLink`） | 200 | 往績 1,700/1,705 條逐項一樣 |

`sb_browser_fetch.py` 個表（2026-08-05：curl_cffi 403）當時係真；個站之後放寬咗。所以呢度
**唔假設佢會一直放寬**：撞到任何非 200／攔截頁即刻停低唔重試，同 `BrowserFetcher` 一樣；
`HybridFetcher` 會喺 HTTP 被拒絕嗰刻轉返真 Chrome 做埋今次 run 餘下嘅頁。

唯一唔同：**賠率**。賽事頁嘅賠率由 `OddsAgent.min.js` 填，raw HTML 永遠空（`parse_odds_html`
回 `{}`）。所以每攞一版賽事頁，就經 sportsbet.com.au API（`RacecardWithContext`，同 NBA／網球
一樣嘅 host，從來冇封過）寫一個 **sidecar** `<cache>.odds.json`，格式同 `parse_odds_html` 一樣：
`{馬號: {"Sportsbet-FixedWin": w, "Sportsbet-FixedPlace": p}}`。讀賠率一律經
`claw_sportsbet_form.cached_page_odds()`：HTML 有就用 HTML（瀏覽器路徑），冇先讀 sidecar。
賠率唔入評分（`_write_odds_snapshot` docstring），只係 Formguide Flucs、`Odds.json`、落注同市場警號用。

⚠️ 唔係用嚟繞過偵測：唔改 UA、唔輪換 fingerprint／proxy、唔重試被拒絕嘅頁。
開跑時間（`meta["start"]`）都係 JS 填，但全 repo 冇人讀，所以唔補。
"""
from __future__ import annotations

import json
import hashlib
import os
import re
import sys
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from claw_sportsbet_form import BASE, parse_overview  # noqa: E402
from au_horse_meetings import _au_horse_meetings, active_race_plan  # noqa: E402
from sb_browser_fetch import MIN_BYTES, cache_path, people_lookup_dir  # noqa: E402
from wongchoi_paths import (  # noqa: E402
    atomic_write_text,
    sb_archive_meeting_ids_cache_path,
    sb_archive_meeting_ids_read_path,
)

API = "https://www.sportsbet.com.au/apigw/sportsbook-racing/Sportsbook/Racing/"
_DEFAULT_MEETING_IDS = Path(__file__).resolve().parent / "data" / "sb_archive_meeting_ids.json"
MEETING_IDS = _DEFAULT_MEETING_IDS
RACE_URL = re.compile(r"^" + re.escape(BASE) + r"/(\d{5,7})/(\d{5,9})/$")
TITLE = re.compile(r"<title>\s*([A-Z][A-Za-z' \-]+?)\s+Race\s+(\d+)\s*</title>")
SYDNEY = ZoneInfo("Australia/Sydney")


def odds_sidecar_path(url: str) -> Path:
    return cache_path(url).with_suffix(".odds.json")


def _norm(value) -> str:
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def fixed_win_source(event, day, venue, event_id, race_no, response_at):
    """Preserve the Win or Place evidence returned with an existing racecard.

    Keep the same projection for early analysis and later exotic quotes.
    Never issue a second request or copy the complete response to a dashboard.
    """
    markets = event.get("markets") or []
    def encode(v):
        return json.dumps(v, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"), allow_nan=False).encode("utf-8")
    event_hash = hashlib.sha256(encode(event)).hexdigest()
    projection = {key: event.get(key) for key in ("id", "raceNumber", "startTime")}
    for key in ("statusCode", "status", "isOut", "isSuspended", "isOpen", "isClosed"):
        if key in event:
            projection[key] = event[key]
    projection["markets"] = []
    for market in markets:
        if _norm(market.get("name")) != "winorplace":
            continue
        entries = []
        for selection in market.get("selections") or []:
            item = {key: selection[key] for key in ("runnerNumber", "name", "isOut", "statusCode", "status", "isSuspended", "isOpen", "isClosed") if key in selection}
            item["prices"] = [{key: price[key] for key in ("priceCode", "winPrice", "placePrice") if key in price}
                              for price in (selection.get("prices") or []) if price.get("priceCode") == "L"]
            entries.append(item)
        market_projection = {"name": market.get("name"), "selections": entries}
        for key in ("statusCode", "status", "isOpen", "isSuspended", "isClosed"):
            if key in market:
                market_projection[key] = market[key]
        projection["markets"].append(market_projection)
    return {
        "version": 1, "captured_at": response_at, "date": day,
        "venue": venue, "event_id": str(event_id),
        "race_number": race_no, "source_event_sha256": event_hash,
        "event_sha256": hashlib.sha256(encode(projection)).hexdigest(), "event": projection,
    }


def _parse_topn(event, markets):
    """Isolate optional exotic data from the primary Win/Place prices."""
    result, errors, numbers = {}, [], {}
    try:
        for market in markets:
            if not isinstance(market, dict):
                continue
            for sel in market.get('selections') or []:
                try:
                    if sel.get('name'):
                        numbers.setdefault(_norm(sel['name']), set()).add(int(sel['runnerNumber']))
                except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                    continue
        for market in event.get('srmExoticsMarketList') or []:
            try:
                key = {'top2': 'top2', 'top3': 'top3', 'top4': 'top4'}.get(_norm(market.get('name')))
                if not key:
                    continue
                for sel in market.get('selections') or []:
                    try:
                        num = sel.get('runnerNumber')
                        if not num:
                            match = numbers.get(_norm(sel.get('name')), set())
                            num = next(iter(match)) if len(match) == 1 else None
                        if not num or sel.get('isOut') or str(sel.get('statusCode') or '') == 'S':
                            continue
                        price = _latest_win_price(sel)
                        if price is not None:
                            result.setdefault(str(int(num)), {})[key] = price
                    except (AttributeError, TypeError, ValueError, OverflowError) as exc:
                        errors.append(f'selection: {type(exc).__name__}')
            except (AttributeError, TypeError, ValueError, OverflowError) as exc:
                errors.append(f'market: {type(exc).__name__}')
    except Exception as exc:  # noqa: BLE001 - optional market must never break Win/Place
        errors.append(f'parse: {type(exc).__name__}: {exc}')
    return result, errors


class HttpFetcher:
    """同 `BrowserFetcher` 一樣嘅介面（`get(url, force)`、`stop_reason`、`network_reason`、
    `launch_reason`、`last_page_error`、`timeout_streak`、`requests_made`、`reset_gate`、`close`）。"""

    _NETWORK_RETRIES = 3
    _NETWORK_BACKOFF = 20
    _TIMEOUT_GATE_STREAK = 3

    def __init__(self, delay: float = 25.0, verbose: bool = True, log=None, session=None,
                 api_session=None, mapping_path: Path | None = None, **_ignored):
        self.delay = max(float(delay), 12.0)
        self.verbose = verbose
        self.log = log or (lambda m: print(f"   {m}", flush=True))
        if session is None:
            from curl_cffi import requests
            session = requests.Session(impersonate="chrome120")
        self.session = session
        self.api_session = api_session or session
        self._explicit_mapping_path = Path(mapping_path) if mapping_path is not None else None
        self.requests_made = 0
        self.stop_reason: str | None = None
        self.network_reason: str | None = None
        self.launch_reason: str | None = None     # 冇瀏覽器，永遠 None；留住俾 caller 一樣咁讀
        self.last_page_error: str | None = None
        self.timeout_streak = 0
        self.odds_written = 0
        self.odds_missed: list[str] = []
        self._identity_missed: dict[str, str] = {}  # 賽事頁 URL → 日期|場地|場號
        self._venue_absent: dict[str, str] = {}
        self._absent_page_venue: dict[str, str] = {}
        self._api_identity_miss: tuple[str, str] | None = None
        self._last_request = 0.0
        self._allracing: dict[str, tuple[float, dict]] = {}

    @property
    def identity_missed(self):
        return list({**self._venue_absent, **self._identity_missed}.values())

    def _clear_venue_absent(self, day, api_venue):
        from au_result_identity import venue_alias
        for url, key in list(self._venue_absent.items()):
            missing_day, missing_venue, _ = key.split('|', 2)
            name = self._absent_page_venue.get(url, _norm(missing_venue))
            if missing_day == day and (name == api_venue or venue_alias(name, api_venue)):
                self._venue_absent.pop(url, None)
                self._absent_page_venue.pop(url, None)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
        return False

    def close(self) -> None:
        pass

    def reset_gate(self) -> None:
        self.stop_reason = None
        self.network_reason = None
        self.last_page_error = None
        self.timeout_streak = 0

    def _pace(self) -> None:
        wait = self.delay - (time.time() - self._last_request)
        if wait > 0:
            time.sleep(wait)

    def get(self, url: str, force: bool = False) -> str | None:
        target = cache_path(url)
        from wongchoi_paths import cold_file
        cached_target = cold_file(target, "sportsbetform")
        if not force and cached_target.exists():
            if self.verbose:
                self.log(f"（cache）{url}")
            return cached_target.read_text(encoding="utf-8")
        if self.stop_reason or self.network_reason:
            return None
        if not url.startswith(BASE):
            raise ValueError(f"只可以攞 {BASE} 嘅頁：{url}")
        net_attempt = 0
        while True:
            self._pace()
            try:
                r = self.session.get(url, timeout=45)
            except Exception as exc:  # noqa: BLE001
                self.requests_made += 1
                self._last_request = time.time()
                blob = f"{type(exc).__name__} {exc}".lower()
                if "timeout" in blob or "timed out" in blob:
                    # 同 BrowserFetcher：單版 timeout 唔係封鎖；連續三版先收手
                    self.timeout_streak += 1
                    self.last_page_error = f"呢版 timeout（{type(exc).__name__}）"
                    if self.timeout_streak < self._TIMEOUT_GATE_STREAK:
                        self.log(f"⏱️ {self.last_page_error} —— 當單版失敗：{url}")
                        return None
                    self.stop_reason = f"連續 {self.timeout_streak} 版 timeout（完全冇回應）"
                    self.log(f"⛔ {self.stop_reason}")
                    return None
                if net_attempt < self._NETWORK_RETRIES:
                    net_attempt += 1
                    wait = self._NETWORK_BACKOFF * net_attempt
                    self.log(f"📡 網絡問題（{type(exc).__name__}）—— 等 {wait} 秒再試 "
                             f"{net_attempt}/{self._NETWORK_RETRIES}：{url}")
                    time.sleep(wait)
                    continue
                self.network_reason = f"網絡試咗 {net_attempt} 次都唔通（{type(exc).__name__}）"
                self.log(f"📡 {self.network_reason}")
                return None
            break
        self.requests_made += 1
        self._last_request = time.time()
        text = r.text or ""
        if r.status_code != 200:
            self.stop_reason = f"HTTP {r.status_code} {url}"
            self.log(f"⛔ {self.stop_reason} —— 停低唔重試")
            return None
        if len(text) < MIN_BYTES:
            self.stop_reason = f"只有 {len(text)} bytes（當攔截頁）{url}"
            self.log(f"⛔ {self.stop_reason} —— 停低唔重試")
            return None
        self.timeout_streak = 0
        atomic_write_text(target, text)
        if self.verbose:
            self.log(f"✅ {len(text):,} bytes  {url}（HTTP）")
        if RACE_URL.match(url) and people_lookup_dir.get() is None:
            self._write_odds_sidecar(url, text)
        return text

    # -- 賠率 sidecar --------------------------------------------------------
    def _write_odds_sidecar(self, url: str, html: str) -> None:
        """賽事頁 → API 賠率 → `<cache>.odds.json`。任何失敗都唔影響攞頁，只記低。"""
        try:
            self._api_status = None
            self._api_topn = {}
            self._api_topn_errors = []
            self._api_paper_source = None
            self._api_identity_miss = None
            self._api_venue_absent = False
            odds, event_id = self.api_odds(url, html)
        except Exception as exc:  # noqa: BLE001
            odds, event_id = None, f"{type(exc).__name__}: {exc}"
        if not odds:
            miss = getattr(self, "_api_identity_miss", None)
            if miss:
                # 要出聲：呢個場次 0 價係我哋配唔到，唔可以畀 split_unopened_markets 當未開盤
                target = self._venue_absent if self._api_venue_absent else self._identity_missed
                target[url] = miss[0]
                if self._api_venue_absent:
                    self._absent_page_venue[url] = self._api_absent_page_venue
                self.log(f"❌ {miss[1]} —— 唔係未開盤：{url}")
                event_id = event_id or miss[1]
            self.odds_missed.append(f"{url}（{event_id or '搵唔到對應賽事'}）")
            # ⚠️ 頁面已經係新嘅，舊 sidecar 嘅價就唔屬於呢個回應（claw `_attach_cached_markets`
            # 要求價同頁同一個回應）。唔剷就會將上一次（例如 19:00 預熱）嘅舊價當今次價讀入
            # Formguide（Astra 2026-12-21 第五輪）。剷咗 = 今次冇價，照現有「影唔到賠率」路徑嘈。
            try:
                odds_sidecar_path(url).unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                self.log(f"⚠️ 剷唔到舊賠率 sidecar：{exc}")
            return
        self._identity_missed.pop(url, None)
        self._venue_absent.pop(url, None)
        self._absent_page_venue.pop(url, None)
        sidecar = {
            "source": "sportsbet_api_racecard", "event_id": event_id,
            "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "odds": {str(k): v for k, v in sorted(odds.items())},
        }
        if self._api_paper_source is not None:
            sidecar["paper_source"] = self._api_paper_source
        if self._api_status is not None:
            sidecar.update(self._api_status)
        if self._api_topn:
            sidecar["topn"] = self._api_topn
        if self._api_topn_errors:
            sidecar["topn_status"] = {"errors": self._api_topn_errors}
        odds_sidecar_path(url).write_text(json.dumps(sidecar, ensure_ascii=False, indent=1), encoding="utf-8")
        self.odds_written += 1

    def _all_racing(self, day: str) -> dict:
        hit = self._allracing.get(day)
        if hit and time.time() - hit[0] < 300:
            return hit[1]
        resp = self.api_session.get(API + f"AllRacing/{day}", timeout=30)
        if resp.status_code != 200:
            self._allracing[day] = (time.time(), {})
            return {}
        data = resp.json()
        self._allracing[day] = (time.time(), data)
        return data

    @property
    def mapping_path(self) -> Path:
        """回傳場次對應表路徑：有明確指定用該檔，否則即時先讀資料根 runtime cache 再退返 repo seed。"""
        if self._explicit_mapping_path is not None:
            return self._explicit_mapping_path
        if MEETING_IDS != _DEFAULT_MEETING_IDS:
            return MEETING_IDS
        return sb_archive_meeting_ids_read_path(MEETING_IDS)

    @mapping_path.setter
    def mapping_path(self, value: Path | str | None) -> None:
        self._explicit_mapping_path = Path(value) if value is not None else None

    def _candidate_days(self, meeting_id: str) -> list[str]:
        meta = self._race_mapping(meeting_id)
        return [meta["date"]] if meta else []

    def _race_mapping(self, meeting_id, race_id=None):
        plan = active_race_plan.get()
        if plan is not None:
            try:
                persisted = json.loads(self.mapping_path.read_text(encoding="utf-8"))
                matches = [v for v in persisted.values() if isinstance(v, dict)
                           and str(v.get("meetingId")) == meeting_id]
                if len(matches) > 1:
                    self._api_identity_miss = (
                        f"{plan.get('date')}|{plan.get('venue', '')}|R?",
                        "場名身份配唔到（持久對應表 meeting ID 重複）")
                    return None
            except FileNotFoundError:
                pass  # 首次發現場次，對應表未寫入
            except (OSError, ValueError, AttributeError):
                return None
            entries = [plan]
        else:
            try:
                entries = json.loads(self.mapping_path.read_text(encoding="utf-8")).values()
            except (OSError, ValueError, AttributeError):
                return None
        matches = [v for v in entries if isinstance(v, dict) and str(v.get("meetingId")) == meeting_id]
        if len(matches) != 1:
            return None
        meta = matches[0]
        races = meta.get("races")
        if race_id is not None and (races is not None or plan is not None) and (
                not isinstance(races, (list, tuple)) or race_id not in map(str, races)):
            return None
        try:
            datetime.strptime(meta["date"], "%Y-%m-%d")
        except (KeyError, TypeError, ValueError):
            return None
        return meta

    def api_odds(self, url: str, html: str) -> tuple[dict, str | None]:
        """→ ({馬號: {"Sportsbet-FixedWin", "Sportsbet-FixedPlace"}}, sportsbet event id)。

        對應：meetingId → 對應表嘅日期 → `AllRacing/{日期}` 入面同名馬場 → 同場次號。
        唔唯一就放棄（寧願冇賠率都唔好貼錯場）。
        """
        m, t = RACE_URL.match(url), TITLE.search(html)
        if not m or not t:
            return {}, None
        venue, race_no = _norm(t.group(1)), int(t.group(2))
        scripts = str(Path(__file__).resolve().parent / "au_wong_choi_auto" / "scripts")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        # 場名別名只准經呢個入口判（I353）；用咗別名就一定要過下面嘅出賽名單佐證
        from au_result_identity import venue_alias
        found = []
        meta = self._race_mapping(*m.groups())
        if not meta:
            if self._api_identity_miss:
                key, reason = self._api_identity_miss
                self._api_identity_miss = (key.removesuffix("R?") + f"R{race_no}", reason)
            return {}, None
        day = meta["date"]
        miss_key = f"{day}|{meta.get('venue') or t.group(1).strip()}|R{race_no}"

        api_names, listed, unreadable = [], False, False
        for meeting in _au_horse_meetings(self._all_racing(day)):
            api_venue = _norm(meeting.get('name'))
            alias = api_venue != venue
            matches = not alias or venue_alias(venue, api_venue)
            events = meeting.get('events')
            if not isinstance(events, list):
                if matches:
                    unreadable = True
                continue
            if not events:
                self._clear_venue_absent(day, api_venue)
            if not events and matches:
                listed = True
            for candidate in events:
                try:
                    start = int(candidate.get('startTime'))
                    event_day = datetime.fromtimestamp(
                        start / (1000 if start > 10**11 else 1),
                        SYDNEY).date().isoformat()
                    if event_day != day:
                        continue
                    self._clear_venue_absent(day, api_venue)
                    api_names.append(str(meeting.get('name')).strip())
                    if alias and not venue_alias(venue, api_venue):
                        continue
                    listed = True
                    if int(candidate.get('raceNumber') or 0) == race_no:
                        found.append((candidate, alias, api_venue))
                except (ValueError, TypeError, OverflowError, OSError, AttributeError):
                    if matches:
                        unreadable = True
                    continue
        if api_names and not listed and not unreadable:
            # I395：當日 API 有其他澳洲場次，偏偏冇同名或審核別名 = 身份配唔到，唔係未開盤。
            # 唔自動猜別名：列出 API 當日場名畀人核實，再加入 au_result_identity 審核別名。
            # API 成日冇場次、或者馬場有列但冇呢場／冇價 = 真未開盤，照舊。
            self._api_identity_miss = (
                miss_key,
                f"場名身份配唔到（Sportsbet 當日澳洲場次冇 {t.group(1).strip()}，要核實別名；"
                f"API 當日有：{'、'.join(sorted(set(api_names)))}）：頁面 {venue} R{race_no}")
            self._api_venue_absent = True
            self._api_absent_page_venue = venue
            return {}, None
        # 完全同名優先，別名只做後備：Newcastle 主場同 Beaumont 同日都有賽事時，唔會因為別名而兩邊都拒
        found = [row for row in found if not row[1]] or found
        if len(found) > 1 and found[0][1]:
            self._api_identity_miss = (
                miss_key,
                f"場名身份配唔到（{len(found)} 個別名候選）：頁面 {venue} R{race_no}")
            return {}, None
        if len(found) != 1 or not found[0][0].get('id'):
            return {}, (f'{len(found)} 個候選賽事' if found else None)
        selected, alias, api_venue = found[0]
        event_id = selected['id']
        plan_venue = _norm(meta.get("venue"))

        def identity_miss(why):
            # 搵到 AllRacing 同日同場號嘅賽事但場名對唔上 = 身份配唔到，唔係未開盤（I353）
            self._api_identity_miss = (
                miss_key,
                f"場名身份配唔到（{why}）：頁面 {venue}／AllRacing {api_venue}／時間表 {plan_venue or '-'} R{race_no}")
            return {}, None

        if plan_venue and plan_venue not in (api_venue, venue):
            # 2026-12-26：時間表 Morphettville／Esperance，頁面同 AllRacing 叫
            # Morphettville Parks／Esperance Bay。審核過嘅別名先可以過，而且要過名單佐證。
            if not venue_alias(plan_venue, venue):
                return identity_miss("時間表場名唔係審核別名")
            alias = True
        if plan_venue and plan_venue != api_venue and not venue_alias(plan_venue, api_venue):
            return identity_miss("時間表同 AllRacing 場名衝突")
        if alias and (not meta.get('races') or _norm(meta.get('slug')) != venue):
            return identity_miss("別名冇場次 ID 或 slug 佐證")
        resp = self.api_session.get(API + f"Events/{event_id}/RacecardWithContext", timeout=30)
        if resp.status_code != 200:
            return {}, f"API {resp.status_code}"
        out = {}
        event = resp.json().get("racecardEvent") or {}
        response_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        try:
            if (str(event.get('id')) != str(event_id) or int(event.get('raceNumber') or 0) != race_no
                    or int(event.get('startTime') or 0) != int(selected['startTime'])):
                return {}, None
        except (ValueError, TypeError, OverflowError):
            return {}, None
        markets = event.get("markets") or []
        if alias:
            # Share the established race identity normalisation, which removes
            # only a trailing two/three-letter origin suffix such as (NZ).
            from au_racing_engine.source_alignment import normalize_horse_name
            def normalise_name(value):
                text = str(value or '')
                # The shared normaliser removes parentheses anywhere; for source
                # matching only permit that relaxation for an origin suffix.
                if '(' in text and not re.fullmatch(r'[^()]*\s*\([A-Za-z]{2,3}\)\s*', text):
                    return _norm(text)
                return normalize_horse_name(text)
            overview = parse_overview(html)
            wp = [market for market in markets if _norm(market.get('name')) == 'winorplace']
            if not wp:
                return {}, None
            active = [s for s in (wp[0].get('selections') or [])
                      if not s.get('isOut') and s.get('statusCode') != 'S'] if len(wp) == 1 else []
            try:
                names = {int(s['runnerNumber']): normalise_name(s.get('name') or '') for s in active}
                if (not names or len(names) != len(active) or not all(names.values())
                        or len(set(names.values())) != len(names)
                        or set(names) != {number for number, runner in overview.items() if not runner.get('scratched')}
                        or any(number not in overview or normalise_name(overview[number].get('name') or '') != name
                               for number, name in names.items())):
                    return identity_miss("別名出賽名單對唔上")
            except (ValueError, TypeError, KeyError):
                return identity_miss("別名出賽名單讀唔到")
        # 已核實同一場 Racecard（別名亦已核對出賽名單），無價都唔再係身份錯誤。
        self._identity_missed.pop(url, None)
        # Keep only identity and fixed-win evidence; never duplicate the full
        # response into every Odds.json snapshot.  Both hashes are canonical
        # JSON hashes, not hashes of HTTP wire bytes.
        try:
            self._api_paper_source = fixed_win_source(
                event, day, meta.get("venue") or api_venue, event_id, race_no, response_at)
        except (TypeError, ValueError, OverflowError, AttributeError):
            self._api_paper_source = None
        self._api_topn, self._api_topn_errors = _parse_topn(event, markets)
        # ⚠️ 只讀「Win or Place」盤。2026-11-17 morning run：賽日 API 仲有「Head to Head」
        # 盤（同一個 runnerNumber、L 價只有獨贏），逐盤讀會覆蓋咗位置價 → PlcOdds 全部 `-`，
        # 當日快照判無效、dashboard 0/N 匹有賠率。
        wp = [m for m in markets if _norm(m.get("name")) == "winorplace"]
        selections = (wp[0].get("selections") or []) if wp else []
        # Only publish a complete status field when every selection has a recognised status.
        # A status parse failure only drops the field; the price path below is unchanged (Astra r2).
        try:
            if selections and all(s.get("runnerNumber") and
                                  (isinstance(s.get("isOut"), bool) or s.get("statusCode") in ("A", "S"))
                                  for s in selections):
                self._api_status = {
                    "scratched": sorted(int(s["runnerNumber"]) for s in selections
                                        if s.get("isOut") is True or s.get("statusCode") == "S"),
                    "runners": sorted(int(s["runnerNumber"]) for s in selections),
                }
        except (TypeError, ValueError):
            self._api_status = None
        for market in wp[:1]:
            for sel in market.get("selections") or []:
                num = sel.get("runnerNumber")
                if not num or sel.get("isOut") or str(sel.get("statusCode") or "") == "S":
                    continue
                price = _latest_price(sel)
                win, place = price.get("winPrice"), price.get("placePrice")
                if win:
                    try:
                        number = int(num)
                    except (TypeError, ValueError, OverflowError):
                        continue
                    out[number] = {"Sportsbet-FixedWin": _latest_win_price(sel)}
                    if place:
                        out[number]["Sportsbet-FixedPlace"] = float(place)
        return out, str(event_id)


def _latest_price(selection):
    return next((p for p in selection.get("prices") or [] if p.get("priceCode") == "L"), {})


def _latest_win_price(selection):
    value = _latest_price(selection).get("winPrice")
    return float(value) if value else None


class HybridFetcher:
    """先行 HTTP；HTTP 一被**拒絕**（非 200／攔截頁／連續 timeout）就轉真 Chrome 做埋今次 run。

    本機網絡斷（`network_reason`）唔轉 —— 換 Chrome 一樣出唔到門，照舊交俾 caller 嘅 network gate。
    轉咗就唔會轉返 HTTP：同一個 run 內，個站已經話過唔畀。
    """

    def __init__(self, delay: float = 25.0, log=None, http: HttpFetcher | None = None,
                 browser_factory=None, **kwargs):
        self.log = log or (lambda m: print(f"   {m}", flush=True))
        self.http = http or HttpFetcher(delay=delay, log=self.log, **kwargs)
        self._browser_factory = browser_factory or (lambda: _browser(delay, self.log, kwargs))
        self.browser = None
        self.fallback_reason: str | None = None

    @property
    def active(self):
        return self.browser if self.browser is not None else self.http

    def __getattr__(self, name):
        # stop_reason / network_reason / launch_reason / last_page_error / timeout_streak
        if name in {"stop_reason", "network_reason", "launch_reason", "last_page_error",
                    "timeout_streak"}:
            return getattr(self.active, name, None)
        raise AttributeError(name)

    @property
    def requests_made(self) -> int:
        return self.http.requests_made + (self.browser.requests_made if self.browser else 0)

    def get(self, url: str, force: bool = False) -> str | None:
        if self.browser is None:
            html = self.http.get(url, force=force)
            if html is not None or not self.http.stop_reason:
                return html
            self.fallback_reason = self.http.stop_reason
            self.log(f"🔁 HTTP 被拒絕（{self.fallback_reason}）—— 今次 run 餘下嘅頁轉返真 Chrome")
            self.browser = self._browser_factory()
        return self.browser.get(url, force=force)

    def reset_gate(self) -> None:
        self.http.reset_gate()
        if self.browser is not None and hasattr(self.browser, "reset_gate"):
            self.browser.reset_gate()

    def close(self) -> None:
        self.http.close()
        if self.browser is not None:
            self.browser.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
        return False


def _browser(delay, log, kwargs):
    from sb_browser_fetch import BrowserFetcher
    return BrowserFetcher(delay=delay, log=log, **kwargs)


def make_fetcher(delay: float = 25.0, log=None, **kwargs):
    """排程用：`WC_SB_FETCH=browser` 行舊真 Chrome；其他（預設）行 HTTP + Chrome 後備。"""
    if os.environ.get("WC_SB_FETCH", "").strip().lower() == "browser":
        return _browser(delay, log, kwargs)
    return HybridFetcher(delay=delay, log=log, **kwargs)
