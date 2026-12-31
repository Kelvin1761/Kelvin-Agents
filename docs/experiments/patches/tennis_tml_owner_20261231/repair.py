#!/usr/bin/env python3
"""TML 掛錯人修正（2026-12-31，第三版：成場撤銷，再用正式入庫函數重匯）。預設 dry-run。

1. 八個編號逐個核實，唔過就跳過，寫入收據。
2. 由每個 TML endpoint 最新非空原檔，揀出名單編號嗰邊名＝目標名嘅所有列（全部年份）。
3. 重新綁定通過核實嘅編號。
4. 每列開一個 SAVEPOINT：入庫前先核對（身份有效、兩邊已解到球員、同場號舊行原檔比分＝新原檔比分），
   唔過就扣起；再用 ingest_sackmann._ingest_row 重匯得出正確一對（或者入庫跨來源去重）。
   然後將庫內同一場其他 ACTIVE TML 行標 SUPERSEDED，包括同賽事、同輪次、同場號嘅行（唔理日期同球員），
   同埋改過場號而原檔證據係同一場嘅行。入庫唔去重嘅場（RR／台維斯盃等），如果有同賽事、無序正確球員對、
   同日嘅 Sackmann 完整一對，都標 SUPERSEDED。只有 PlayerIdentityConflict 同明確資料核對不符先扣起（還原嗰場）；
   其他例外（sqlite3.Error、程式錯誤）成個交易回滾。
5. 唯一核心不變量：(a) 唔准有修正前冇嘅「同 player＋賽事＋輪次（RR 再加對手＋日期）」重複組；
   (b) SAVEPOINT 入面用正式入庫重播同一批列，要零新增、零改動；(c) players 除 Elo 欄外全表同修正前一樣
   （重匯會寫 current_rank／raw_response_id／updated_at／name，逐行還原）；(d) rankings_history 唔准郁
   （重匯唔寫排名，TEMP trigger 把關）。扣起場令 (b) 唔過 → 嗰個編號唔綁，成輪重做；其他唔過 → 回滾，非零退出。
   跨來源（TennisExplorer／Sackmann）同場並存係正式庫常態（總指揮裁定，EXP-20261224-35），只喺收據列數，唔擋。
6. 收據嘅退役／新建／原地改動清單由交易開始時 TEMP 快照同結束時集合差得出，數目＝DB 實際數。
全部寫入喺同一個 BEGIN IMMEDIATE。dry-run 照做晒，最後 ROLLBACK，所以 dry-run 都要寫鎖，只准喺副本跑。
--apply 必須配 --receipt 同 --backup；還原只用整庫備份。
"""
from __future__ import annotations

import argparse
from collections import Counter, OrderedDict, defaultdict
from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tennis-wong-choi" / "src"))

from tennis_wc.model.elo_builder import ELO_PROVIDERS  # noqa: E402
from tennis_wc.model.features.round_labels import normalise_round  # noqa: E402
from tennis_wc.model.history import active_clause  # noqa: E402
from tennis_wc.sources import entity_mapping, ingest_sackmann  # noqa: E402
from tennis_wc.sources.entity_mapping import PlayerIdentityConflict, existing_player_id  # noqa: E402
from tennis_wc.sources.identity import merge_holds  # noqa: E402
from tennis_wc.sources.name_matching import normalise_player_name as norm  # noqa: E402
from tennis_wc.sources.raw_response_store import utc_now  # noqa: E402
from tennis_wc.store.history_observations import _observe, history_event_key  # noqa: E402
from tennis_wc.store.payload_archive import read_payload  # noqa: E402

TML = ingest_sackmann.TML_PROVIDER_NAME
SACKMANN = ingest_sackmann.PROVIDER_NAME
REPAIR_TAG = "tml_owner_20261231"

# (TML 編號, 目標球員 id, 目標名, 日誌推出嘅現綁定)
TARGETS = (
    ("E0AC", 1207, "Mathys Erhard", 1190),
    ("K0DB", 4099, "Cannon Kingsley", 1180),
    ("G0AO", 1178, "Alastair Gray", 1203),
    ("K0FY", 1203, "Martin Krumich", 1203),
    ("RH62", 25600, "Mats Rosenkranz", 1203),
    ("D0LJ", 1829, "Diego Dedura", 1208),
    ("EA13", 291, "Moez Echargui", 246),
    ("B0OV", 1192, "Petr Brunclik", 1197),
)
# (錯主 player_id, 原檔編號, 2026-12-31 量到嘅 ACTIVE 行數；K0DB 未量)：只用嚟做剩餘錯行統計
GROUPS = (
    (1203, "RH62", 76), (1203, "G0AO", 33), (1208, "D0LJ", 83), (246, "EA13", 48),
    (1190, "E0AC", 31), (1199, "G0AO", 29), (1197, "B0OV", 26), (1180, "K0DB", None),
)
LISTED_KEYS = {t[0] for t in TARGETS}
TARGET_NAME = {t[0]: norm(t[2]) for t in TARGETS}
MAJORITY = 0.9          # 原檔最新一份入面，呢個編號嘅名要 ≥90% 係目標名
MIN_SOURCE_ROWS = 3
MAX_ATTEMPTS = 5

ELO_NOTE = {
    "players.overall_elo": "每日 run.py:138 build_sackmann_elo 全量重行 ACTIVE won=1 語料（elo_builder.py:66-79），"
                           "只更新有賽果嘅球員（elo_builder.py:211-231）；冇晒賽果嘅球員舊值殘留。",
    "player_match_history.opponent_elo": "每日重建按勝方 provider_match_id 同推算負方鍵寫（elo_builder.py:166-170、194-207）；"
                                         "新建行會更正，鍵對唔上嘅舊負方行唔會更新（原有限制）。",
    "player_elo_history_v2": "每次重建先 DELETE 再寫（elo_history.py:69），會自動更正。",
    "player_elo_history": "唔會自動更正：平時重建唔清表（elo_builder.py:233-235 只喺 shared 交易先 DELETE），"
                          "INSERT OR IGNORE 保留第一次見到嘅值（elo_history.py:113）。要跑 "
                          "tennis_wc.model.elo_builder.rebuild_all_ratings(conn)（elo_builder.py:39），即本程式 --apply --rebuild-elo。",
    "player_*_stats": "由 feature_builder 按需計，唔喺本程式範圍。",
    "players 其他欄": "--rebuild-elo 嘅 rebuild_all_ratings 會照正式 Elo 班寫 players.raw_response_id／updated_at"
                     "（elo_builder.py:214-217），喺不變量 (c) 檢查之後先做。",
}
ELO_TODO = ("player_elo_history 唔會自動更正、冇晒賽果嘅球員 overall_elo 會殘留：要再跑 repair.py --apply --rebuild-elo "
            "（冇搬行都會照做，內部叫 tennis_wc.model.elo_builder.rebuild_all_ratings(conn)）")
