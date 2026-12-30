#!/usr/bin/env python3
"""由真瀏覽器 session 攞 sportsbetform 頁面，寫落同一個 cache。

**點解只可以行真瀏覽器**（2026-08-05 實測，同一時間同一個 IP）：

| 方式 | `/{date}/` 索引頁 | 賽事頁 |
|---|---|---|
| curl_cffi (`impersonate="chrome120"`) | 403 | 一個冷卻窗大約 8 版之後 403 |
| Playwright bundled chromium, headless | 403 | — |
| Playwright **真 Chrome**, `headless=True` | **403** | — |
| Playwright **真 Chrome**, `headless=False` | **200** | 200 |

所以被偵測嘅係 **headless 本身**，唔係邊個 Chrome、亦唔係 IP。結論：
`channel="chrome"` + `headless=False` + persistent profile 係唯一穩定路徑。
實測舊 bridge loop 用真瀏覽器 10 秒一版連續幾百版零 403，而 curl_cffi 25 秒都被封 ——
真瀏覽器唔止唔會被封，實際上比 curl_cffi 又快又穩。

⚠️ 呢個唔係用嚟繞過偵測。我哋照守原本嘅規則：保守節奏、撞到任何非 200 即刻停低
唔重試。**唔會**加任何目的係擊敗 bot detection 嘅嘢（唔改 `navigator.webdriver`、
唔用 `--disable-blink-features=AutomationControlled`、唔輪換 fingerprint / UA / proxy）。
Headed 真 Chrome 係「用個站本來 serve 緊嘅方式去讀」，上面嗰啲唔係。

⚠️ 一定要 headed，所以要有 active GUI login session（鎖住螢幕冇問題，登出就唔得），
而且每次跑會彈一個 Chrome 窗。呢個係 browser-only 換返嚟嘅代價。

做法：開一次 persistent context，之後逐個 URL `page.goto()` → 等 JS 填完 →
`page.content()` 攞**render 後**嘅 DOM 落 cache。

⚠️ 一定要 render 後嘅 DOM，唔可以用 in-page `fetch()` 攞 raw body：賠率由
`OddsAgent.min.js` 填，raw body 永遠冇（所以 2026-08-05 之前每個 Formguide 都寫
`Flucs:$- $-`）。實測 raw vs rendered 對所有其他 parser 輸出**完全一致**
（同一版 19 匹、142 條往績、8 個 coverage 指標全部相同），所以呢個切換零代價。

用法：
    with BrowserFetcher(delay=25) as bf:
        html = bf.get(f"{BASE}/446508/3396067/")          # cache 有就唔出網
        html = bf.get(url, force=True)                    # 賽後重抓，覆蓋 cache
        if bf.stop_reason: ...                            # 個站拒絕過
"""
from __future__ import annotations

from contextvars import ContextVar
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from claw_sportsbet_form import BASE, CACHE_DIR  # noqa: E402
from wongchoi_paths import atomic_write_text  # noqa: E402

MIN_BYTES = 5000          # 同 fetcher / bridge 一致 —— 細過呢個多數係攔截頁
DEFAULT_PROFILE = Path(os.environ.get("WC_SB_BROWSER_PROFILE", "")) \
    if os.environ.get("WC_SB_BROWSER_PROFILE") \
    else Path.home() / ".cache" / "wongchoi" / "sb_chrome_profile"

class BrowserRefused(RuntimeError):
    """個站明確拒絕（非 200 或者攔截頁）。唔應該重試。"""


# Noon lookup inputs must never become formal race cards or odds evidence.
# Both fetch backends use this path, including after an HTTP → Chrome fallback.
people_lookup_dir = ContextVar("people_lookup_dir", default=None)


def cache_path(url: str) -> Path:
    """一定要同 `SportsbetFormFetcher._cache_path` 完全一樣，否則寫咗攞唔返。"""
    import hashlib
    folder = people_lookup_dir.get()
    if folder is None or url.startswith((f"{BASE}/Jockey/", f"{BASE}/Trainer/")):
        folder = Path(CACHE_DIR)
    return folder / (hashlib.sha1(url.encode()).hexdigest() + ".html")


