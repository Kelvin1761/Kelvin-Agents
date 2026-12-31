"""排程開工之前追上 `origin/main`。**每個 wrapper 都要叫一次。**

點解要有呢個
------------
五個排程全部住喺同一個 worktree（`/Users/imac/wongchoi-scheduler`），但
2026-09-09 之前**只有 AU 個 wrapper 會 fast-forward**。即係 HKJC／Tennis／NBA／
Central 更新 code 全靠「AU 啱啱好有開工」順帶帶挈。

嗰日實測：`origin/main` 已經係 `e1cbe606`，排程 worktree 仲喺 `396dc522`
（落後三個 commit），因為最後一個 AU run 11:49 就收咗工。四個修正 merge 咗、
Telegram 報咗上線，但生產跑緊嘅仍然係舊 code。

真正嘅風險唔係「慢咗」：**AU 一停（休季、壞咗、被 disable），其餘四個 domain
就會無限期跑舊 code，而冇任何嘢會投訴。**

設計取捨（明寫出嚟）
--------------------
* **失敗永遠唔阻開工。** fetch 唔到、ff 唔到、鎖攞唔到 —— 一律 warn 然後用現有
  版本繼續，`main()` 永遠回 0。追唔到新 code 係細事，唔開工係大事。
* **只做 fast-forward。** 分叉（ahead > 0）唔會自動解決，只出警告等人手處理。
* **唔會掉任何未 commit 嘅嘢。** 呢度冇 checkout／reset／stash。`--ff-only`
  撞到會衝突嘅本機改動自己會拒絕，我哋照 warn 就算 —— 拒絕本身就係安全結果。
* **鎖用 `fcntl.flock`，唔用 lock file 存唔存在。** process 俾 SIGKILL 殺咗，
  flock 會由 OS 自動放返；而「有冇個檔」嗰種鎖會留低一個爛鎖，令自動更新**永久
  靜靜咁停咗** —— 就係我哋想避免嗰種失敗形狀。
* **攞唔到更新鎖就等一等先開工。** 攞唔到 = 另一個 wrapper 換緊 code；即刻照開工會
  一半舊 code 一半新 code 咁跑（部 Mac 瞓醒，幾個排程會同一秒開）。最多等
  `UPDATE_WAIT_SECONDS`，逾時就跳過，用現有版本開工。fetch、比較、
  判斷要唔要延後、merge 全部喺同一次揸鎖入面做晒，澳洲 wrapper 都係叫呢度。
* **其他旺財跑緊班就今次唔換 code（I227）。** 中途 ff，跑緊嗰班之後開嘅
  subprocess 會食到新 code（2026-12-25 澳洲夜班實測撞過）。所以四個旺財（連香港即場賽果班同 NBA Bet Return 班）有任何一個
  揸住 run 鎖就跳過，用現有版本開工。由第一次跳過計，過咗 12 個鐘就照追，
  唔會永遠跑舊 code。睇唔到邊把鎖就出聲兼當嗰個旺財冇跑，全部睇唔到就照追，同以前一樣。
  呢個係減少撞中，唔係完全隔離：查完鎖到換完碼之間先開工嘅班、同埋冇 run 鎖嘅
  中央工作（備份、覆盤），仍然可能遇到換碼。

用法（wrapper 入面，`cd "$REPO_ROOT"` 之後，`exec` 之前）：

    /usr/bin/python3 "$REPO_ROOT/.agents/scripts/wongchoi_self_update.py" || true

`WC_NO_SELF_UPDATE=1` 可以關掉（測試、人手 debug、釘住一個版本跑）。
"""
from __future__ import annotations

import fcntl
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