RESTORE = ("還原只用整庫備份：停晒寫入程序，核對 backup.sha256／bytes，再用 backup.path 整個檔覆蓋資料庫。"
           "收據清單只供核對，唔係還原方法。")
# 正式入庫拋出、屬於「明確資料核對不符」嘅 ValueError（ingest_sackmann.py:236、history_observations.py:66、93）
DATA_MISMATCH = ("cross-provider winner conflict", "history cannot list a player against themselves",
                 "conflicting facts for one event")
PLAYER_FREE = {"overall_elo", "surface_elo_json"}     # 不變量 (c) 唔比較嘅欄


class InvariantError(RuntimeError):
    def __init__(self, problems):
        super().__init__("; ".join(map(str, problems[:10])))
        self.problems = problems


class ReceiptError(RuntimeError):
    """COMMIT 已成功，但寫收據失敗。"""


class CommitUnknown(RuntimeError):
    """COMMIT 期間中斷，conn.in_transaction 已經 False，判斷唔到有冇提交。"""


class DatabaseChanged(RuntimeError):
    pass


class Hold(Exception):
    pass


def connect(path: Path):
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


class _Borrowed:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, *exc):
        return False        # 唔 commit：交易屬於本程式


def skip_rank(*_args, **_kwargs):
    """第 1 項：歷史重匯唔寫 rankings_history（下次正常入庫照寫）。"""
    return 0


@contextmanager
def borrowed(conn):
    """令正式入庫函數（佢哋自己開 get_connection）用返本程式嘅交易；排名唔寫。"""
    saved = ingest_sackmann.get_connection, entity_mapping.get_connection, ingest_sackmann._upsert_rank
    ingest_sackmann.get_connection = entity_mapping.get_connection = lambda: _Borrowed(conn)
    ingest_sackmann._upsert_rank = skip_rank
    try:
        yield
    finally:
        ingest_sackmann.get_connection, entity_mapping.get_connection, ingest_sackmann._upsert_rank = saved


def is_data_mismatch(exc):
    return isinstance(exc, ValueError) and str(exc).startswith(DATA_MISMATCH)


def _q(col):
    return '"' + col.replace('"', '""') + '"'


# ---------------------------------------------------------------- 交易開始快照（TEMP）

def player_cols(conn):
    return [r[1] for r in conn.execute("PRAGMA main.table_info(players)") if r[1] not in PLAYER_FREE]


def snapshot_start(conn):
    """全部 ACTIVE 行（id＋會被改嘅欄）、players 非 Elo 欄；rankings_history 加 TEMP trigger 禁寫。"""
    conn.execute("""CREATE TEMP TABLE tml_active0 AS SELECT id,provider_match_id,source_match_ref,supersedes_history_id
        FROM main.player_match_history WHERE history_status='ACTIVE'""")
    conn.execute("CREATE UNIQUE INDEX temp.tml_active0_id ON tml_active0(id)")
    conn.execute(f"CREATE TEMP TABLE tml_players0 AS SELECT {','.join(map(_q, player_cols(conn)))} FROM main.players")
    conn.execute("CREATE UNIQUE INDEX temp.tml_players0_id ON tml_players0(id)")
    if not conn.execute("SELECT 1 FROM main.sqlite_master WHERE type='table' AND name='rankings_history'").fetchone():
        raise RuntimeError("冇 rankings_history 表，唔似正式 schema")
    for op in ("INSERT", "UPDATE", "DELETE"):
        conn.execute(f"""CREATE TEMP TRIGGER tml_guard_rank_{op.lower()} BEFORE {op} ON rankings_history
            BEGIN SELECT RAISE(ABORT,'tml repair: rankings_history is read-only'); END""")


def snapshot_end(conn):
    for op in ("insert", "update", "delete"):
        conn.execute(f"DROP TRIGGER IF EXISTS temp.tml_guard_rank_{op}")
    conn.execute("DROP TABLE IF EXISTS temp.tml_active0")
    conn.execute("DROP TABLE IF EXISTS temp.tml_players0")


def restore_players(conn, ids=None):
    """將 players 非 Elo 欄逐行還原成交易開始時嘅值；回傳還原咗幾多行。"""
    others = [c for c in player_cols(conn) if c != "id"]
    differs = " OR ".join(f"p.{_q(c)} IS NOT players.{_q(c)}" for c in others)
    sets = ", ".join(f"{_q(c)}=(SELECT p.{_q(c)} FROM temp.tml_players0 p WHERE p.id=players.id)" for c in others)
    where = f"EXISTS (SELECT 1 FROM temp.tml_players0 p WHERE p.id=players.id AND ({differs}))"
    params = []
    if ids is not None:
        params = sorted({i for i in ids if i is not None})
        if not params:
            return 0
        where += f" AND id IN ({','.join('?' * len(params))})"
    return conn.execute(f"UPDATE players SET {sets} WHERE {where}", params).rowcount


def players_diff(conn):
    c = ",".join(map(_q, player_cols(conn)))
    return sorted({r[0] for r in conn.execute(f"""
        SELECT id FROM (SELECT {c} FROM main.players EXCEPT SELECT {c} FROM temp.tml_players0)
        UNION SELECT id FROM (SELECT {c} FROM temp.tml_players0 EXCEPT SELECT {c} FROM main.players)""")})


def rank_fp(conn):
    return list(conn.execute("SELECT count(*),coalesce(max(rowid),0) FROM rankings_history").fetchone())


def actual_changes(conn, base_max):
    """集合差：交易開始時 ACTIVE 而家唔係＝退役（連修正前值）；id>開始 max＝新建；仍 ACTIVE 但欄變＝原地改動。"""
    retired, updated = [], []
    for r in conn.execute("""SELECT h.*,a.provider_match_id AS a_pmid,a.source_match_ref AS a_ref,
            a.supersedes_history_id AS a_sup FROM temp.tml_active0 a JOIN main.player_match_history h ON h.id=a.id
            WHERE h.history_status<>'ACTIVE' OR a.provider_match_id IS NOT h.provider_match_id
               OR a.source_match_ref IS NOT h.source_match_ref OR a.supersedes_history_id IS NOT h.supersedes_history_id
            ORDER BY h.id"""):
        d = dict(r)
        now = {k: v for k, v in d.items() if not k.startswith("a_")}
        before = dict(now, history_status="ACTIVE", provider_match_id=d["a_pmid"], source_match_ref=d["a_ref"],
                      supersedes_history_id=d["a_sup"])
        after = {k: now[k] for k in ("history_status", "provider_match_id", "source_match_ref", "supersedes_history_id")}
        (retired if now["history_status"] != "ACTIVE" else updated).append(dict(id=now["id"], before=before, after=after))
    created = [dict(r) for r in conn.execute("SELECT * FROM player_match_history WHERE id>? ORDER BY id", (base_max,))]
    return dict(retired=retired, created=created, updated_in_place=updated)