class BrowserFetcher:
    def __init__(self, delay: float = 25.0, profile_dir: Path | None = None,
                 verbose: bool = True, log=None, render_wait_ms: int = 5000,
                 **_ignored):
        # `**_ignored` 收走舊 caller 傳嘅 origin_url / origin_candidates ——
        # `goto` 唔受同源限制，所以起始頁機制已經冇用（以前係為咗 in-page fetch）。
        self.delay = max(float(delay), 12.0)
        self.render_wait_ms = int(render_wait_ms)
        self.profile_dir = Path(profile_dir or DEFAULT_PROFILE)
        self.verbose = verbose
        self.log = log or (lambda m: print(f"   {m}", flush=True))
        self.requests_made = 0
        self.stop_reason: str | None = None
        # 本機 DNS／Wi-Fi 故障同遠端拒絕係兩種狀態。兩者都會暫停今輪請求，
        # 但診斷、通知同下一輪恢復策略唔可以混埋一齊。
        self.network_reason: str | None = None
        # 本機開唔到 Chrome（launch timeout、profile 鎖死、記憶體唔夠）。第三種
        # 狀態：個站冇收過請求，網絡亦冇證據話斷咗。2026-11-03 實測：每 25 版
        # 主動重開時 swap 用到 8.9/10 GB，新 Chrome 180 秒都開唔到，舊 code 寫入
        # `stop_reason`，於是 Telegram 話 12 個馬場「個站明確拒絕」。
        self.launch_reason: str | None = None
        # 單版失敗（唔 trip circuit breaker）同連續 timeout 計數。
        self.last_page_error: str | None = None
        self.timeout_streak = 0
        self._since_launch = 0
        self._pw = None
        self._ctx = None
        self._page = None
        self._last_request = 0.0

    # -- lifecycle --------------------------------------------------------
    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
        return False

    def close(self) -> None:
        for closer in (getattr(self._ctx, "close", None),
                       getattr(self._pw, "stop", None)):
            try:
                if closer:
                    closer()
            except Exception:  # noqa: BLE001 — 收工失敗唔應該蓋過真正嘅結果
                pass
        self._ctx = self._page = self._pw = None

    def _launch(self):
        # ⚠️ `channel="chrome"` = 系統裝嘅真 Chrome；`headless=False` 唔可以改。
        # 兩者任何一樣走轉頭都會變 403（實測）。
        return self._pw.chromium.launch_persistent_context(
            str(self.profile_dir), channel="chrome", headless=False,
            viewport={"width": 1280, "height": 900},
            args=["--window-size=1280,900"])

    def _profile_in_use(self) -> bool:
        """有另一個**活住**嘅 process 用住同一個 profile？"""
        import subprocess
        try:
            done = subprocess.run(["pgrep", "-f", str(self.profile_dir)],
                                  capture_output=True, text=True, timeout=20)
        except Exception:  # noqa: BLE001
            return False
        import os
        others = [int(x) for x in (done.stdout or "").split() if x.isdigit()
                  and int(x) != os.getpid()]
        return bool(others)

    def _clear_stale_profile_lock(self) -> bool:
        """上一次 run 硬死留低嘅 Chrome 會鎖住 profile，下次點都開唔到。

        ⚠️ **只可以殺已經冇 process 揸住嘅 profile。** 2026-08-05 實測：呢個
        function 原本無條件 `pkill -f <profile>`，於是一個 ad-hoc 抓取一開，就
        殺咗背景個人頁 backfill 嗰個 Chrome（兩者共用同一個 profile），backfill
        做到 40/207 就死。而家：有活住嘅兄弟就唔殺，改用臨時 profile 讓路。
        """
        import subprocess
        if self._profile_in_use():
            self.log("⚠️ 另一個 process 用住同一個 profile —— 唔殺佢，改用臨時 profile")
            import tempfile
            self.profile_dir = Path(tempfile.mkdtemp(prefix="sb_chrome_"))
            return True
        try:
            done = subprocess.run(["pkill", "-f", str(self.profile_dir)],
                                  capture_output=True, timeout=20)
        except Exception:  # noqa: BLE001
            return False
        if done.returncode == 0:
            self.log(f"🧹 清走上次留低嘅 Chrome（profile {self.profile_dir.name}）")
            time.sleep(3)
            return True
        return False

    # 瀏覽器自己死咗嘅特徵。⚠️ 呢啲**唔係個站拒絕** —— page/context 冚咗、
    # renderer crash、CDP 連線斷。2026-08-08 實測：Chrome 開足 15 分鐘之後
    # page 死咗，個 fetcher 記成「個站明確拒絕（穩定非 200）」，circuit breaker
    # 於是放棄埋餘下五個場次、退避 38 分鐘、最後成個賽日流失。個站由頭到尾
    # 冇回過一個非 200。對瀏覽器死亡嘅正確應對係重開，唔係收工。
    _BROWSER_DEATH = ("targetclosed", "has been closed", "target crashed",
                      "browser has been closed", "connection closed",
                      "websocket", "pipe closed")
    _BROWSER_RETRIES = 2
    # 本機／傳輸層嘅網絡失敗。⚠️ 呢啲**唔係個站拒絕** —— 個站根本冇回應過，
    # 係我哋出唔到門。2026-08-11 晚更實測：WiFi 中途變咗，Chrome 拋
    # `net::ERR_NETWORK_CHANGED`，舊 code 當成「個站明確拒絕」trip circuit
    # breaker，於是六個 08-12 場次得一個抽到，其餘五個全部放棄。同 08-08
    # `TargetClosedError` 係一模一樣嘅誤判：本機故障扮成遠端封鎖，而兩者嘅
    # 正確應對相反 —— 真封鎖要收手，網絡斷要等一等再試。
    _NETWORK_ERRORS = ("err_network_changed", "err_internet_disconnected",
                       "err_name_not_resolved", "err_connection_reset",
                       "err_connection_closed", "err_connection_timed_out",
                       "err_connection_refused", "err_address_unreachable",
                       "err_proxy_connection_failed", "err_network_io_suspended")
    _NETWORK_RETRIES = 3
    _NETWORK_BACKOFF = 20  # 秒；網絡返嚟通常要幾秒到幾十秒
    # `page.goto` 淨係 timeout（冇 net:: 錯誤碼、瀏覽器又冇死）。⚠️ 呢個**唔係**
    # 個站拒絕 —— 真拒絕會回一個非 200 status 或者一版細過門檻嘅攔截頁，兩樣都
    # 喺下面獨立捉。2026-09-01 晚更實測：Murray Bridge 頭六場連續 200（35–65 秒
    # 一版），第 7 場 hang 足 90 秒 timeout，舊 code 零重試就 trip circuit
    # breaker，於是 Sandown 同 Warwick Farm 由頭到尾**一個請求都冇出過**；四輪
    # 冷卻之後每一輪嘅第一個請求又再餵返同一場，兩個馬場整晚 pending。事後即刻
    # 手抽同一版：9.6 秒 200。即係一版 hang ≠ 個站封鎖。
    # 呢個係第三次同一類誤判（08-08 `TargetClosedError`、08-11
    # `ERR_NETWORK_CHANGED`）：本機／單頁故障扮成遠端封鎖。
    _TIMEOUT_RETRIES = 2
    _TIMEOUT_BACKOFF = 15  # 秒
    # 連續幾多版 timeout 先當「真係唔通」而收手。單版 hang 當單版失敗（caller 跳
    # 去下一個場次）；連續三版都 hang 就唔再係巧合，收手等下一輪冷卻。
    _TIMEOUT_GATE_STREAK = 3
    # 抽夠幾多版就主動重開一次。⚠️ 呢個係預防，唔係反應。2026-08-08 實測：部機
    # 得 8 GB 實體記憶體、swap 7,168 MB 入面用咗 5,721 MB，而 Chrome 一個 crash
    # 報告都冇 —— 即係唔係佢自己炸，係喺記憶體壓力下個 target 俾系統收走。
    # 兩次死亡分別喺開機後約 30 版同約 64 版，所以 25 版封頂留足緩衝。
    # 重開得 8 秒，相對 25 版 × 25 秒嘅節奏成本可以忽略。
    # ⚠️ 刻意唔郁 launch flag（`--disable-gpu`、關圖片之類）：呢個站 200 vs 403
    # 完全取決於似唔似真瀏覽器，慳嗰幾十 MB 唔值得賭個 fingerprint。
    _RECYCLE_EVERY = int(os.environ.get("WC_SB_RECYCLE_EVERY", "25"))

    @classmethod
    def _is_browser_death(cls, exc) -> bool:
        blob = f"{type(exc).__name__} {exc}".lower()
        return any(sig in blob for sig in cls._BROWSER_DEATH)

    @classmethod
    def _is_network_blip(cls, exc) -> bool:
        """本機出唔到門，唔係個站唔畀入。"""
        blob = f"{type(exc).__name__} {exc}".lower()
        return any(sig in blob for sig in cls._NETWORK_ERRORS)

    @classmethod
    def _is_plain_timeout(cls, exc) -> bool:
        """淨係 timeout：冇 net:: 錯誤碼、瀏覽器又冇死。單版問題，唔係封鎖。"""
        if cls._is_network_blip(exc) or cls._is_browser_death(exc):
            return False
        blob = f"{type(exc).__name__} {exc}".lower()
        return "timeout" in blob

    def _recycle(self) -> None:
        """冚咗個 page/context/playwright，令下次 `_ensure_page` 重開。"""
        for obj in (self._page, self._ctx):
            try:
                if obj is not None:
                    obj.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:  # noqa: BLE001
            pass
        self._page = self._ctx = self._pw = None
        self._since_launch = 0

    def reset_gate(self) -> None:
        """冷卻窗完結後容許一次真正重試，而唔係沿用上一輪嘅 sticky gate。"""
        self.stop_reason = None
        self.network_reason = None
        self.launch_reason = None
        self.last_page_error = None
        self.timeout_streak = 0

    def _ensure_page(self):
        """開瀏覽器。⚠️ 唔再需要「同源起始頁」—— `goto` 唔受同源限制。"""
        if self._page is not None:
            return self._page
        from playwright.sync_api import sync_playwright
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        try:
            self._pw = sync_playwright().start()
            try:
                self._ctx = self._launch()
            except Exception as exc:  # noqa: BLE001
                self.log(f"⚠️ 開唔到（{type(exc).__name__}: {str(exc)[:120]}）—— "
                         f"試清 profile lock 之後再開一次")
                if not self._clear_stale_profile_lock():
                    raise
                self._ctx = self._launch()
            self._page = self._ctx.new_page()
        except BaseException:
            # start() owns an asyncio loop even when launching Chrome fails.
            # Leaving it alive makes every later start() fail with Sync API
            # inside asyncio, so the next cooldown can never recover.
            self.close()
            raise
        if self.verbose:
            self.log(f"🌐 真 Chrome 已開（profile {self.profile_dir}）")
        return self._page

    def _pace(self) -> None:
        wait = self.delay - (time.time() - self._last_request)
        if wait > 0:
            time.sleep(wait)

    # -- fetching ---------------------------------------------------------
    def get(self, url: str, force: bool = False) -> str | None:
        """回 HTML；cache 有而且唔 force 就唔出網。拒絕回 None 並記 `stop_reason`。

        ⚠️ `force=True` 係賽後重抓用嘅：賽前落嘅同一條 URL 冇賽果行，靠 cache
        讀永遠都係「未跑」。
        """
        target = cache_path(url)
        from wongchoi_paths import cold_file
        cached_target = cold_file(target, "sportsbetform")
        if not force and cached_target.exists():
            if self.verbose:
                self.log(f"（cache）{url}")
            return cached_target.read_text(encoding="utf-8")
        if self.stop_reason or self.network_reason or self.launch_reason:
            return None
        if not url.startswith(BASE):
            raise ValueError(f"只可以攞 {BASE} 嘅頁：{url}")

        if self._page is not None and self._since_launch >= self._RECYCLE_EVERY:
            self.log(f"♻️ 抽咗 {self._since_launch} 版 —— 主動重開瀏覽器封頂記憶體")
            self._recycle()

        attempt = net_attempt = timeout_attempt = 0
        while True:
            try:
                page = self._ensure_page()
            except BrowserRefused:
                return None
            except Exception as exc:  # noqa: BLE001 — 開唔到瀏覽器 = 今次做唔到
                # ⚠️ 唔係 `stop_reason`：個站一個請求都未收過，唔可以當佢拒絕。
                self.launch_reason = f"開唔到真 Chrome（{type(exc).__name__}: {exc}）"
                self.log(f"⛔ {self.launch_reason}")
                return None

            self._pace()
            try:
                response = page.goto(url, timeout=90000,
                                     wait_until="domcontentloaded")
                break
            except Exception as exc:  # noqa: BLE001
                self.requests_made += 1
                self._last_request = time.time()
                if self._is_network_blip(exc) and net_attempt < self._NETWORK_RETRIES:
                    net_attempt += 1
                    wait = self._NETWORK_BACKOFF * net_attempt
                    self.log(f"📡 網絡斷咗（{str(exc)[:60]}）—— 等 {wait} 秒再試 "
                             f"{net_attempt}/{self._NETWORK_RETRIES}：{url}")
                    time.sleep(wait)
                    continue
                if self._is_browser_death(exc) and attempt < self._BROWSER_RETRIES:
                    attempt += 1
                    self.log(f"♻️ 瀏覽器死咗（{type(exc).__name__}）—— 重開再試 "
                             f"{attempt}/{self._BROWSER_RETRIES}：{url}")
                    self._recycle()
                    time.sleep(5)
                    continue
                if self._is_plain_timeout(exc) and timeout_attempt < self._TIMEOUT_RETRIES:
                    timeout_attempt += 1
                    wait = self._TIMEOUT_BACKOFF * timeout_attempt
                    self.log(f"⏱️ 呢版 hang 咗 timeout —— 等 {wait} 秒再試 "
                             f"{timeout_attempt}/{self._TIMEOUT_RETRIES}：{url}")
                    time.sleep(wait)
                    continue
                # 重開之後仲死，或者根本唔係瀏覽器死亡。
                if self._is_plain_timeout(exc):
                    # ⚠️ 單版 timeout **唔可以** trip circuit breaker。個站冇回過
                    # 一個非 200，我哋亦冇證據話佢封鎖 —— 只知道呢一版攞唔到。
                    # 記做單版失敗，由 caller 決定跳去下一場／下一個馬場。連續
                    # `_TIMEOUT_GATE_STREAK` 版都咁先當「真係唔通」收手。
                    self.timeout_streak += 1
                    self.last_page_error = (
                        f"呢版 timeout 試咗 {timeout_attempt + 1} 次都攞唔到"
                        f"（{type(exc).__name__}）")
                    if self.timeout_streak < self._TIMEOUT_GATE_STREAK:
                        self.log(f"⏱️ {self.last_page_error} —— 當單版失敗，"
                                 f"circuit breaker 唔跳（連續第 "
                                 f"{self.timeout_streak} 版）：{url}")
                        return None
                    kind = (f"連續 {self.timeout_streak} 版 timeout"
                            f"（唔係非 200，係完全冇回應）")
                elif self._is_network_blip(exc):
                    kind = f"網絡試咗 {net_attempt} 次都唔通（本機問題，唔係個站）"
                    self.network_reason = (
                        f"{kind}（{type(exc).__name__}: {exc}）"
                    )
                    self.log(f"📡 {self.network_reason}")
                    return None
                else:
                    kind = ("瀏覽器重開 %d 次之後仲係死" % attempt if attempt
                            else "page.goto 失敗")
                self.stop_reason = f"{kind}（{type(exc).__name__}: {exc}）"
                self.log(f"⛔ {self.stop_reason}")
                return None

        try:
            status = response.status if response else None
            if status == 200:
                # 等 `OddsAgent.min.js` 填賠率。⚠️ 一定要 render 後嘅 DOM 而唔係
                # raw body：賠率由 JS 填，raw body 永遠冇（2026-08-05 前一直
                # `Flucs:$- $-`）。實測 raw vs rendered 對所有其他 parser 輸出
                # **完全一致**（19 匹、142 條往績、8 個 coverage 指標全部相同），
                # 所以呢個切換唔會蝕任何嘢。
                page.wait_for_timeout(self.render_wait_ms)
            text = page.content()
        except Exception as exc:  # noqa: BLE001
            self.stop_reason = f"讀唔到內容（{type(exc).__name__}: {exc}）"
            self.log(f"⛔ {self.stop_reason}")
            return None
        finally:
            self.requests_made += 1
            self._since_launch += 1
            self._last_request = time.time()

        if status != 200:
            # 撞到任何非 200 就即刻停，唔重試 —— 個站話唔得就收工。
            self.stop_reason = f"HTTP {status} {url}"
            self.log(f"⛔ {self.stop_reason} —— 停低唔重試")
            return None
        if len(text) < MIN_BYTES:
            self.stop_reason = f"只有 {len(text)} bytes（當攔截頁）{url}"
            self.log(f"⛔ {self.stop_reason} —— 停低唔重試")
            return None

        # 攞到一版就代表個站通 —— 清走連續 timeout 計數，唔好俾整晚零散嘅
        # 單版 hang 慢慢累積到跳掣。
        self.timeout_streak = 0
        atomic_write_text(target, text)
        if self.verbose:
            self.log(f"✅ {len(text):,} bytes  {url}")
        return text


def main() -> int:
    """細測：攞一版索引頁。`python3 sb_browser_fetch.py 2026-08-05`"""
    import argparse
    ap = argparse.ArgumentParser(description="真瀏覽器攞 sportsbetform 頁面")
    ap.add_argument("day", help="YYYY-MM-DD")
    ap.add_argument("--delay", type=float, default=25.0)
    args = ap.parse_args()
    url = f"{BASE}/{args.day}/"
    with BrowserFetcher(delay=args.delay) as bf:
        html = bf.get(url, force=True)
    if not html:
        print(f"❌ {bf.stop_reason}")
        return 1
    from claw_sportsbet_form import parse_date_index
    index = parse_date_index(html)
    print(f"✅ {len(html):,} bytes、{len(index)} 個場次")
    for slug, meta in sorted(index.items()):
        print(f"   {slug:22} mid={meta['meetingId']:>8} races={len(meta['races'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
