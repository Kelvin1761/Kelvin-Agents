"""Synthetic official-page / archive matching tests. No files or network."""
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET
import sys
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import rq_identity as q

NOW = datetime(2026,12,19,17,0,tzinfo=timezone.utc)


def page(previous=False):
    day = "2026-11-22" if previous else q.TODAY
    start = f"{q.TRACK} | Cairns Jockey Club | 2.00pm"
    text = [q.TRACK+" "+q.date_label(day), "SHARE", "2", start, "Country Handicap 1400m BM55",
            q.HISTORY if previous else q.FORM, "1", "Silver Cup", "T:", "J:", "IN",
            "\t5\t56.0kg\t-\t1-21.54"]
    if not previous:
        text += ["2", "Scratched", "", "3E", "Reserve", "T:", "\t1\t53.0kg\t-\t-"]
    names = ["Silver Cup"] if previous else ["Silver Cup","Scratched","Reserve"]
    out = {"url":f"{q.MEETINGS}crns/{day.replace('-','')}/race/2",
           "observed_at": "2026-12-19T15:20:00+00:00",
           "visible":"\n".join(text), "links":[
               {"text":name,"href":q.PROFILES+"simulated-"+str(i+1)} for i,name in enumerate(names)]}
    out["sha256"] = q.digest(out)
    return out


def parse(p, old=False):
    return q.read_card(p, day="2026-11-22" if old else q.TODAY, race=2, previous=old, now=NOW)


def source():
    event = {"key": ("ladbrokescannonpark","2026-11-22",2,1400),
             "rows":[{"horse_code":"8733", "horse":"silvercup","time":81.54}]}
    xml = ET.fromstring('<Race><Horses><HorseSummary Name="Silver Cup" HorseCode="8733" '
                        'FinalRank="1" DrawNumber="8" IsFinishTimeOfficial="true"/></Horses></Race>')
    return event, xml


def test_current_separates_reserves_and_incomplete_rows_without_turning_finish_into_saddle():
    f, h = parse(page()), parse(page(True),True)
    assert f["total"] == 3 and len(f["entries"]) == f["reserves"] == 1
    history = list(q.align_old(h,*source()))
    assert len(history)==1 and history[0]["code"]=="8733"
    result = q.link([f],history,now=NOW)
    assert result["candidate"] == 1 and result["incomplete"] == 1
    assert "valid_splits" not in result
    with pytest.raises(ValueError):
        q.link([f],history,now=f['start'])


@pytest.mark.parametrize("changed", ["page", "url", "link", "venue", "date", "number", "modified", "clock", "equality"])
def test_page_requires_bound_url_header_and_early_time(changed):
    p = page()
    if changed == "page": p["visible"]=p["visible"].replace(q.FORM,q.HISTORY)
    if changed == "url": p["url"]=p["url"]+"0"
    if changed == "link": p["links"][1]["href"]=p["links"][0]["href"]
    if changed == "venue":p["visible"]=p["visible"].replace(q.TRACK,"Unrelated")
    if changed == "date":p["visible"]=p["visible"].replace("20 Dec","01 Dec")
    if changed == "number":p["visible"]=p["visible"].replace("SHARE\n2","SHARE\n3")
    if changed == "clock":p["observed_at"]="2026-12-20T01:00:00"
    if changed == "equality":p["observed_at"]="2026-12-20T04:00:00Z"
    p.pop("sha256")
    p["sha256"]=q.digest(p)
    if changed=="modified":p["visible"]+=" "
    with pytest.raises(ValueError):
        parse(p)


@pytest.mark.parametrize("changed", ["rank","time","code","official","name","duplicate"])
def test_profile_identity_is_not_a_name_match(changed):
    h = parse(page(True),True)
    event, xml = source()
    node = xml.find("./Horses/HorseSummary")
    if changed=="rank":node.set("FinalRank","9")
    if changed=="time":event["rows"][0]["time"]+=.01
    if changed=="code":node.set("HorseCode","1")
    if changed=="official":node.set("IsFinishTimeOfficial","false")
    if changed=="name":node.set("Name","Other")
    if changed=="duplicate":xml.find("Horses").append(node)
    assert not list(q.align_old(h,event,xml))


def test_one_to_many_disables_both_directions():
    f, h = parse(page()),parse(page(True),True)
    row, = q.align_old(h,*source())
    for change in ({"profile":"88"},{"code":"700"},{"name":"another"},{"observed":f["start"]}):
        assert q.link([f],[row,{**row,**change}],now=NOW)["conflicting_identity_or_clock"] == 1
    assert q.link([f,{**f,"race":3}],[row],now=NOW)["ambiguous_current"] == 2