def cross_source_overlap(conn, diff):
    """只列數（總指揮裁定唔擋）：新建 TML 勝方行，七日內有其他來源（連 composite）同一勝負球員對 ACTIVE 勝方行；
    舊退役 TML 勝方行本身已經係同一對嘅唔算新增。"""
    old_pairs = {(r["before"]["player_id"], r["before"]["opponent_id"]) for r in diff["retired"]
                 if r["before"]["source_provider"] == TML and r["before"]["won"] == 1}
    others = [*(p for p in ELO_PROVIDERS if p != TML), "composite"]   # composite 唔入 Elo，只列數
    hits = []
    for r in diff["created"]:
        if r["won"] != 1 or r["history_status"] != "ACTIVE" or (r["player_id"], r["opponent_id"]) in old_pairs:
            continue
        found = conn.execute(f"""SELECT id,source_provider FROM player_match_history WHERE {active_clause()} AND won=1
            AND source_provider IN ({','.join('?' * len(others))}) AND player_id=? AND opponent_id=?
            AND abs(julianday(match_date)-julianday(?))<=7""",
                             (*others, r["player_id"], r["opponent_id"], r["match_date"])).fetchall()
        if found:
            hits.append(dict(id=r["id"], ref=r["source_match_ref"], others=[list(x) for x in found]))
    return dict(new_matches=len(hits), by_source=dict(Counter(x[1] for h in hits for x in h["others"])), rows=hits)


def _iso(value):
    try:
        return datetime.strptime(str(value).strip(), "%Y%m%d").date().isoformat()
    except (TypeError, ValueError):
        return None


def rlabel(value):
    """輪次標籤：R128／QF 等正規化，Q1／Q2／RR 保留原字（normalise_round 會將佢哋全部變 UNKNOWN）。"""
    stage = normalise_round(value)
    return stage if stage != "UNKNOWN" else (str(value or "").strip().upper() or "UNKNOWN")


def _score(value):
    return " ".join(str(value or "").split()).upper()


def same_score(a, b):
    return not a["score"] or not b["score"] or a["score"] == b["score"]


def _slim(item, pos):
    g = lambda k: str(item.get(k) or "").strip()
    return dict(pos=pos, date=_iso(item.get("tourney_date")), round=item.get("round"), rl=rlabel(item.get("round")),
                tourney=g("tourney_id"), num=g("match_num"), score=_score(item.get("score")),
                winner_id=g("winner_id"), winner_name=item.get("winner_name") or "",
                loser_id=g("loser_id"), loser_name=item.get("loser_name") or "")


class Payloads:
    """每份原檔解一次，留場號索引；空 body 用同 endpoint 最新非空嗰份。"""

    def __init__(self, conn):
        self.conn, self.by_rid, self.latest_by_ep, self.index_of = conn, {}, {}, {}
        self._parsed = OrderedDict()

    def items(self, rid):
        if rid in self._parsed:
            self._parsed.move_to_end(rid)
            return self._parsed[rid]
        row = self.conn.execute("SELECT response_json FROM raw_api_responses WHERE id=? AND status_code=200",
                                (rid,)).fetchone()
        items = None
        if row:
            text = read_payload(self.conn, "raw_response", rid, row[0] or "")
            try:
                items = json.loads(text) if text else None
            except ValueError:
                items = None
        items = items if isinstance(items, list) else None
        self._parsed[rid] = items
        while len(self._parsed) > 4:
            self._parsed.popitem(last=False)
        return items

    def index(self, rid):
        if rid not in self.index_of:
            items = self.items(rid)
            index = None
            if items is not None:
                index = defaultdict(list)
                for pos, item in enumerate(items):
                    if isinstance(item, dict):
                        s = _slim(item, pos)
                        index[(s["tourney"], s["num"])].append(s)
                index = dict(index)
            self.index_of[rid] = index
        return self.index_of[rid]

    def meta(self, rid):
        row = self.conn.execute("""SELECT provider_name,endpoint,request_params_json,entity_external_id
            FROM raw_api_responses WHERE id=?""", (rid,)).fetchone()
        if not row:
            return None
        try:
            kind = json.loads(row["request_params_json"] or "{}").get("kind")
        except ValueError:
            kind = None
        kind = kind or str(row["entity_external_id"] or "").rsplit("-", 1)[0] or None
        return dict(provider=row["provider_name"], endpoint=row["endpoint"], kind=kind)

    def latest(self, provider, endpoint):
        key = (provider, endpoint)
        if key not in self.latest_by_ep:
            self.latest_by_ep[key] = (None, None)
            for (rid,) in self.conn.execute("""SELECT id FROM raw_api_responses WHERE provider_name=? AND endpoint=?
                    AND status_code=200 ORDER BY id DESC""", key).fetchall():
                if self.index(rid) is not None:
                    self.latest_by_ep[key] = (rid, self.index(rid))
                    break
        return self.latest_by_ep[key]

    def for_row(self, rid):
        if rid not in self.by_rid:
            index = self.index(rid) if rid is not None else None
            if index is not None:
                self.by_rid[rid] = (rid, index)
            else:
                m = self.meta(rid) if rid is not None else None
                self.by_rid[rid] = self.latest(m["provider"], m["endpoint"]) if m else (None, None)
        return self.by_rid[rid]


def parse_ref(ref):
    ref = str(ref or "").split("::retired::")[0]
    body, _, side = ref.rpartition("-")
    if not ref.startswith("ATP-") or side not in ("winner", "loser"):
        return None
    tourney, _, num = body[4:].rpartition("-")
    return (body, tourney, num, side) if tourney and num else None


def ref_of(row):
    return str(row["source_match_ref"] or row["provider_match_id"])


def evidence(payloads, row, tourney, num):
    """呢條行自己原檔（空就用同 endpoint 最新）入面同號同輪嗰列；唔係剛好一列就當冇證據。"""
    _, index = payloads.for_row(row["raw_response_id"])
    hits = [c for c in (index or {}).get((tourney, num), []) if c["rl"] == rlabel(row["round"])]
    return hits[0] if len(hits) == 1 else None


def fetch(conn, hid):
    row = conn.execute("SELECT * FROM player_match_history WHERE id=?", (hid,)).fetchone()
    return dict(row) if row else None


def max_id(conn, table):
    return conn.execute(f"SELECT coalesce(max(id),0) FROM {table}").fetchone()[0]