LOCK_NAME = ".wongchoi_code_update.lock"
FETCH_TIMEOUT = 120
MERGE_TIMEOUT = 120
UPDATE_WAIT_SECONDS = 150          # 揸住更新鎖嗰個最耐係 fetch 逾時（120 秒）再加 merge
LOCK_POLL_SECONDS = 0.5
INDEX_LOCK_STALE_SECONDS = 600     # 正常 git 動作最耐 300 秒逾時；過咗一倍先當可疑
MAX_DEFER_SECONDS = 12 * 3600
DOMAINS = ("hkjc", "hkjc_weekly_forward", "hkjc_l200c_forward", "hkjc_live", "au",
           "nba", "nba_bet_return", "nba_bet_return_deploy",
           "tennis", "tennis_preclose", "tennis_betfair")


def _git(root: Path, *args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        # ⚠️ 唔可以用 `text=True`：佢係嚴格 UTF-8，而 git 印檔名唔保證合法 UTF-8。
        # 見 `.agents/skills/shared_wong_choi/tests/test_subprocess_output_decoding.py`。
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def _warn(message: str) -> str:
    print(f"⚠️ {message}", file=sys.stderr)
    return message


def busy_domains(root: Path) -> list[str]:
    """邊個旺財揸住 run 鎖。鎖位置同發佈程式共用一份定義。"""
    skills = str(root / ".agents" / "skills")
    if skills not in sys.path:
        sys.path.insert(0, skills)
    from shared_wong_choi.release_automation import _lock_is_held, _schedule_lock

    busy = []
    for domain in DOMAINS:
        try:  # 逐把鎖獨立：一把讀唔到，唔可以令已知跑緊嗰班都唔算
            path = _schedule_lock(domain, root)
            if path is None:
                _warn(f"搵唔到 {domain} 個資料根，唔知佢有冇跑緊 —— 當佢冇跑")
            elif _lock_is_held(path):
                busy.append(domain)
        except Exception as exc:  # noqa: BLE001
            _warn(f"睇唔到 {domain} 有冇跑緊（{type(exc).__name__}: {exc}）—— 當佢冇跑")
    return busy


def _rev_parse(root: Path, *args: str) -> str:
    """git 失敗就拋錯：空字串當版本或者路徑用，會寫壞延後記錄，甚至指住 repo 根目錄。"""
    done = _git(root, "rev-parse", *args)
    if done.returncode != 0 or not done.stdout.strip():
        raise OSError(f"git rev-parse {args[0]} 失敗")
    return done.stdout.strip()


def _stamps(root: Path) -> list[Path]:
    """延後時間記兩份：git 資料夾寫唔到（權限、檔案壞咗）仲有暫存位，延遲先至一定有上限。"""
    key = hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:16]
    stamps = []
    for place in (lambda: root / _rev_parse(root, "--git-path", "wc-self-update-deferred"),
                  lambda: Path(tempfile.gettempdir()) / f"wc-self-update-deferred-{key}"):
        try:
            stamps.append(place())
        except (OSError, subprocess.SubprocessError) as exc:  # 一個位攞唔到就用另一個，上限先唔會失效
            _warn(f"延後時間少咗一個位記（{type(exc).__name__}: {exc}）")
    return stamps


def _deferred_since(root: Path) -> float:
    """今個版本第一次因為有班跑緊而跳過嘅時間；換過版本就由頭計。兩份記錄取最早嗰個。"""
    head = _rev_parse(root, "HEAD")
    stamps, now, found = _stamps(root), time.time(), {}
    for stamp in stamps:
        try:
            version, since = stamp.read_text(encoding="utf-8").split()
            if version == head and 0 < float(since) <= now:
                found[stamp] = float(since)
        except (OSError, ValueError):
            pass
    start = min(found.values(), default=now)
    saved = False
    for stamp in stamps:
        if found.get(stamp) == start:
            saved = True
            continue
        try:
            stamp.write_text(f"{head} {start}\n", encoding="utf-8")
            saved = True
        except OSError as exc:
            _warn(f"寫唔到延後時間（{stamp}：{type(exc).__name__}）")
    if saved:
        return start
    # 兩個位都寫唔到：冇嘢記得第一次跳過係幾時，由最舊未追嘅 commit 計。寧願早換，唔好永遠唔換；
    # 之後有一處恢復寫得到，就由嗰刻重新計 12 個鐘。
    # 連 commit 時間都攞唔到就當等夠，唔係就會永遠跳過。
    try:
        pending = _git(root, "log", "--reverse", "--format=%ct", "HEAD..origin/main").stdout.split()
        return min(start, float(pending[0]))
    except (OSError, ValueError, IndexError, subprocess.SubprocessError) as exc:
        _warn(f"延後時間寫唔到，又計唔到新版本幾時出（{type(exc).__name__}）—— 當等夠")
        return now - MAX_DEFER_SECONDS


