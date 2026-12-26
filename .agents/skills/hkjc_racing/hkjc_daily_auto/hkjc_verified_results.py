"""香港賽果唯一入口：覆盤、入庫、機率校準、Benter、排程全部只可以經 `load_verified_results()` 攞賽果。

以前六輪都係逐個讀者自己揀檔、自己驗，口徑唔同就出事（錯日期入庫、部分賽果當全日、
校準讀到未來賽果）。而家所有檢查集中喺呢度：

- 逐場：檔案自己寫嘅日期／場地／場號、provisional、平頭馬次序、頭三名齊、
  全場馬號馬名同排位表一致（退出馬除外）。
- 全日：場數以排位表為準（有 Extraction_Readiness.json 就要對得上），每場都要過。
- 多份檔（原件、補抓版本、資料庫；本機冇原件先加賽日資料夾內 full_day_results.json）：已過驗證嘅同一場，名次一定要一樣；
  幾份都完整就用最新本地補抓版，本地冇完整版先用資料庫。

資料夾名只用嚟「搵檔」，唔當賽果身份；身份只認檔案自己寫嘅。

三態：
- COMPLETE   完整，可以用。
- INCOMPLETE 未齊，可以重試；原件保留，補抓另存 `…全日賽果.補抓N.json`。
- CONFLICT   衝突（錯日期、錯場地、名次唔同、馬名對唔上排位表），停手等人核實。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date as _date
from pathlib import Path

from hkjc_result_position import (is_confirmed_race, normalize_horse_name,
                                  reserve_substitution_field, result_position, runner_status)

COMPLETE, INCOMPLETE, CONFLICT = "complete", "incomplete", "conflict"
NO_RESULTS = "未有賽果"
ABANDONED_AFTER_DAYS = 3   # 其他場次齊、某場過咗咁耐仍然完全冇紀錄 = 當取消（2026-11-14 沙田 R6）
RESULTS_GLOB = "*全日賽果.json"
VERSION_GLOB = "*全日賽果.補抓*.json"
DB_NAME = "full_day_results.json"
_VENUES = {"shatin": "ShaTin", "st": "ShaTin", "沙田": "ShaTin",
           "happyvalley": "HappyValley", "hv": "HappyValley", "跑馬地": "HappyValley"}
_CARD = re.compile(r"Race ([1-9][0-9]?) 排位表\.md$")
_HORSE = re.compile(r"^馬號:\s*(\d+)\s*$\n^馬名:\s*(.+?)\s*$", re.M)
_SEASON = re.compile(r"^hkjc results \d{4} \d{2}$")


@dataclass(frozen=True)
class VerifiedResults:
    status: str
    date: str
    venue: str
    path: Path | None = None
    races: dict = field(default_factory=dict)
    raw: bytes = b""
    missing: tuple = ()
    reason: str = ""

    @property
    def complete(self) -> bool:
        return self.status == COMPLETE


def _hk_today():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Asia/Hong_Kong")).date()


def canonical_venue(value):
    return _VENUES.get(str(value or "").casefold().replace(" ", "").replace("_", ""))


def canonical_date(value):
    try:
        return _date.fromisoformat(str(value).strip().replace("/", "-")).isoformat()
    except ValueError:
        return None


def folder_request(meeting_dir):
    """由資料夾名得出「要搵邊日邊場」；只係搵檔用，唔係賽果身份。"""
    name = Path(meeting_dir).name
    flat = name.casefold().replace("_", "")
    venue = next((v for k, v in _VENUES.items() if len(k) > 2 and k in flat), None)
    venue = venue or ("ShaTin" if "沙田" in name else "HappyValley" if "跑馬地" in name else None)
    return canonical_date(name[:10]), venue


def racecard_fields(meeting_dir):
    """{場號: {馬號: 馬名}}；同一場有兩份排位表就當損壞。"""
    cards = {}
    for path in Path(meeting_dir).glob("* Race * 排位表.md"):
        match = _CARD.search(path.name)
        if not match:
            continue
        number = int(match[1])
        if number in cards:
            raise ValueError(f"R{number} 有多份排位表")
        horses = {}
        for no, name in _HORSE.findall(path.read_text(encoding="utf-8")):
            if str(int(no)) in horses:
                raise ValueError(f"R{number} 排位表馬號 {no} 重複")
            horses[str(int(no))] = name
        cards[number] = horses
    return cards


def expected_races(meeting_dir, day, cards=None):
    """官方全日場次：以排位表為準；Logic 同 Readiness 都唔可以多過或者少過佢。"""
    meeting_dir = Path(meeting_dir)
    cards = racecard_fields(meeting_dir) if cards is None else cards
    numbers = sorted(cards)
    if not numbers or numbers != list(range(1, len(numbers) + 1)) or len(numbers) > 14:
        raise ValueError(f"排位表場次唔齊：{numbers}")
    logic = {int(m[1]) for p in meeting_dir.glob("Race_*_Logic.json")
             if (m := re.fullmatch(r"Race_(\d+)_Logic\.json", p.name))}
    if logic - set(numbers):
        raise ValueError(f"排位表缺少 Logic 場次：{sorted(logic - set(numbers))}")
    readiness = meeting_dir / "Extraction_Readiness.json"
    if readiness.exists():
        listed = json.loads(readiness.read_text(encoding="utf-8"))
        races = sorted(int(row["race"]) for row in listed["races"])
        if (canonical_date(listed.get("meeting_date")) != day or races != numbers
                or listed.get("expected_races") != len(numbers)):
            raise ValueError("Extraction_Readiness 同排位表場次唔一致")
    return numbers


def identity_clash(race, day, venue, number):
    """檔案自己寫咗另一個身份就係衝突；冇寫就留俾逐場檢查當未齊。"""
    if not isinstance(race, dict):
        return None
    if race.get("racedate") not in (None, "") and canonical_date(race["racedate"]) != day:
        return f"日期寫 {race['racedate']}"
    if race.get("venue") not in (None, "") and canonical_venue(race["venue"]) != venue:
        return f"場地寫 {race['venue']}"
    if race.get("race_no") not in (None, "") and str(race["race_no"]) != str(number):
        return f"場號寫 {race['race_no']}"
    return None


def check_race(race, day, venue, number, card):
    """一場賽果：回 (狀態, 原因)。狀態係 COMPLETE／INCOMPLETE／CONFLICT。"""
    clash = identity_clash(race, day, venue, number)
    if clash:
        return CONFLICT, clash
    if not isinstance(race, dict) or not isinstance(race.get("results"), list):
        return INCOMPLETE, "冇賽果表"
    named = {**race, "racedate": canonical_date(race.get("racedate")),
             "venue": canonical_venue(race.get("venue"))}
    if not is_confirmed_race(named, day, venue, number):
        return INCOMPLETE, "身份未寫齊、provisional 或者名次次序唔妥"
    if not card:
        return INCOMPLETE, "缺排位表"
    rows = race["results"]
    try:
        field_names = {n: normalize_horse_name(re.sub(r"\s*\(退出\)\s*$", "", v)) for n, v in card.items()}
        runners, withdrawn, wrong = {}, set(), []
        for row in rows:
            name = normalize_horse_name(row.get("horse_name") or "")
            number_text = str(row.get("horse_no") or "").strip()
            # 狀態分類同 Benter 共用 runner_status()，唔再喺度另立碼表
            status = runner_status(row)
            if status is None:
                return INCOMPLETE, "名次狀態無效"
            if status == "scratched":
                # 退出列有馬號就一定要對到排位表同一匹（包括排位表冇嘅馬號）
                if number_text and field_names.get(number_text) != name:
                    return CONFLICT, f"馬號 {number_text} 同排位表馬名對唔上"
                withdrawn.add(name)
                continue
            if not re.fullmatch(r"[1-9]\d*", number_text) or number_text in runners:
                return INCOMPLETE, "馬號無效或者重複"
            if field_names.get(number_text) != name:
                wrong.append(number_text)
            runners[number_text] = name
    except (AttributeError, TypeError, ValueError):
        return INCOMPLETE, "馬名損壞"
    placed = sum(result_position(row.get("pos")) is not None for row in rows)
    if not runners or placed < min(3, len(runners)):
        return INCOMPLETE, "頭三名未齊"
    active = {n: v for n, v in card.items() if "退出" not in v}
    if wrong and reserve_substitution_field(rows, active) is None:
        return CONFLICT, f"馬號 {sorted(set(wrong))} 同排位表馬名對唔上"
    absent = [n for n in active if n not in runners and field_names[n] not in withdrawn]
    if absent and reserve_substitution_field(rows, active) is None:
        return INCOMPLETE, f"排位表有、賽果冇：{absent}"
    return COMPLETE, ""


def _rows_key(race):
    return [(str(r.get("pos") or "").strip(), str(r.get("horse_no") or "").strip(),
             normalize_horse_name(r.get("horse_name") or "")) for r in race["results"]]


def _versions(paths):
    number = lambda p: int(m[1]) if (m := re.search(r"補抓(\d+)\.json$", p.name)) else 0
    return sorted((p for p in paths if number(p)), key=number)


def _db_files(meeting_dir, day, db_roots):
    if db_roots is None:
        base = Path(meeting_dir).parent / "HKJC_Race_Results_Database"
        db_roots = sorted(p for p in base.iterdir() if p.is_dir() and _SEASON.match(p.name)) if base.is_dir() else []
    found = []
    for season in db_roots:
        folder = Path(season) / day
        found += [folder / DB_NAME] if (folder / DB_NAME).is_file() else []
        found += _versions(folder.glob("full_day_results.補抓*.json"))
    return found


def default_root():
    import sys
    root = Path(__file__).resolve().parents[4]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from wongchoi_paths import HK_RACING
    return Path(HK_RACING)


def load_verified_results(day, venue, *, root=None, meeting_dir=None, db_roots=None, files=None):
    """唯一入口。`meeting_dir`／`root` 只係搵檔位置；`files` 指定只驗某幾份檔。"""
    day, venue = canonical_date(day), canonical_venue(venue)
    if not day or not venue:
        return VerifiedResults(CONFLICT, str(day), str(venue), reason="要求嘅日期或者場地無效")
    meeting_dir = Path(meeting_dir) if meeting_dir else Path(root or default_root()) / f"{day}_{venue}"
    result = lambda status, reason, **kw: VerifiedResults(status, day, venue, reason=reason, **kw)
    if files is None:
        originals = sorted(meeting_dir.glob(RESULTS_GLOB))
        if len(originals) > 1:
            return result(CONFLICT, f"資料夾有多份原件：{[p.name for p in originals]}")
        # 本機冇原件、只得 full_day_results.json（舊流程直接寫喺賽日資料夾）：當資料庫檔一樣核對；
        # 有原件就唔理佢（原件先係正式來源）
        local_db = [meeting_dir / DB_NAME] if not originals and (meeting_dir / DB_NAME).is_file() else []
        files = [*originals, *_versions(meeting_dir.glob(VERSION_GLOB)), *local_db,
                 *_db_files(meeting_dir, day, db_roots)]
    if not files:
        return result(INCOMPLETE, NO_RESULTS)
    try:
        cards = racecard_fields(meeting_dir)
        wanted, card_problem = {str(n) for n in expected_races(meeting_dir, day, cards)}, None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # 場次未能確認都照睇身份：錯日期／錯場地一樣要報衝突
        cards, wanted, card_problem = {}, None, f"無法確認全日場次：{exc}"
    seen, verified, best, notes = {}, set(), None, []
    for path in map(Path, files):
        try:
            raw = path.read_bytes()
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError("唔係 JSON object")
        except OSError as exc:
            return result(INCOMPLETE, f"{path.name} 暫時讀唔到：{exc}")
        except ValueError as exc:
            return result(CONFLICT, f"{path.name} 讀唔到：{exc}")
        stamp = re.match(r"\d{4}-\d{2}-\d{2}", path.name)
        if stamp and stamp.group() != day:
            return result(CONFLICT, f"{path.name} 檔名日期唔係 {day}")
        good = set()
        for key, race in payload.items():
            if wanted is None:
                clash = identity_clash(race, day, venue, key)
                if clash:
                    return result(CONFLICT, f"{path.name} R{key}：{clash}")
                continue
            if str(key) not in wanted:
                return result(CONFLICT, f"{path.name} 有排位表冇嘅場次 {key}")
            status, why = check_race(race, day, venue, int(key), cards.get(int(key)))
            if status == CONFLICT:
                return result(CONFLICT, f"{path.name} R{key}：{why}")
            if status == INCOMPLETE:
                notes.append(f"{path.name} R{key}：{why}")
                continue
            rows = _rows_key(race)
            if seen.setdefault(str(key), rows) != rows:
                return result(CONFLICT, f"R{key} 兩份已驗證賽果名次唔同（{path.name}）")
            good.add(str(key))
        verified |= good
        # 選版：名次已確認全部一樣，揀最新嘅本地完整版（補抓 N 最大，派彩／事故報告等係新嘅）；
        # 本地冇完整版先用資料庫第一份。files 次序固定係 原件 → 補抓1..N → 資料庫。
        is_db = path.name.startswith("full_day_results")
        if wanted is not None and good == wanted and (best is None or not is_db):
            best = (path, raw, payload)
    if card_problem:
        return result(INCOMPLETE, card_problem)
    if best:
        return result(COMPLETE, "", path=best[0], raw=best[1], races=best[2])
    missing = tuple(sorted(int(n) for n in wanted - verified))
    # 某場喺每份檔都完全冇出現（唔係寫咗一半），其餘多數場次又全部驗證到，過咗幾日就當取消：
    # 回 COMPLETE 但 `missing` 照列，讀者見得到邊場冇賽果。
    if (missing and not notes and len(verified) > len(missing)
            and (_hk_today() - _date.fromisoformat(day)).days >= ABANDONED_AFTER_DAYS):
        for path in reversed([*map(Path, files)]):
            raw = path.read_bytes()
            payload = json.loads(raw)
            if set(payload) == verified:
                return result(COMPLETE, f"R{list(missing)} 冇賽果，當取消", path=path, raw=raw, races=payload, missing=missing)
    notes += [f"R{n} 未有賽果" for n in missing if not any(f" R{n}：" in x for x in notes)]
    return result(INCOMPLETE, "；".join(notes) or "冇一份檔全日齊", missing=missing)


def keep_local_copy(verified, meeting_dir):
    """揀中資料庫檔（本地冇完整版）：將已驗證原文另存做本地新版本（原件冇就用原件名），
    之後封存、入庫、覆盤都用本地檔，唔會因資料庫父目錄名唔係賽日而永遠封存唔到。本地檔一律唔覆寫。"""
    meeting_dir = Path(meeting_dir)
    if not verified.complete or verified.path.resolve().parent == meeting_dir.resolve():
        return verified
    import os
    import tempfile
    target = next_results_path(meeting_dir, verified.date, verified.venue)
    with tempfile.NamedTemporaryFile(dir=meeting_dir, delete=False) as out:
        temp = Path(out.name)
        out.write(verified.raw)
    try:
        os.link(temp, target)
    except FileExistsError:
        pass  # 另一程序同時寫咗；下面重新驗證會一齊核對
    finally:
        temp.unlink(missing_ok=True)
    return load_verified_results(verified.date, verified.venue, meeting_dir=meeting_dir)


def next_results_path(meeting_dir, day, venue):
    """補抓輸出位：原件未有就用原件名；有就另存下一個補抓版本，永不覆寫。"""
    original = Path(meeting_dir) / f"{day}_{venue}_全日賽果.json"
    if not any(Path(meeting_dir).glob(RESULTS_GLOB)):
        return original
    n = 1
    while (path := original.with_name(f"{day}_{venue}_全日賽果.補抓{n}.json")).exists():
        n += 1
    return path


if __name__ == "__main__":
    # 只讀：列出歷史賽日喺新驗證下唔完整／衝突嘅清單，唔改任何檔
    import sys
    base = Path(sys.argv[1]) if len(sys.argv) > 1 else default_root()
    for folder in sorted(p for p in base.glob("????-??-??_*") if p.is_dir()):
        day, venue = folder_request(folder)
        if day and venue and any(folder.glob("Race_*_Logic.json")):
            got = load_verified_results(day, venue, meeting_dir=folder)
            if not got.complete:
                print(f"{folder.name}\t{got.status}\t{got.reason}")