def marks(conn):
    return max_id(conn, "player_match_history"), max_id(conn, "history_observations")


def binding(conn, key):
    row = conn.execute("""SELECT * FROM provider_entities WHERE provider_name=? AND entity_type='player'
        AND provider_entity_id=?""", (TML, key)).fetchone()
    return dict(row) if row else None


def tml_endpoints(conn):
    return [r[0] for r in conn.execute("""SELECT DISTINCT endpoint FROM raw_api_responses WHERE provider_name=?
        AND entity_type='match_history' AND status_code=200 ORDER BY endpoint""", (TML,)).fetchall()]


# ---------------------------------------------------------------- 1. 核實名單

def verify(conn, payloads, dropped=()):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(players)")}
    holds = merge_holds(conn)
    counts = {key: Counter() for key in LISTED_KEYS}
    for endpoint in tml_endpoints(conn):
        _, index = payloads.latest(TML, endpoint)
        for items in (index or {}).values():
            for s in items:
                for side in ("winner", "loser"):
                    if s[side + "_id"] in counts:
                        counts[s[side + "_id"]][norm(s[side + "_name"])] += 1
    results = {}
    for key, pid, name, expected_old in TARGETS:
        reasons = []
        p = conn.execute("SELECT * FROM players WHERE id=?", (pid,)).fetchone()
        if p is None:
            reasons.append("目標球員唔存在")
        else:
            if norm(p["name"]) != norm(name):
                reasons.append(f"目標名唔同名單：{p['name']!r}")
            if p["tour"] != "ATP":
                reasons.append(f"目標 tour={p['tour']!r}")
            if "canonical_player_id" in cols and p["canonical_player_id"] is not None:
                reasons.append(f"目標已併入 {p['canonical_player_id']}")
        if pid in holds:
            reasons.append("目標喺 player_merge_holds")
        bound = binding(conn, key)
        if bound and bound["internal_entity_id"] not in (pid, expected_old):
            reasons.append(f"現綁定 {bound['internal_entity_id']} 唔係預期舊值亦唔係目標")
        names = counts[key]
        total = sum(names.values())
        share = names[norm(name)] / total if total else 0.0
        if total < MIN_SOURCE_ROWS or share < MAJORITY:
            reasons.append(f"原檔最新一份目標名只佔 {names[norm(name)]}/{total}")
        if key in dropped:
            reasons.append("扣起場入庫重播會新增或改行（第 8 項），唔重新綁")
        results[key] = dict(key=key, target=pid, target_name=p["name"] if p else name, listed_name=name,
                            expected_old=expected_old, binding_before=bound, source_names=dict(names),
                            source_share=round(share, 4), reasons=reasons)
    # 目標唔可以仲綁住另一個名嘅 TML 編號（今輪會搬走嘅唔計）；一個唔過可能連累另一個，所以迭代。
    changed = True
    while changed:
        changed = False
        ok = {k for k, r in results.items() if not r["reasons"]}
        for k in ok:
            r = results[k]
            for other, label in conn.execute("""SELECT provider_entity_id,entity_name FROM provider_entities
                    WHERE provider_name=? AND entity_type='player' AND internal_entity_id=? AND provider_entity_id<>?""",
                                             (TML, r["target"], k)).fetchall():
                if other not in ok and norm(label or "") != norm(r["listed_name"]):
                    r["reasons"].append(f"目標仲綁住 TML 編號 {other}（{label}）")
                    changed = True
                    break
            if changed:
                break
    return results


# ---------------------------------------------------------------- 2. 揀列

def select_rows(payloads, conn, verified):
    want = {k: norm(r["listed_name"]) for k, r in verified.items()}
    rows, skipped = [], []
    for endpoint in tml_endpoints(conn):
        rid, index = payloads.latest(TML, endpoint)
        if index is None:
            continue
        kind, items = payloads.meta(rid)["kind"], payloads.items(rid)
        for (t, n), same in index.items():
            for s in same:
                listed = [x for x in ("winner", "loser") if s[x + "_id"] in LISTED_KEYS]
                ok = [x for x in listed if want.get(s[x + "_id"]) == norm(s[x + "_name"])]
                if not ok:
                    continue
                base = dict(raw=rid, pos=s["pos"], ref=f"ATP-{t}-{n}", round=s["round"], date=s["date"])
                if len(ok) != len(listed):
                    skipped.append(dict(base, reason="另一邊係名單編號但未核實或者名唔同"))
                elif sum(c["rl"] == s["rl"] for c in same) > 1:
                    skipped.append(dict(base, reason="原檔同號同輪多過一列"))
                else:
                    rows.append(dict(base, kind=kind, tourney=t, num=n, rl=s["rl"], slim=s,
                                     keys=[s[x + "_id"] for x in listed], item=dict(items[s["pos"]])))
    rows.sort(key=lambda r: (r["raw"], r["pos"]))
    return rows, skipped


# ---------------------------------------------------------------- 3. 綁定

def apply_bindings(conn, verified, now):
    out = []
    for key, r in sorted(verified.items()):
        before = binding(conn, key)
        if before and before["internal_entity_id"] == r["target"] and before["entity_name"] == r["target_name"]:
            continue
        if before:
            n = conn.execute("""UPDATE provider_entities SET internal_entity_id=?,entity_name=?,updated_at=?
                WHERE id=? AND internal_entity_id=? AND entity_name IS ?""",
                             (r["target"], r["target_name"], now, before["id"], before["internal_entity_id"],
                              before["entity_name"])).rowcount
            if n != 1:
                raise RuntimeError(f"binding {key} changed during repair")
        else:
            conn.execute("""INSERT INTO provider_entities(provider_name,entity_type,provider_entity_id,
                internal_entity_id,entity_name,confidence_score,created_at,updated_at) VALUES (?,'player',?,?,?,1.0,?,?)""",
                         (TML, key, r["target"], r["target_name"], now, now))
        out.append(dict(key=key, before=before, after=binding(conn, key)))
    return out


# ---------------------------------------------------------------- 4. 每場：重匯＋撤銷

def ingest(conn, src, now):
    """正式入庫逐列函數；去重口徑同 ingest_tml_low_tier_history（ingest_sackmann.py:107-113）。"""
    stats = dict(matches=0, player_rows=0, ranking_rows=0, skipped_duplicates=0, skipped_invalid_identities=0,
                 held_identity_conflicts=0, held=[])
    with borrowed(conn):
        ingest_sackmann._ingest_row("ATP", dict(src["item"]), src["raw"], TML,
                                    SACKMANN if src["kind"] == "ATP_MAIN" else None, now, stats)
    return stats


def event_key_for(tourney, round_raw, date, p, q, ref):
    return history_event_key(dict(source_provider=TML, tour="ATP", tournament_external_id=tourney, match_date=date,
                                  round=round_raw, player_id=p, opponent_id=q), ref)


