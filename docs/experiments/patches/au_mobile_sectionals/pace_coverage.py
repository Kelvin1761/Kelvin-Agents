"""EXP-20261220-118. Audit what is known at the time of a card. No outcome inputs."""
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
import re

import ft_rerun_b2 as ft
from rq_card_preview import TODAY, MEETING, _public_field
from rq_identity import norm
from split_quality import examine
from wongchoi_paths import prediction_snapshot_dir


def inventory(root, dev):
    """Clock prerequisites only. Do not read historical results or reconstruct timestamps."""
    roster = ft.dev_roster(Path(dev))
    wanted = Counter((day, venue) for day, venue, _ in roster)
    folders = defaultdict(list)
    for parent in (Path(root), Path(root) / 'Archive'):
        for folder in parent.iterdir():
            m = ft.audit._MEETING.fullmatch(folder.name)
            if m and (m[1], ft.venue_key(m[2])) in wanted:
                folders[m[1], ft.venue_key(m[2])].append(folder)
    counts = Counter(meetings=len(wanted), fields=len(roster), runners=sum(map(len, roster.values())))
    for pair, size in sorted(wanted.items()):
        matches = folders[pair]
        if (len(matches) != 1 or matches[0].is_symlink() or not matches[0].is_dir()
                or ft.audit.is_excluded('au', matches[0].name)):
            counts['unavailable_fields'] += size
            continue
        folder = matches[0]
        base = prediction_snapshot_dir(folder)
        if base.is_symlink():
            raise ValueError("snapshot link")
        flags = set()
        for path in sorted(base.glob("*/manifest.json")):
            if path.parent.name.startswith('.'):
                continue
            sealed = ft.audit._seal(folder, path)
            counts['registered'] += 1
            flags.add('registered')
            if any(f.endswith(" Formguide.md") for f in sealed.files):
                flags.add("guide")
            if any(f.endswith(" Racecard.md") for f in sealed.files):
                flags.add("card")
            if sealed.completed is not None:
                flags.add("completion")
            if "Race_Start_Times.sealed.json" in sealed.files:
                flags.add("timetable")
                if sealed.completed is not None:
                    flags.add("both")
        for flag in flags:
            counts['any_' + flag] += 1
        if not flags:
            counts['missing_meetings'] += 1
            counts['missing_fields'] += size
        elif 'both' not in flags:
            counts['without_both_fields'] += size
    return dict(sorted(counts.items()))


def _guide(text, number, distance):
    header = re.match(r"RACE\s+(\d+)\s+—\s+(\d+)m\b", text)
    if not header or int(header[1]) != number or header[2]+'m' != distance:
        raise ValueError("guide identity")
    return ft.form_records(text), ft.formguide_runs(text)


def _prior(day, mobile, history, positions):
    """Use the latest previous start in both sources. Never fall back to an older clean run."""
    if not mobile or not history or not positions:
        return 'no_prior', None
    by_day = defaultdict(list)
    for row in mobile:
        by_day[row["date"]].append(row)
    dates = set(by_day) | set(history) | set(positions)
    if any(date.fromisoformat(d).isoformat() != d or d >= day for d in dates):
        return 'invalid_prior', None
    when = max(dates)
    if len(by_day[when]) != 1 or len(history.get(when, ())) != 1 or when not in positions:
        return 'unknown_latest', None
    track, race, dist, rank, size, going, _, _ = history[when][0]
    run = by_day[when][0]
    pos = positions[when].get('pos800')
    if (not track or track != ft.venue_key(run['track']) or dist != run['distance']
            or str(run['pos']) != str(rank) or run['starters'] != size or size < 2 or race < 1
            or positions[when]['starters'] != size):
        return 'prior_mismatch', None
    conditions = {'Soft', 'Heavy', 'Good/Firm', 'Synthetic'}
    condition = ft.going(run.get("condition"))
    if going in conditions and condition in conditions and going != condition:
        return 'surface_mismatch', None
    checked = examine(run)
    if checked['invalid_distance']:
        return 'invalid_prior', None
    fields = {s for s in ('exact_first_200', 'exact_middle_200', 'exact_last_200') if checked[s]}
    if type(pos) is int and 1 <= pos <= size and dist > 800:
        fields.add('position_at_800')
        if 100 <= dist-800 <= 400:
            fields.add('position_first_100_to_400')
    if checked['complete_sum_compared'] and checked['complete_sum_within_0_5s']:
        fields.add('total_checked')
    return 'matched', (when, track, race, dist, fields)


