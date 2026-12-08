"""Shared AU venue-to-state lookup."""

# 窗口內出現嘅場地 → 州。engine_core.VENUE_STATE_MAP 只有 18 個大場，唔夠用。
STATE = {
    "NSW": "randwick rosehill warwick farm hawkesbury gosford canterbury wyong newcastle kembla "
           "grange illawarra kensington bathurst coffs harbour dubbo goulburn grafton gundagai "
           "kempsey lismore moree moruya muswellbrook queanbeyan scone tamworth tuncurry wagga "
           "wellington corowa port macquarie orange ballina cootamundra gunnedah narromine taree "
           "nowra armidale canberra mudgee walcha bowraville quirindi coonamble young cessnock "
           "inverell gilgandra parkes forbes",
    "VIC": "flemington caulfield cranbourne pakenham sale sandown moonee valley bendigo ballarat "
           "geelong kilmore mornington moe seymour tatura warrnambool wodonga hamilton kyneton "
           "donald mildura swan hill echuca bairnsdale coleraine stawell wangaratta yarra glen "
           "ararat benalla traralgon gunbower murtoa horsham colac terang st arnaud avoca",
    "QLD": "eagle farm doomben gold coast sunshine coast ipswich toowoomba mackay townsville "
           "rockhampton warwick dalby beaudesert gatton kilcoy bowen thangool longreach "
           "birdsville cloncurry cairns roma emerald",
    "SA": "morphettville murray bridge gawler balaklava bordertown port lincoln strathalbyn "
          "mount gambier naracoorte port augusta oakbank",
    "WA": "belmont ascot bunbury northam kalgoorlie york toodyay pinjarra geraldton esperance",
    "TAS": "launceston devonport hobart",
    "NT": "darwin alice springs",
}
STATE_ORDER = ["NSW", "VIC", "QLD", "SA", "WA", "TAS", "NT"]


def venue_state(venue: str) -> str:
    v = venue.lower()
    best = ("?", 0)
    for state, names in STATE.items():
        for token in _phrases(names):
            if token in v and len(token) > best[1]:
                best = (state, len(token))
    return best[0]


def _phrases(blob: str) -> list[str]:
    # 多字場名（"eagle farm"）要當一個 token；用已知雙字名拼返。
    words = blob.split()
    doubles = {"warwick farm", "coffs harbour", "port macquarie", "moonee valley", "swan hill",
               "eagle farm", "gold coast", "sunshine coast", "murray bridge", "port lincoln",
               "mount gambier", "alice springs", "yarra glen", "st arnaud", "port augusta",
               "kembla grange"}
    out, i = [], 0
    while i < len(words):
        pair = " ".join(words[i:i + 2])
        if pair in doubles:
            out.append(pair)
            i += 2
        else:
            out.append(words[i])
            i += 1
    return out