def tourney_rows(conn, tourneys):
    cache, ts = defaultdict(set), sorted(tourneys)
    for i in range(0, len(ts), 500):
        chunk = ts[i:i + 500]
        for hid, t in conn.execute(f"""SELECT id,tournament_external_id FROM player_match_history WHERE source_provider=?
                AND history_status='ACTIVE' AND tournament_external_id IN ({','.join('?' * len(chunk))})""", (TML, *chunk)):
            cache[t].add(hid)
    return cache


def same_match(conn, payloads, cache, src, W, L):
    """庫內同一場嘅 ACTIVE TML 行：同號同輪（唔理日期、球員；比分有就要一致），或者改過場號而原檔證據同一場。"""
    s, rows, conflicts = src["slim"], [], []
    for hid in sorted(cache.get(src["tourney"], ())):
        r = fetch(conn, hid)
        if r["history_status"] != "ACTIVE" or rlabel(r["round"]) != src["rl"]:
            continue
        p = parse_ref(ref_of(r))
        if not p:
            continue
        ev = evidence(payloads, r, p[1], p[2])
        if p[2] == src["num"]:
            (rows if ev is None or same_score(ev, s) else conflicts).append(r)
        elif (src["rl"] != "RR" and {r["player_id"], r["opponent_id"]} & {W, L} and ev is not None
              and (ev["winner_id"], ev["loser_id"]) == (s["winner_id"], s["loser_id"]) and same_score(ev, s)):
            rows.append(r)
        elif (src["rl"] != "RR" and {r["player_id"], r["opponent_id"]} == {W, L} and ev is not None
              and (ev["winner_id"], ev["loser_id"]) == (s["winner_id"], s["loser_id"])):
            conflicts.append(r)                                        # 改過場號但比分唔同：正式 upsert 會認返佢，要先扣起
    return rows, conflicts


def sackmann_pair(conn, tourney, date, W, L):
    rows = [dict(r) for r in conn.execute(f"""SELECT * FROM player_match_history WHERE source_provider=? AND
        {active_clause()} AND tour='ATP' AND tournament_external_id=? AND match_date=? AND
        ((player_id=? AND opponent_id=?) OR (player_id=? AND opponent_id=?))""", (SACKMANN, tourney, date, W, L, L, W))]
    shape = sorted((r["player_id"], int(r["won"])) for r in rows)
    return rows if shape == sorted([(W, 1), (L, 0)]) else []     # 唔完整就唔郁，交不變量 (a) 判


def supersede(conn, row, now, note):
    """照 upsert_history_observation（history_observations.py:100-104）：記觀察，標 SUPERSEDED，provider_match_id
    加 ::retired::<id>，令 UNIQUE(source_provider,provider_match_id,player_id) 唔會同新行（hc1-…）撞。
    冇改名嘅 DISPUTED／舊退役行如果撞鍵，入庫會 sqlite3.IntegrityError → 唔當扣起，成個交易回滾、非零退出，
    收據列出 error，交總指揮人手睇。"""
    _observe(conn, {**row, **note}, "SUPERSEDED", now)
    changed = conn.execute("""UPDATE player_match_history SET history_status='SUPERSEDED',provider_match_id=?
        WHERE id=? AND history_status='ACTIVE' AND player_id=? AND opponent_id=?""",
                           (f"{row['provider_match_id']}::retired::{row['id']}", row["id"],
                            row["player_id"], row["opponent_id"])).rowcount
    if changed != 1:
        raise RuntimeError(f"history {row['id']} changed during repair")


def resolve(conn, s):
    return (existing_player_id(conn, TML, s["winner_id"], s["winner_name"], "ATP"),
            existing_player_id(conn, TML, s["loser_id"], s["loser_name"], "ATP"))


def process(conn, payloads, cache, src, bound, now):
    s, t = src["slim"], src["tourney"]
    # 入庫前核對（第 4 項）：正式 upsert 會自己退役同一對舊行，核對要喺佢之前做先睇得到舊行。
    if (not ingest_sackmann._parse_tourney_date(src["item"].get("tourney_date"))
            or not ingest_sackmann._has_valid_player_identities(src["item"])):
        raise Hold("原檔列身份／日期無效，入庫唔收")
    W, L = resolve(conn, s)
    if W is None or L is None:
        raise Hold("入庫前解唔到球員（入庫會新建球員）")
    if W == L:
        raise Hold("自己對自己")
    _, conflicts = same_match(conn, payloads, cache, src, W, L)
    if conflicts:
        raise Hold(f"同場號行自己原檔比分唔一致：{[r['id'] for r in conflicts]}")
    top = max_id(conn, "player_match_history")
    stats = ingest(conn, src, now)
    restored = restore_players(conn, (W, L))
    if stats["skipped_invalid_identities"]:
        raise Hold("原檔列身份無效，入庫唔收")
    if resolve(conn, s) != (W, L):
        raise Hold(f"入庫後球員解析唔同入庫前：{resolve(conn, s)} vs {(W, L)}")
    for key in (s["winner_id"], s["loser_id"]):
        now_id = (binding(conn, key) or {}).get("internal_entity_id")
        if key in bound and now_id != bound[key]:
            raise Hold(f"入庫會將 TML 編號 {key} 由 {bound[key]} 改綁去 {now_id}")
    event = event_key_for(t, src["item"].get("round"), s["date"], W, L, f"{src['ref']}-winner")
    dedup = bool(stats["skipped_duplicates"])
    pair = [dict(r) for r in conn.execute("""SELECT * FROM player_match_history WHERE source_provider=? AND
        canonical_event_key=? AND history_status='ACTIVE' AND player_id IN (?,?)""", (TML, event, W, L))]
    if not dedup and sorted((r["player_id"], r["opponent_id"], int(r["won"])) for r in pair) != sorted(
            [(W, L, 1), (L, W, 0)]):
        raise Hold(f"入庫後唔係完整一對：{[(r['id'], r['player_id'], r['won']) for r in pair]}")
    keep = set() if dedup else {r["id"] for r in pair}
    cache[t].update(r[0] for r in conn.execute("""SELECT id FROM player_match_history WHERE id>? AND source_provider=?
        AND tournament_external_id=?""", (top, TML, t)))
    same, conflicts = same_match(conn, payloads, cache, src, W, L)
    if conflicts:
        raise Hold(f"同場號行自己原檔比分唔一致：{[r['id'] for r in conflicts]}")
    retire = [r for r in same if r["id"] not in keep]
    sack = [] if dedup else sackmann_pair(conn, t, s["date"], W, L)
    note = dict(repair=REPAIR_TAG, source_ref=src["ref"], corrected_winner_id=W, corrected_loser_id=L)
    for r in retire + sack:
        supersede(conn, r, now, note)
    links = []
    for r in pair:
        if r["id"] in keep and r["id"] > top and r["supersedes_history_id"] is None:
            same_side = [x for x in retire if int(x["won"]) == int(r["won"])]
            same_side.sort(key=lambda x: parse_ref(ref_of(x))[2] != src["num"])
            if same_side:
                conn.execute("UPDATE player_match_history SET supersedes_history_id=? WHERE id=?",
                             (same_side[0]["id"], r["id"]))
                _observe(conn, fetch(conn, r["id"]), "SUPERSEDES_LINKED", now)
                links.append([r["id"], same_side[0]["id"]])
    created = [r[0] for r in conn.execute("SELECT id FROM player_match_history WHERE id>?", (top,))]
    # 過程記錄只供閱讀；收據數目以 actual_changes 集合差為準。
    return dict(ref=src["ref"], round=src["round"], raw=src["raw"], kind=src["kind"], W=W, L=L, dedup=dedup,
                event=event, keep=sorted(keep), created=created, retired_ids=[r["id"] for r in retire],
                sackmann_retired_ids=[r["id"] for r in sack], links=links, players_restored=restored)