def _forget_deferral(root: Path) -> None:
    """追上咗就清走起點。留低嘅話，發佈退返舊版本之後會攞返好耐之前嗰次嚟計，即刻當等夠。"""
    for stamp in _stamps(root):
        try:
            stamp.unlink(missing_ok=True)
        except OSError as exc:
            _warn(f"清唔到舊嘅延後時間（{stamp}：{type(exc).__name__}）")


def should_defer(root: Path) -> bool:
    """有班跑緊，而未等夠最長延遲，今次就唔換 code。"""
    try:
        busy = busy_domains(root)
    except Exception as exc:  # noqa: BLE001 - 睇唔到就照追，同以前一樣
        _warn(f"睇唔到有冇排程跑緊（{type(exc).__name__}: {exc}）—— 照追最新版本")
        return False
    if not busy:
        return False
    names = ", ".join(busy)
    try:
        since = _deferred_since(root)       # 先攞起點先睇鐘，唔係「當等夠」會差幾微秒
        waited = time.time() - since
    except Exception as exc:  # noqa: BLE001 - 已知有班跑緊，計唔到等咗幾耐都唔可以中途換碼
        _warn(f"{names} 跑緊，但計唔到等咗幾耐（{type(exc).__name__}: {exc}）—— 今次唔換，下次再計")
        return True
    if waited >= MAX_DEFER_SECONDS:
        _warn(f"{names} 仲跑緊，但新版本等咗 {waited / 3600:.0f} 個鐘，今次照追")
        return False
    print(f"ℹ️ {names} 跑緊，今次用現有版本，費事中途換 code", file=sys.stderr)
    return True


def index_lock_report(root: Path) -> str:
    """git 中途俾人殺會留低 `index.lock`，之後每次更新都失敗。只報告，唔刪：刪錯會整爛人哋做緊嘅 git 動作。"""
    path = "index.lock"
    try:
        path = root / _rev_parse(root, "--git-path", "index.lock")
        age = time.time() - path.stat().st_mtime
    except (OSError, subprocess.SubprocessError) as exc:
        if not (isinstance(exc, FileNotFoundError) and exc.filename == str(path)):   # 冇鎖檔係正常
            _warn(f"查唔到 git 鎖檔 {path}（{type(exc).__name__}）")
        return ""
    if age < INDEX_LOCK_STALE_SECONDS:
        return ""
    # 鎖檔已經證實喺度：下面查唔到邊個揸住都照報，唔准吞咗佢。
    state = "查唔到有冇進程揸住"
    try:
        done = subprocess.run([shutil.which("lsof") or "/usr/sbin/lsof", "-t", "--", str(path)],
                              capture_output=True, encoding="utf-8", errors="replace", timeout=20, check=False)
        pids = done.stdout.split()
        if pids:
            state = f"仲有進程揸住（pid {', '.join(pids)}），可能卡住咗"
        elif done.returncode in (0, 1) and not done.stderr.strip():   # lsof 搵唔到同查唔到都係回 1，靠 stderr 分
            state = "冇進程揸住，似係上次中途死咗留低"
    except FileNotFoundError:
        state += "（冇 lsof）"
    except (OSError, subprocess.SubprocessError) as exc:
        state += f"（{type(exc).__name__}）"
    return f"git 鎖檔 {path} 已經 {age / 60:.0f} 分鐘，{state}；未清走之前更新 code 會一直失敗，要人手核實再清"