def _known(runners, forms, positions, signals):
    reasons = Counter()
    field = Counter()
    for number, horse in runners.items():
        name = ft._norm(horse["name"])
        try:
            reason, prior = _prior(TODAY, horse['runs'], forms.get((name, number)), positions.get(name))
        except (TypeError, KeyError, ValueError, AttributeError, OverflowError):
            reason, prior = 'invalid_prior', None
        reasons[reason] += 1
        if prior is None:
            continue
        when, track, race, dist, markers = prior
        field.update(markers)
        row = signals.get(number)
        if (row and track == ft.venue_key("Cairns") and row['event'] == (when, race)
                and row['distance'] == dist):
            field['same_latest_rq_event'] += 1
    return field, reasons


def preview(cards, traces, races, pages, public, slots, observed):
    """Field coverage as seen now, plus seal eligibility. Never decide a bet or infer a missing pace."""
    from rq_card_preview import compare
    if observed.utcoffset() is None or observed > datetime.now(timezone.utc):
        raise ValueError("invalid observation")
    compare(cards, traces, public, observed)
    live = {r['race_number']: r for r in public['races'][MEETING]['races_by_analyst']['Kelvin']}
    out = Counter()
    field_sizes = Counter()
    for card in cards:
        n = card["race"]
        public_names = _public_field(live[n])
        out["all"] += 1
        out["public_runners"] += len(public_names)
        if (public_names != {i: h["name"] for i, h in card["entries"].items()}
                or live[n]["start_time"] != card["start"].timestamp()
                or live[n]["distance"] != f"{card['distance']}m"):
            out["public_mismatch"] += 1
            continue
        matching = [x for x in races if x['date'] == TODAY and x['venue'] == 'Cairns' and x['race'] == n]
        event = slots['events'][str(n)]['id']
        records = [p for p in pages if p.get('event_id') == event]
        if len(matching) != 1 or len(records) != 1 or type(event) is not int or event < 1:
            out["missing_or_ambiguous"] += 1
            continue
        race, page = matching[0], records[0]
        seal = race["seal"]
        if (seal.completed is None or not seal.created <= seal.completed <= observed < race['jump']
                or race['jump'] != card['start'] or race['distance'] != live[n]['distance']
                or slots['races'][str(n)] != live[n]['start_time']
                or page["venue"] != 'Cairns' or page["race"] != n
                or not ft.valid_prerace_snapshot(page, event_id=event, race_day=TODAY,
                                                 scored_at=observed, jump_at=race['jump'])):
            out["scope_or_clock"] += 1
            continue
        by_no = {r['number']: r for r in page['runners']}
        if (len(by_no) != len(page['runners']) or any(type(k) is not int for k in by_no)
                or {k: norm(h["name"]) for k, h in by_no.items()} != public_names
                or len(race['rows']) != len(public_names)
                or {r['n']: norm(r['name']) for r in race['rows']} != public_names):
            out["field_mismatch"] += 1
            continue
        guides = [s for s in seal.files if s.endswith(f" Race {n} Formguide.md")]
        if len(guides) != 1:
            out['missing_guide'] += 1
            continue
        text = seal.verified(guides[0]).decode("utf-8-sig")
        forms, positions = _guide(text, n, race["distance"])
        roster = {(ft._norm(r['name']), r['n']) for r in race['rows']}
        if set(forms) != roster or len(positions) != len(roster):
            out['guide_mismatch'] += 1
            continue
        signals = {i: traces[n,i][0] for i in public_names if (n,i) in traces}
        out["any_rq_prior"] += len(signals)
        field, reasons = _known(by_no, forms, positions, signals)
        out.update(reasons)
        out.update(field)
        out['verified_fields'] += 1
        out['verified_runners'] += len(public_names)
        if ft.valid_prerace_snapshot(page, event_id=event, race_day=TODAY,
                                     scored_at=seal.created, jump_at=race["jump"]):
            out['timely_at_score_fields'] += 1
        for group, count in field.items():
            if count == len(public_names):
                field_sizes['complete_'+group] += 1
            if count >= 2:
                field_sizes['two_or_more_'+group] += 1
    if datetime.now(timezone.utc) >= min(c["start"] for c in cards):
        raise ValueError("pre-race window closed")
    return dict(sorted(out.items())), dict(sorted(field_sizes.items()))