def process_all(conn, payloads, rows, now):
    bound = {r[0]: r[1] for r in conn.execute("""SELECT provider_entity_id,internal_entity_id FROM provider_entities
        WHERE provider_name=? AND entity_type='player'""", (TML,))}
    cache = tourney_rows(conn, {r["tourney"] for r in rows})
    done, held = [], []
    for i, src in enumerate(rows):
        conn.execute("SAVEPOINT tml_match")
        try:
            done.append(dict(process(conn, payloads, cache, src, bound, now), index=i))
        except (Hold, PlayerIdentityConflict, ValueError) as exc:     # 只有呢幾種先扣起；其他直接回滾成個交易
            if isinstance(exc, ValueError) and not isinstance(exc, PlayerIdentityConflict) and not is_data_mismatch(exc):
                raise
            conn.execute("ROLLBACK TO SAVEPOINT tml_match")
            reason = str(exc) if isinstance(exc, Hold) else f"{type(exc).__name__}: {exc}"
            held.append(dict(index=i, ref=src["ref"], round=src["round"], raw=src["raw"], keys=src["keys"],
                             identity_conflict=isinstance(exc, PlayerIdentityConflict), reason=reason))
        conn.execute("RELEASE SAVEPOINT tml_match")
    return done, held


# ---------------------------------------------------------------- 5. 不變量

def dup_groups(conn):
    """ACTIVE TML ATP 行（跨來源並存係現有常態，唔擋）：同 player＋賽事＋輪次（RR 再加對手＋日期）多過一條。"""
    conn.create_function("tml_rl", 1, rlabel, deterministic=True)
    sql = f"""SELECT player_id,tournament_external_id,r,o,d,group_concat(id) FROM (
        SELECT id,player_id,tournament_external_id,tml_rl(round) AS r,
               CASE WHEN tml_rl(round)='RR' THEN opponent_id END AS o,
               CASE WHEN tml_rl(round)='RR' THEN match_date END AS d
        FROM player_match_history WHERE source_provider=? AND tour='ATP' AND {active_clause()})
        GROUP BY 1,2,3,4,5 HAVING count(*)>1"""
    return {"|".join(map(str, r[:5])): sorted(int(x) for x in r[5].split(",")) for r in conn.execute(sql, (TML,))}


def replay(conn, rows):
    """(b)：SAVEPOINT 入面逐列再行正式入庫，記低有新增／改動或者資料核對不符嘅列，之後成個 SAVEPOINT 還原
    （所以重播寫嘅 players／tournaments 都會還原）。身份衝突同 _ingest_rows 一樣扣起唔算；其他例外直接拋出 → 回滾。"""
    changed = []
    conn.execute("SAVEPOINT tml_replay")
    try:
        now = utc_now()
        for i, src in enumerate(rows):
            before, error = marks(conn), None
            try:
                ingest(conn, src, now)
            except PlayerIdentityConflict:
                pass                       # _ingest_rows 一樣會扣起（ingest_sackmann.py:153）
            except ValueError as exc:      # _ingest_rows 唔接，會令成份檔失敗
                if not is_data_mismatch(exc):
                    raise
                error = f"{type(exc).__name__}: {exc}"
            if error or marks(conn) != before:
                changed.append(dict(index=i, ref=src["ref"], round=src["round"], raw=src["raw"], error=error))
    finally:
        conn.execute("ROLLBACK TO SAVEPOINT tml_replay")
        conn.execute("RELEASE SAVEPOINT tml_replay")
    return changed


def residual_scan(conn, payloads):
    """獨立逐行：錯主身上，自己原檔同號同邊同輪嘅列寫住名單編號、名＝目標名嘅 ACTIVE 行。日期唔同另列未能核實。"""
    out = {}
    for w, k, _ in GROUPS:
        res = dict(confirmed=[], unverified_date=[])
        for r in conn.execute("""SELECT id,round,match_date,raw_response_id,source_match_ref,provider_match_id
                FROM player_match_history WHERE source_provider=? AND history_status='ACTIVE' AND player_id=?""",
                              (TML, w)).fetchall():
            p = parse_ref(ref_of(r))
            if not p:
                continue
            _, index = payloads.for_row(r["raw_response_id"])
            hits = [c for c in (index or {}).get((p[1], p[2]), []) if c["rl"] == rlabel(r["round"])
                    and c[p[3] + "_id"] == k and norm(c[p[3] + "_name"]) == TARGET_NAME[k]]
            if hits:
                res["confirmed" if any(c["date"] == r["match_date"] for c in hits) else "unverified_date"].append(r["id"])
        out[f"{w}/{k}"] = res
    return out


def counts(conn):
    one = lambda sql, *a: conn.execute(sql, a).fetchone()[0]
    return dict(history=one("SELECT count(*) FROM player_match_history"),
                history_max=max_id(conn, "player_match_history"),
                observations_max=max_id(conn, "history_observations"),
                provider_entities=one("SELECT count(*) FROM provider_entities"))


