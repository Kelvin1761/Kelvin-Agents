#!/usr/bin/env python3
"""D6 一次過執行：補返漏咗嘅賽果，再由頭重建兩版實力分（Kelvin 2026-12-24「D6 ok」，EXP-20261224-39）。

攞齊網球排程鎖 → 攞住資料庫寫鎖 → 外置碟備份並核對 → 補收、重建、核對全部喺同一個交易 → 最後先 COMMIT。
未 COMMIT 之前任何失敗（包括斷電）SQLite 自己回滾，正式庫唔會停喺半路；備份只留畀人手用，唔會自動冚返去。
正式庫要俾 --expect-list（副本彩排留低嘅逐場清單），逐場一樣先准寫。要行喺 D5 上線之後。
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, closing
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys

PROJECT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PROJECT / "src"), str(PROJECT / "scripts")]

import repair_te_history as repair  # noqa: E402
import tennis_vacuum as vac  # noqa: E402

DEFAULT_BACKUP = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/tennis-te-repair")
# 今次准郁嘅表；其他表有變就成個交易取消。
TOUCHED = {"player_match_history", "history_observations", "player_elo_history", "player_elo_history_v2", "players", "raw_api_responses",
           "sqlite_sequence", "sqlite_stat1", "sqlite_stat4"}


BUSY_SECONDS = 60
# 資料庫自己攔：除咗呢啲，交易入面任何寫入即刻拋錯（連改一格都唔得，唔靠事後數行數）。
WRITABLE = {"player_match_history", "history_observations", "player_elo_history", "player_elo_history_v2",
            "sqlite_sequence", "sqlite_master", "sqlite_temp_master"}
PLAYER_COLUMNS = {"overall_elo", "surface_elo_json", "raw_response_id", "updated_at"}


def guard(action, table, column, database, _trigger) -> int:
    if action in (sqlite3.SQLITE_ALTER_TABLE, sqlite3.SQLITE_DROP_TABLE, sqlite3.SQLITE_ATTACH) and database != "temp":
        return sqlite3.SQLITE_DENY
    if action not in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE) or database == "temp" or table in WRITABLE:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_INSERT and table == "raw_api_responses":
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_UPDATE and table == "players" and column in PLAYER_COLUMNS:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


# 舊資料唔准變：舊預測成行、舊往績（除咗 opponent_elo）、球員身份。
FROZEN = {
    "舊預測": "SELECT * FROM predictions ORDER BY id",
    "舊往績": "SELECT {columns} FROM player_match_history WHERE id<={first} ORDER BY id",
    "球員身份": "SELECT id, name, tour FROM players ORDER BY id",
    "舊觀察紀錄": "SELECT * FROM history_observations WHERE id<={observed} ORDER BY id",
}


def digests(conn, first: int, observed: int) -> dict:
    columns = ",".join(r[1] for r in conn.execute("PRAGMA table_info(player_match_history)") if r[1] != "opponent_elo")
    out = {}
    for name, sql in FROZEN.items():
        digest = hashlib.sha256()
        for row in conn.execute(sql.format(columns=columns, first=first, observed=observed)):
            digest.update(repr(tuple(row)).encode())
        out[name] = digest.hexdigest()
    return out


def added_list(conn, first: int) -> list:
    """今次真正寫入嘅每一行（每場兩側）：日期、內部鍵、網站賽事編號、原始頁面、球員、對手、勝負。"""
    return [list(r) for r in conn.execute(
        "SELECT match_date, provider_match_id, source_match_ref, raw_response_id, player_id, opponent_id, won "
        "FROM player_match_history WHERE id>? ORDER BY match_date, provider_match_id, won", (first,))]


def other_changes(before: dict, now: dict) -> list:
    old, new = before["tables"], now["tables"]
    return sorted(t for t in set(old) | set(new) if t not in TOUCHED and old.get(t) != new.get(t))


def coverage(conn, since: str) -> dict:
    """每場單打兩邊喺開波日之前有冇新版評分（同上線後嘅讀法一樣）。"""
    out = {}
    for tour, n, both in conn.execute(
            """SELECT m.tour, COUNT(*), SUM(EXISTS(SELECT 1 FROM player_elo_history_v2 e WHERE e.player_id=m.player_a_id AND e.surface='' AND e.as_of_date<m.match_date)
                                       AND EXISTS(SELECT 1 FROM player_elo_history_v2 e WHERE e.player_id=m.player_b_id AND e.surface='' AND e.as_of_date<m.match_date))
               FROM matches m WHERE m.match_date>=? AND COALESCE(m.fixture_status,'ACTIVE')='ACTIVE'
                 AND EXISTS(SELECT 1 FROM predictions p WHERE p.match_id=m.id) GROUP BY m.tour""", (since,)):
        out[tour or "UNKNOWN"] = [both, n]
    return out


def verify(conn, first: int, observed: int, expected: int, built: dict) -> dict:
    # opponent_elo 係觀察之後先由重建填，其餘每一欄都要一樣。
    same = " AND ".join(f"json_extract(o.payload_json,'$.{r[1]}') IS h.{r[1]}" for r in conn.execute("PRAGMA table_info(player_match_history)")
                        if r[1] != "opponent_elo")
    one = lambda sql, *args: conn.execute(sql, args).fetchone()[0]
    keys = "SELECT player_id, as_of_date, surface FROM "
    v1, v2 = "player_elo_history", "player_elo_history_v2"
    paired = one("""SELECT COUNT(*) FROM player_match_history w JOIN player_match_history l
        ON l.id>? AND l.won=0 AND l.canonical_event_key=w.canonical_event_key AND l.player_id=w.opponent_id AND l.opponent_id=w.player_id
        AND l.match_date=w.match_date AND l.source_provider=w.source_provider
        AND w.source_match_ref LIKE '%-winner' AND l.source_match_ref=substr(w.source_match_ref,1,length(w.source_match_ref)-7)||'-loser'
        AND l.raw_response_id=w.raw_response_id
        WHERE w.id>? AND w.won=1 AND w.player_id<>w.opponent_id AND w.history_status='ACTIVE' AND l.history_status='ACTIVE'""", first, first)
    checks = {
        "補回行數": one("SELECT COUNT(*) FROM player_match_history WHERE id>?", first) == 2 * expected,
        "每場兩側互為對手、一勝一負": paired == expected
            and one("SELECT COUNT(DISTINCT canonical_event_key) FROM player_match_history WHERE id>?", first) == expected,
        "每行有同一來源嘅觀察紀錄": one("SELECT COUNT(*) FROM player_match_history h WHERE h.id>? AND NOT EXISTS "
                        "(SELECT 1 FROM history_observations o WHERE o.history_id=h.id AND o.raw_response_id=h.raw_response_id)", first) == 0,
        "新補往績都有對手評分": one("SELECT COUNT(*) FROM player_match_history WHERE id>? AND opponent_elo IS NULL", first) == 0,
        "觀察紀錄淨係新增、內容同往績一致": one("SELECT COUNT(*) FROM history_observations WHERE id>?", observed) == 2 * expected
            and one(f"""SELECT COUNT(DISTINCT h.id) FROM history_observations o JOIN player_match_history h ON h.id=o.history_id
                WHERE o.id>? AND h.id>? AND o.observation_kind='CREATED' AND o.raw_response_id=h.raw_response_id AND {same}""",
                    observed, first) == 2 * expected,
        "舊版評分冇殘留": one(f"SELECT COUNT(*) FROM {v1}") == built["elo_history_rows"] > 0,
        "兩版評分鍵一致": one(f"SELECT COUNT(*) FROM ({keys}{v1} EXCEPT {keys}{v2})") == 0
            and one(f"SELECT COUNT(*) FROM ({keys}{v2} EXCEPT {keys}{v1})") == 0,
        "新版最後評分＝球員現時評分": one(f"""SELECT COUNT(*) FROM (SELECT player_id, rating, MAX(as_of_date) FROM {v2}
            WHERE surface='' GROUP BY player_id) e JOIN players p ON p.id=e.player_id
            WHERE p.overall_elo IS NULL OR ABS(p.overall_elo-e.rating)>0.00051""") == 0,
    }
    failed = [name for name, ok in checks.items() if not ok]
    if failed:
        raise RuntimeError("核對唔過：" + "、".join(failed))
    return checks


def run(db: Path, backup_dir: Path, log_dir: Path, expected: int, since: str, until: str, expect_list: Path | None = None) -> dict:
    from tennis_wc.model import elo_history, match
    from tennis_wc.model.elo_builder import rebuild_all_ratings

    if not db.is_file():
        raise RuntimeError(f"搵唔到資料庫：{db}")
    if repair.PRODUCTION.exists() and db.samefile(repair.PRODUCTION) and expect_list is None:
        raise RuntimeError("寫正式庫要有 --expect-list（副本彩排嘅逐場清單）")
    wanted = json.loads(expect_list.read_text(encoding="utf-8")) if expect_list else None
    if expect_list and not (isinstance(wanted, dict) and set(wanted) == {"rows", "refs"}
                            and len(wanted["rows"]) == 2 * expected and len(wanted["refs"]) == expected):
        raise RuntimeError("逐場清單格式或者行數唔啱")
    if f"{datetime.now(timezone.utc):%Y-%m-%d}" >= (match.ELO_V2_SINCE or "9999"):
        raise RuntimeError(f"撤回監察 {match.ELO_V2_SINCE} 已經開始計，而家補收會溝埋補收前後；要改遲起計日")
    if not vac.mounted(backup_dir):
        raise RuntimeError(f"外置碟未掛載：{backup_dir}")
    with ExitStack() as stack:
        log_dir.mkdir(parents=True, exist_ok=True)
        for name in vac.LOCKS:
            handle = stack.enter_context((log_dir / name).open("a+"))
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError(f"網球工作行緊：{name}") from exc
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / f"tennis-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.sqlite3"
        report = {"backup": str(backup), "status": "started"}
        conn = sqlite3.connect(f"{db.resolve().as_uri()}?mode=rw", uri=True, timeout=BUSY_SECONDS, isolation_level=None)
        stack.callback(conn.close)                     # 未 COMMIT 就關＝回滾
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        elo_history.ensure_schema(conn)                # 會自己 commit，所以一定要喺交易之前
        try:
            conn.execute("BEGIN IMMEDIATE")            # 由而家到 COMMIT，其他人只可以讀
            before = vac.fingerprint(conn)
            if before["integrity_check"] != ["ok"]:
                raise RuntimeError("備份前資料庫檢查唔過")
            broken = conn.execute("SELECT COUNT(*) FROM pragma_foreign_key_check").fetchone()[0]
            reader = stack.enter_context(closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=BUSY_SECONDS)))
            with closing(sqlite3.connect(backup)) as copy:
                reader.backup(copy)
                if vac.fingerprint(copy) != before:
                    raise RuntimeError("備份同原本唔同")
            reader.close()
            first, observed = (conn.execute(f"SELECT COALESCE(MAX(id),0) FROM {t}").fetchone()[0]
                               for t in ("player_match_history", "history_observations"))
            frozen = digests(conn, first, observed)
            report["coverage_before"] = coverage(conn, since)
            conn.execute("CREATE TEMP TRIGGER te_keep_raw BEFORE INSERT ON main.raw_api_responses "
                         "WHEN EXISTS (SELECT 1 FROM main.raw_api_responses WHERE id=NEW.id) "
                         "BEGIN SELECT RAISE(ABORT, '原始頁面唔准覆寫'); END")
            conn.set_authorizer(guard)
            plan = repair.repair(conn, since, until)
            added = plan["stats"].get("added_matches", 0)
            built = rebuild_all_ratings(conn)
            again = repair.repair(conn, since, until)["stats"].get("added_matches", 0)
            if again:
                raise RuntimeError(f"重跑仲會加 {again} 場")
            matches = added_list(conn, first)          # 所有寫入之後先核對
            if added != expected or len(matches) != 2 * expected:
                raise RuntimeError(f"補回 {added} 場（寫入 {len(matches)} 行），同核對過嘅 {expected} 場唔同")
            listed = {"rows": matches, "refs": sorted([m["day"], m["ref"], m["a_id"], m["b_id"]] for m in plan["matches"])}
            if len(listed["refs"]) != expected or (expect_list and listed != wanted):
                raise RuntimeError("補回場數啱，但逐場清單同副本彩排唔同")
            report["checks"] = verify(conn, first, observed, expected, built)
            changed = [name for name, value in digests(conn, first, observed).items() if frozen[name] != value]
            now = vac.fingerprint(conn)
            changed += other_changes(before, now)
            if changed:
                raise RuntimeError(f"唔應該郁嘅資料有變：{changed}")
            if now["tables"]["raw_api_responses"]["rows"] != before["tables"]["raw_api_responses"]["rows"] + 1:
                raise RuntimeError("原始頁面表應該淨係多一筆評分重建收據")
            if now["integrity_check"] != ["ok"] or conn.execute("SELECT COUNT(*) FROM pragma_foreign_key_check").fetchone()[0] != broken:
                raise RuntimeError("寫入後資料庫檢查唔過")
            report.update(built=built, coverage_after=coverage(conn, since), stats=plan["stats"], unreadable_days=plan["unreadable_days"])
            for suffix, content in ((".plan.json", plan), (".matches.json", listed)):   # 寫唔到就喺 COMMIT 之前停
                backup.with_suffix(suffix).write_text(json.dumps(content, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            report["status"] = "committing"
            conn.execute("COMMIT")
            report.update(status="ok", committed_at=datetime.now(timezone.utc).isoformat())
        except BaseException as exc:
            committing = report["status"] == "committing" and not conn.in_transaction
            report.update(status="提交結果未確定，要核實" if committing else "failed", error=f"{type(exc).__name__}: {exc}")
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            try:
                backup.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            except OSError as exc:                     # 報告寫唔到唔可以遮住真正結果
                print(f"報告寫唔到：{exc}；{json.dumps(report, ensure_ascii=False)}", file=sys.stderr)
        return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--backup-dir", type=Path, default=DEFAULT_BACKUP)
    parser.add_argument("--expect-added", type=int, required=True)
    parser.add_argument("--expect-list", type=Path, help="副本彩排留低嘅 .matches.json；正式庫必填")
    parser.add_argument("--since", default="2026-11-02")
    parser.add_argument("--until", default="2026-12-15")
    args = parser.parse_args()
    log_dir = Path(os.environ.get("TENNIS_LOG_DIR") or (args.db.resolve().parent / "data" / "logs"))
    try:
        print(json.dumps(run(args.db, args.backup_dir, log_dir, args.expect_added, args.since, args.until, args.expect_list), ensure_ascii=False, indent=1))
        return 0
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
