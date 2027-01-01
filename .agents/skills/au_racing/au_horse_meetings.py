"""Shared selection of Australian thoroughbred meetings from AllRacing."""


import re
from contextlib import contextmanager
from contextvars import ContextVar


def _au_horse_meetings(payload):
    for day in (payload or {}).get('dates') or []:
        for section in day.get('sections') or []:
            if str(section.get('raceType') or '').lower() != 'horse':
                continue
            for meeting in section.get('meetings') or []:
                if (meeting.get('regionName') == 'Australia'
                        and not meeting.get('isInternational')
                        and str(meeting.get('name') or '').strip()):
                    yield meeting


# The durable mapping is committed only after the very first page fetch.
# Bind its in-flight discovery record to just this synchronous page batch.

active_race_plan = ContextVar("active_race_plan", default=None)


@contextmanager
def race_page_plan(day, plan):
    token = active_race_plan.set({**plan, "date": day})
    try:
        yield
    finally:
        active_race_plan.reset(token)


# Scheduler-owned folders keep this marker when moved into Archive. Only live
# markers delay new corpus rows. Historical imports carry no such marker.
AWAITING_ARCHIVE = ".awaiting-results-archive"


def normalise(value: object) -> str:
    return "".join(ch for ch in str(value).lower() if ch.isalnum())


#: 兩邊會用唔同寫法嘅字。⚠️ 2026-08-06 實測：索引頁出 `mount_isa`、API 出
#: `Mt Isa` —— 兩邊正規化之後係 `mountisa` vs `mtisa`，相等、前綴、第一個 token
#: 三步全部配唔到，於是 Mt Isa 被當**海外場次剔走**，一個真澳洲場次靜靜咁冇分析。
#: 展開成同一個寫法先比。
_VENUE_ALIASES = (("mount", "mt"), ("saint", "st"), ("port", "pt"))


def _venue_key(name: str) -> str:
    """正規化 + 展開常見縮寫，令 `mount_isa` 同 `Mt Isa` 對得上。"""
    key = normalise(name)
    # Sportsbetform includes the sponsor; the API names the same Poly track
    # without it. Keep the surface suffix: Gold Coast turf is a different card.
    if key == "sunshinecoastpolytrack":
        key = "sunshinecoastpoly"
    if key.startswith("aquispark"):
        key = key[len("aquispark"):]
    # 2026-10-26 同 2026-12-08：sportsbetform 用 Newcastle 內圈跑道名 `beaumont`，
    # API 叫 `Newcastle` —— 兩次都令 Newcastle 成日冇分析。同日兩個 slug 都出就交
    # drop_venue_collisions 按名同場數揀。
    if key == "beaumont":
        key = "newcastle"
    for long, short in _VENUE_ALIASES:
        if key.startswith(long):
            key = short + key[len(long):]
    return key


def venue_from_folder(folder_name: str) -> str:
    return re.sub(r"\s+Race\s+[\d\-]+$", "", folder_name[11:]).strip()


def corpus_meeting_key(row):
    track = _venue_key(row.get("Track") or "")
    if track in {"unknown", "na", "nan", "none"}:
        track = ""
    return str(row.get("Date") or "")[:10], track


def corpus_contains_meeting(keys: set[tuple[str, str]], day: str, venue: str) -> bool:
    """Keep aliases/sponsor prefixes protected without blocking unrelated venues."""
    wanted = _venue_key(venue)
    return any(
        saved_day == day and (
            not saved_venue or not wanted
            or saved_venue in wanted or wanted in saved_venue
        )
        for saved_day, saved_venue in keys
    )