def check(conn, base, rows, done, held):
    problems = []
    if conn.execute("SELECT count(*) FROM player_match_history WHERE id<=?", (base["counts"]["history_max"],)
                    ).fetchone()[0] != base["counts"]["history"]:
        problems.append("舊行數目變咗（有行被刪？）")
    reactivated = base["inactive"] - {r[0] for r in conn.execute(
        "SELECT id FROM player_match_history WHERE history_status<>'ACTIVE'")}
    if reactivated:
        problems.append(f"舊 SUPERSEDED 行變返 ACTIVE：{sorted(reactivated)[:10]}")
    restore_players(conn)                                   # 兜底：全表再還原一次
    changed_players = players_diff(conn)
    if changed_players:
        problems.append(f"(c) players 非 Elo 欄同修正前唔同：{changed_players[:20]}")
    if rank_fp(conn) != base["ranks"]:
        problems.append(f"(d) rankings_history 有增減：{base['ranks']} → {rank_fp(conn)}")
    after = dup_groups(conn)
    new_dups = {k: v for k, v in after.items() if len(v) > len(base["dups"].get(k, ()))}
    for k, v in list(new_dups.items())[:50]:
        problems.append(f"(a) 新重複組 {k}：{v}")
    changed = replay(conn, rows)
    held_idx = {h["index"] for h in held}
    for c in changed:
        if c["index"] not in held_idx:
            problems.append(f"(b) 重播有新增／改動：{c['ref']} {c['round']} raw={c['raw']} {c['error'] or ''}".rstrip())
    return problems, dict(new_duplicate_groups=new_dups, replay_changed=changed, players_changed=changed_players)


# ---------------------------------------------------------------- 主流程（喺 BEGIN IMMEDIATE 入面）

def repair(conn, payloads):
    snapshot_start(conn)
    base = dict(counts=counts(conn), ranks=rank_fp(conn), dups=dup_groups(conn),
                inactive={r[0] for r in conn.execute("SELECT id FROM player_match_history WHERE history_status<>'ACTIVE'")},
                residual=residual_scan(conn, payloads))
    dropped, attempts = set(), []
    while True:
        results = verify(conn, payloads, dropped)
        verified = {k: r for k, r in results.items() if not r["reasons"]}
        now = utc_now()
        conn.execute("SAVEPOINT tml_attempt")
        bindings = apply_bindings(conn, verified, now)
        rows, skipped = select_rows(payloads, conn, verified)
        done, held = process_all(conn, payloads, rows, now)
        problems, checks = check(conn, base, rows, done, held)
        held_idx = {h["index"]: h for h in held}
        blame = {k for c in checks["replay_changed"] if c["index"] in held_idx
                 for k in held_idx[c["index"]]["keys"] if k in verified}
        attempts.append(dict(verified=sorted(verified), dropped_now=sorted(blame), problems=len(problems),
                             held=[[h["ref"], h["reason"]] for h in held]))
        if blame and not problems and len(attempts) < MAX_ATTEMPTS:
            conn.execute("ROLLBACK TO SAVEPOINT tml_attempt")
            conn.execute("RELEASE SAVEPOINT tml_attempt")
            dropped |= blame
            continue
        if blame:
            problems.append(f"扣起場重播仍有改動：{sorted(blame)}")
        conn.execute("RELEASE SAVEPOINT tml_attempt")
        break
    after = counts(conn)
    diff = actual_changes(conn, base["counts"]["history_max"])
    overlap = cross_source_overlap(conn, diff)
    snapshot_end(conn)
    residual_after = residual_scan(conn, payloads)
    by_key = Counter(k for d in done for k in rows[d["index"]]["keys"])
    summary = dict(
        verified=sorted(verified), skipped={k: r["reasons"] for k, r in results.items() if r["reasons"]},
        dropped_by_rule8=sorted(dropped), binding_changes=len(bindings), source_rows=len(rows),
        source_rows_skipped=len(skipped), matches_done=len(done), matches_by_key=dict(by_key),
        matches_held=len(held), hold_reasons=dict(Counter(h["reason"].split("：")[0] for h in held)),
        rows_retired=len(diff["retired"]),
        rows_retired_by_source=dict(Counter(r["before"]["source_provider"] for r in diff["retired"])),
        rows_created=len(diff["created"]), rows_updated_in_place=len(diff["updated_in_place"]),
        observations_added=after["observations_max"] - base["counts"]["observations_max"],
        players_restored=sum(d["players_restored"] for d in done),
        cross_source_overlap_new=overlap["new_matches"],
        residual={k: dict(before={x: len(v) for x, v in base["residual"][k].items()},
                          after={x: len(v) for x, v in residual_after[k].items()},
                          measured_20261231=n) for w, k2, n in GROUPS for k in [f"{w}/{k2}"]},
        problems=len(problems))
    players = {r["target"] for r in verified.values()} | {w for w, _, _ in GROUPS}
    players |= {p for d in done for p in (d["W"], d["L"])}
    players |= {r["before"][c] for r in diff["retired"] for c in ("player_id", "opponent_id")}
    players |= {r[c] for r in diff["created"] for c in ("player_id", "opponent_id")}
    return dict(summary=summary, verification=results, attempts=attempts, bindings=bindings,
                skipped_rows=skipped, held=held, matches=done, checks=checks, problems=problems,
                changes=diff, cross_source_overlap=overlap,
                before_counts=base["counts"], after_counts=after, residual_before_ids=base["residual"],
                residual_after_ids=residual_after, players=sorted(players),
                changed=bool(bindings) or after != base["counts"] or any(diff.values()))


# ---------------------------------------------------------------- Elo

def rated_players(conn):
    marks_ = ",".join("?" * len(ELO_PROVIDERS))
    out = set()
    for a, b in conn.execute(f"""SELECT player_id,opponent_id FROM player_match_history WHERE won=1
            AND source_provider IN ({marks_}) AND {active_clause()}""", ELO_PROVIDERS):
        out.update((a, b))
    return out


def rebuild_elo(conn, affected, had_rows_before):
    from tennis_wc.model.elo_builder import rebuild_all_ratings
    snap = lambda: {r[0]: r[1] for r in conn.execute("SELECT id,overall_elo FROM players")}
    before = snap()
    hist_before = {r[0] for r in conn.execute("SELECT DISTINCT player_id FROM player_elo_history")}
    result = rebuild_all_ratings(conn)
    cleared = []
    for pid in sorted(set(affected) & hist_before):   # 同 repair_player_identity.py:762-767
        if not conn.execute("SELECT 1 FROM player_elo_history_v2 WHERE player_id=? LIMIT 1", (pid,)).fetchone():
            conn.execute("UPDATE players SET overall_elo=NULL,surface_elo_json=NULL WHERE id=?", (pid,))
            cleared.append(pid)
    after, has_now = snap(), rated_players(conn)
    row = lambda pid: dict(player_id=pid, before_overall_elo=before[pid], after_overall_elo=after.get(pid))
    no_results = sorted(pid for pid in before if before[pid] is not None
                        and (pid not in had_rows_before or pid not in has_now))
    return dict(result, cleared_overall_elo=cleared,
                no_results_players=[dict(row(pid), had_results_before=pid in had_rows_before,
                                         has_results_after=pid in has_now) for pid in no_results],
                affected_players=[row(pid) for pid in sorted(affected) if pid in before])