@contextmanager
def _update_lock(root: Path):
    """攞更新鎖（發佈生效 `release_activation` 都用呢把），回鎖檔；逾時回 None。揸鎖嗰個死咗，OS 會自動放。"""
    with (root / LOCK_NAME).open("a+", encoding="utf-8", errors="replace") as handle:
        started = time.monotonic()
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() - started >= UPDATE_WAIT_SECONDS:
                    yield None
                    return
                time.sleep(LOCK_POLL_SECONDS)
        try:
            yield handle
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _fetch(root: Path, handle, asked: float) -> bool:
    """fetch 一次，結果寫落鎖檔。等鎖期間（`asked` 之後）有人 fetch 完就沿用佢個結果，
    成功失敗都算，斷網先唔會逐個排隊等逾時；佢未做到就死咗，就自己 fetch。"""
    handle.seek(0)
    try:
        ended, result = handle.read().split()
        if result in ("ok", "fail") and asked <= float(ended) <= time.time():
            return result == "ok"
    except ValueError:
        pass
    try:
        ok = _git(root, "fetch", "--quiet", "origin", timeout=FETCH_TIMEOUT).returncode == 0
    except subprocess.SubprocessError:
        ok = False
    handle.truncate(0)
    handle.write(f"{time.time()} {'ok' if ok else 'fail'}")
    handle.flush()
    return ok


def self_update(root: Path) -> str:
    """追上 origin/main。回一句警告（空字串 = 冇嘢報）。永遠唔會 raise。"""
    if os.environ.get("WC_NO_SELF_UPDATE"):
        return ""
    if _git(root, "rev-parse", "--is-inside-work-tree").returncode != 0:
        # 唔係 git checkout（tarball 部署）—— 冇嘢可以追。
        return ""

    asked = time.time()
    try:
        with _update_lock(root) as handle:
            if handle is None:
                # 等極都係咁：唔係失敗，照開工。
                print("ℹ️ 另一個排程正在更新 code，今次跳過", file=sys.stderr)
                return ""
            if not _fetch(root, handle, asked):
                return _warn("git fetch 失敗 —— 未能核實係咪最新，今次用現有版本")
            warning, stuck = _fast_forward(root), index_lock_report(root)
            return "；".join(filter(None, (warning, stuck and _warn(stuck))))
    except OSError as exc:
        return _warn(f"用唔到更新鎖或者 repo（{root / LOCK_NAME}：{type(exc).__name__}）—— 今次用現有版本")


def _rolled_back_target(root: Path, target: str) -> bool:
    """只攔本工作區已退版嘅目標；較後成功啟用會解除。"""
    skills = str(Path(__file__).resolve().parents[1] / "skills")
    if skills not in sys.path:
        sys.path.insert(0, skills)
    state = Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT", Path.home() / "WongChoiData" / "WongChoiControl"))
    folder = state / "release-events"
    try:
        from shared_wong_choi.release_events import ReleaseEventStore

        store = ReleaseEventStore(folder)
        events = []
        for directory in folder.iterdir():
            if not directory.is_dir() or target[:12] not in unquote(directory.name):  # release_id 內含 commit 頭 12 位
                continue
            records = store.list(unquote(directory.name))
            if len(records) != sum(item.suffix == ".json" for item in directory.iterdir()):
                raise ValueError(f"部分啟用記錄校驗失敗：{directory.name}")
            events.extend(records)
        relevant = []
        for event in events:
            if event.get("commit") != target or event.get("event_type") not in ("activation_failed", "activation_succeeded"):
                continue
            stamp = datetime.fromisoformat(event["created_at"])
            if stamp.utcoffset() is None:
                raise ValueError("啟用記錄時間冇時區")
            if event["event_type"] == "activation_succeeded":
                if any(item.get("root") == str(root.resolve()) and item.get("after") == target
                       for item in event.get("detail", {}).get("sync", [])):
                    relevant.append((stamp, False))
            elif any(item.get("root") == str(root.resolve()) and item.get("before") == target
                     and item.get("after") != target and item.get("status") == "rolled_back"
                     for item in event.get("detail", {}).get("rollback", [])):
                relevant.append((stamp, True))
        if not relevant:
            return False
        latest = max(stamp for stamp, _ in relevant)
        states = {blocked for stamp, blocked in relevant if stamp == latest}
        if len(states) != 1:
            raise ValueError("同一時間嘅啟用記錄互相矛盾")
        return states.pop()
    except Exception as exc:  # 包括共用模組壞咗：寧願照常更新，否則追唔到修正版。
        _warn(f"讀唔到退版記錄（{type(exc).__name__}: {exc}）—— 照常更新")
        return False


def _fast_forward(root: Path) -> str:
    counts = _git(root, "rev-list", "--left-right", "--count", "HEAD...origin/main")
    parts = (counts.stdout or "").split()
    if counts.returncode != 0 or len(parts) != 2:
        return _warn("比唔到 origin/main —— 今次用現有版本")
    try:
        ahead, behind = int(parts[0]), int(parts[1])
    except ValueError:
        return _warn("讀唔到同 origin/main 嘅差距 —— 今次用現有版本")

    target = _rev_parse(root, "origin/main")  # 檢查同合併用同一個版本。
    warning = ""
    if behind == 0:
        _forget_deferral(root)  # 已經包含 origin/main。
    elif ahead > 0:
        warning = _warn(
            f"production branch 已分叉（ahead {ahead} / behind {behind}），"
            "唔會自動 fast-forward；要人手合併 origin/main"
        )
    elif _rolled_back_target(root, target):
        warning = _warn("目標版本曾經啟用失敗並退版 —— 今次維持現有版本")
    elif not should_defer(root):
        try:
            merged = _git(root, "merge", "--ff-only", "--quiet", target,
                          timeout=MERGE_TIMEOUT)
        except subprocess.SubprocessError as exc:
            return _warn(f"fast-forward 出事（{type(exc).__name__}）—— 今次用現有版本")
        if merged.returncode == 0:
            _forget_deferral(root)
            print(f"▶ 已追上 origin/main（前進 {behind} 個 commit）", file=sys.stderr)
        else:
            # 幾乎一定係本機未 commit 嘅改動同 incoming commit 撞同一個檔。
            # `--ff-only` 拒絕咗 = 冇嘢俾人掉咗。
            warning = _warn(
                f"fast-forward origin/main 失敗（落後 {behind} 個 commit）—— "
                "今次用現有版本，工作區可能有未 commit 改動"
            )

    head = _git(root, "rev-parse", "--short", "HEAD").stdout.strip() or "?"
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or "?"
    print(f"▶ 版本 {head} ({branch})", file=sys.stderr)
    return warning


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["--index-lock"]:         # 健康檢查用：只報告
        if len(args) < 2:                    # 漏路徑：報用法，唔好 IndexError（I269）
            print("用法：wongchoi_self_update.py --index-lock <工作區路徑>", file=sys.stderr)
            return 2
        print(index_lock_report(Path(args[1]).resolve()))
        return 0
    show = args[:1] == ["--print-warning"]  # 澳洲 wrapper 要將警告交畀排程，由 stdout 攞
    args = args[show:]
    try:
        warning = self_update(Path(args[0]).resolve() if args else Path(__file__).resolve().parents[2])
    except Exception as exc:  # noqa: BLE001
        # ⚠️ 追唔到新 code 永遠唔可以令排程唔開工。
        warning = _warn(f"自動更新出事（{type(exc).__name__}: {exc}）—— 今次用現有版本")
    if show:
        print(warning)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