# ---------------------------------------------------------------- 檔案

def fingerprint(conn):
    fp = dict(data_version=conn.execute("PRAGMA data_version").fetchone()[0])
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for t in ("player_match_history", "history_observations", "provider_entities", "players", "raw_api_responses",
              "player_elo_history", "player_elo_history_v2", "rankings_history"):
        if t in have:
            fp[t] = list(conn.execute(f"SELECT count(*),coalesce(max(rowid),0) FROM {t}").fetchone())
    return fp


def file_sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _tmp(path):
    return path.with_name(path.name + ".tmp")


def _fsync_dir(path):
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _exclusive(path):
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))


def check_paths(db, receipt, backup):
    """db、收據、備份、兩個 .tmp 互不相同，而且（除 db）全部未存在。"""
    paths = [p for x in (receipt, backup) if x is not None for p in (x, _tmp(x))]
    resolved = [Path(db).resolve()] + [p.resolve() for p in paths]
    if len(set(resolved)) != len(resolved):
        raise ValueError(f"db／收據／備份／.tmp 路徑撞名：{[str(p) for p in resolved]}")
    for p in paths:
        if p.exists():
            raise FileExistsError(f"已存在，唔覆寫：{p}")


def make_backup(conn, path: Path):
    """O_EXCL 佔住最終路徑同 .tmp；寫入 .tmp → quick_check → fsync → os.replace。"""
    tmp = _tmp(path)
    _exclusive(path)
    _exclusive(tmp)
    dst = sqlite3.connect(tmp)
    try:
        conn.backup(dst)
        check = [tuple(r) for r in dst.execute("PRAGMA quick_check").fetchall()]
    finally:
        dst.close()
    if check != [("ok",)]:
        raise RuntimeError(f"備份 quick_check 唔過：{check[:3]}")
    fd = os.open(tmp, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)
    _fsync_dir(path)
    return dict(path=str(path.resolve()), sha256=file_sha(path), bytes=path.stat().st_size, quick_check="ok",
                taken_at=utc_now())


def _commit(conn):
    conn.execute("COMMIT")


def _write(path, data):
    """原子寫：tmp → fsync → os.replace → fsync 目錄。"""
    if path is None:
        return
    tmp = _tmp(path)
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, default=str)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    _fsync_dir(path)


def run(db: Path, *, apply=False, receipt: Path | None = None, backup: Path | None = None, rebuild=False):
    db = Path(db)
    if not db.exists():
        raise FileNotFoundError(db)
    receipt = Path(receipt) if receipt is not None else None
    backup = Path(backup) if backup is not None else None
    if apply and (receipt is None or backup is None):
        raise ValueError("--apply 必須配 --receipt 同 --backup")
    if rebuild and not apply:
        raise ValueError("--rebuild-elo 要配 --apply")
    check_paths(db, receipt, backup if apply else None)
    record = dict(repair=REPAIR_TAG, db=str(db.resolve()), status="started", started_at=utc_now(),
                  code_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  mode="apply" if apply else "dry_run_rollback", rebuild_elo=bool(rebuild), elo=ELO_NOTE,
                  restore=RESTORE)
    _write(receipt, record)
    conn = connect(db)
    phase = "work"
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        if apply:
            fp0 = fingerprint(conn)
            record["backup"] = make_backup(conn, backup)
            _write(receipt, record)
        conn.execute("BEGIN IMMEDIATE")
        if apply and fingerprint(conn) != fp0:
            raise DatabaseChanged("備份後資料庫有變")
        had_rows = rated_players(conn) if rebuild else None
        out = repair(conn, Payloads(conn))
        players = out.pop("players")
        record.update(out)
        if out["problems"]:
            raise InvariantError(out["problems"])
        if not apply:
            conn.execute("ROLLBACK")
            record["status"] = "dry_run"
        elif not out["changed"] and not rebuild:
            conn.execute("ROLLBACK")
            record["status"] = "no_changes"
        else:
            if rebuild:
                record["elo_rebuilt"] = rebuild_elo(conn, players, had_rows)
            else:
                record["elo_todo"] = ELO_TODO
            record["after_counts"] = counts(conn)
            phase = "commit"
            _commit(conn)
            phase = "committed"
            record.update(status="committed", committed_at=utc_now())
    except BaseException as exc:
        error = f"{type(exc).__name__}: {exc}"
        if phase == "commit" and not conn.in_transaction:
            # COMMIT 期間中斷而交易已唔喺度：可能已提交，亦可能 SQLite 自動回滾，判斷唔到。
            record.update(status="commit_unknown", error=error)
            try:
                _write(receipt, record)
            except Exception:
                pass
            raise CommitUnknown(f"COMMIT 期間中斷，唔知有冇提交：{error}") from exc
        if phase == "committed":
            raise
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        record.update(status="rolled_back" if apply else "dry_run_failed", error=error,
                      invariant_problems=getattr(exc, "problems", None))
        try:
            _write(receipt, record)
        except Exception:
            pass
        raise
    finally:
        conn.close()
    try:
        _write(receipt, record)
    except BaseException as exc:
        if phase == "committed":
            raise ReceiptError(f"已 COMMIT，但收據寫唔到：{type(exc).__name__}: {exc}") from exc
        raise
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True,
                      help="預設：同一交易做晒再 ROLLBACK（要寫鎖，只喺副本跑）")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--backup", type=Path, help="--apply 必填；唔可以已存在；攞鎖前用 sqlite backup API 複製")
    parser.add_argument("--rebuild-elo", action="store_true", help="同一交易入面用 rebuild_all_ratings 重建評分")
    args = parser.parse_args(argv)
    if args.apply and (args.receipt is None or args.backup is None):
        parser.error("--apply 要 --receipt 同 --backup")
    if args.rebuild_elo and not args.apply:
        parser.error("--rebuild-elo 要配 --apply")
    dump = lambda d: print(json.dumps(d, ensure_ascii=False, indent=1, default=str))
    try:
        out = run(args.db, apply=args.apply, receipt=args.receipt, backup=args.backup, rebuild=args.rebuild_elo)
    except ReceiptError as exc:
        dump(dict(status="committed_receipt_failed", error=str(exc)))
        return 3
    except CommitUnknown as exc:
        dump(dict(status="commit_unknown", error=str(exc)))
        return 4
    except InvariantError as exc:
        dump(dict(status="rolled_back" if args.apply else "dry_run_failed", problems=exc.problems))
        return 2
    except Exception as exc:
        dump(dict(status="not_committed", error=f"{type(exc).__name__}: {exc}"))
        return 1
    dump(dict(status=out["status"], **out["summary"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
