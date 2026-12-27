import os
os.environ.setdefault('PYTHONUTF8', '1')
import urllib.request
from urllib.parse import parse_qs, urljoin, urlparse
import ssl
from bs4 import BeautifulSoup
import sys
import re

# Force UTF-8 stdout regardless of OS locale (prevents garbled Chinese on Windows)
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

def parse_surface_track_distance(text):
    """Split the racecard's `草地, "C" 賽道, 2200米, 好地` segment.

    全天候跑道冇賽道欄（「全天候跑道, 1650米」），按位置讀會將路程寫入「賽道」、
    「路程」留空 —— build_hkjc_ranking_dataset 就讀唔到 AWT 路程（2026-10-28 全日 9 場）。
    """
    p2_parts = [p.strip() for p in str(text).split(',')]
    surface = p2_parts[0] if p2_parts else ""
    rest = [p.replace('"', '') for p in p2_parts[1:]]
    distance = next((p for p in rest if re.fullmatch(r"\d{3,4}\s*米", p)), "")
    track = next((p for p in rest if "賽道" in p), "")
    return surface, track, distance


def clean_text(s):
    return re.sub(r'\s+', ' ', s).strip()


def racecard_named_fields(table, row):
    """Read optional official fields by header, including hidden columns."""
    head = table.find('thead')
    header = head.find('tr') if head else None
    if not header:
        return {}
    names = [clean_text(cell.get_text(' ', strip=True)) for cell in header.find_all(['td', 'th'], recursive=False)]
    values = [clean_text(cell.get_text(' ', strip=True)) for cell in row.find_all('td', recursive=False)]
    columns = dict(zip(names, values))
    result = {}
    for output, aliases in {
        '國際評分': ('國際評分',),
        '評分（港分）': ('評分（港分）', '評分(港分)', '評分'),
        '訪港類別': ('訪港類別',),
        '進口類別': ('進口類別',),
    }.items():
        for name in aliases:
            if name in columns:
                result[output] = columns[name]
                break
    return result


def parse_english_name_map(html):
    """Return an official HKJC ``brand number -> English horse name`` map."""
    soup = BeautifulSoup(html, 'html.parser')
    table = soup.find('table', class_='draggable')
    names = {}
    if not table or not table.find('tbody'):
        return names
    for tr in table.find('tbody').find_all('tr'):
        tds = [clean_text(td.text) for td in tr.find_all('td')]
        if len(tds) < 5:
            continue
        brand = tds[4].upper()
        name = tds[3].strip()
        if re.fullmatch(r'[A-Z]\d{3}', brand) and name:
            names[brand] = name
    return names


HKJC_HORSE_ID_RE = re.compile(r"^HK_\d{4}_[A-HJ-Z]\d{3}$", re.IGNORECASE)
HKJC_HORSE_PROFILE_BASE = "https://racing.hkjc.com"


def parse_horse_profile_link(row):
    """Return the exact official horse id and canonical profile URL from a row."""
    for link in row.find_all("a", href=True):
        href = link.get("href", "").strip()
        full_url = urljoin(HKJC_HORSE_PROFILE_BASE, href)
        horse_id = ""
        for key, values in parse_qs(urlparse(full_url).query).items():
            if key.lower() == "horseid" and values:
                horse_id = values[0].strip().upper()
                break
        if not horse_id:
            match = re.search(r"HK_\d{4}_[A-HJ-Z]\d{3}", href, re.IGNORECASE)
            horse_id = match.group(0).upper() if match else ""
        if HKJC_HORSE_ID_RE.fullmatch(horse_id):
            return {
                "hkjc_horse_id": horse_id,
                "horse_profile_url": (
                    "https://racing.hkjc.com/zh-hk/local/information/horse"
                    f"?horseid={horse_id}"
                ),
            }
    return {}

def extract_racecard(url):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    try:
        english_names = {}
        english_url = re.sub(r'/zh-hk/', '/en-us/', url, flags=re.IGNORECASE)
        if english_url != url:
            try:
                english_req = urllib.request.Request(english_url, headers={'User-Agent': 'Mozilla/5.0'})
                with urllib.request.urlopen(english_req, context=ctx) as english_response:
                    english_html = english_response.read().decode('utf-8')
                english_names = parse_english_name_map(english_html)
            except Exception as english_error:
                print(f"Warning: English horse names unavailable: {english_error}", file=sys.stderr)

        with urllib.request.urlopen(req, context=ctx) as response:
            html = response.read().decode('utf-8')
            soup = BeautifulSoup(html, 'html.parser')

            # --- Header Extraction ---
            print("#### 第一部分：賽事資料 (Race Info)")
            header_div = None
            for div in soup.find_all('div', class_='f_fs13'):
                text = div.get_text(separator='|', strip=True)
                if '星期' in text and '場' in text and '獎金' in text:
                    header_div = div
                    break

            if header_div:
                parts = header_div.get_text(separator='|', strip=True).split('|')
                
                # Part 0: 第 3 場 - 環島中港通讓賽
                # Part 1: 2026年3月4日, 星期三, 跑馬地, 19:40
                # Part 2: 草地, "C" 賽道, 2200米, 好地至黏地
                # Part 3: 獎金: $1,170,000, 評分: 60-40, 第四班
                
                # Parse part 0
                race_no_match = re.search(r'第\s*(\d+)\s*場', parts[0])
                race_no = f"第{race_no_match.group(1)}場" if race_no_match else ""
                race_name = parts[0].split('-')[-1].strip() if '-' in parts[0] else parts[0]
                
                # Parse part 1
                p1_parts = [p.strip() for p in parts[1].split(',')]
                date_str = p1_parts[0] if len(p1_parts) > 0 else ""
                date_match = re.search(r'(\d+)年(\d+)月(\d+)日?', date_str)
                if date_match:
                    y, m, d = date_match.groups()
                    date_str = f"{y}-{int(m):02d}-{int(d):02d}"
                day_str = p1_parts[1] if len(p1_parts) > 1 else ""
                venue_str = p1_parts[2] if len(p1_parts) > 2 else ""
                time_str = p1_parts[3] if len(p1_parts) > 3 else ""

                # Parse part 2
                surface, track, distance = parse_surface_track_distance(parts[2])

                # Parse part 3 correctly avoiding splitting prize comma
                p3_str = parts[3]
                prize = ""
                prize_match = re.search(r'獎金:\s*(\$[\d,]+)', p3_str)
                if prize_match:
                    prize = prize_match.group(1)
                
                rating = ""
                rating_match = re.search(r'評分:\s*([\d\-a-zA-Z]+)', p3_str)
                if rating_match:
                    rating = rating_match.group(1)
                
                race_class = ""
                # Class usually at the end after last comma
                class_parts = [p.strip() for p in p3_str.split(',')]
                if class_parts:
                    race_class = class_parts[-1]
                    if '班' not in race_class and '級' not in race_class:
                        race_class = "" # heuristic

                print(f"場次: {race_no}")
                print(f"賽事名稱: {race_name}")
                print(f"日期: {date_str}")
                print(f"星期: {day_str}")
                print(f"地點: {venue_str}")
                print(f"時間: {time_str}")
                print(f"場地: {surface}")
                print(f"賽道: {track}")
                print(f"路程: {distance}")
                print(f"獎金: {prize}")
                print(f"評分: {rating}")
                print(f"班次: {race_class}")
            else:
                parsed = urlparse(url)
                qs = parse_qs(parsed.query)
                date_str = qs.get('racedate', [''])[0]
                race_no = qs.get('RaceNo', [''])[0]
                course = qs.get('Racecourse', [''])[0]
                course_name = '跑馬地' if course == 'HV' else '沙田' if course == 'ST' else course
                print(f"場次: 第{race_no}場")
                print(f"日期: {date_str}")
                print(f"地點: {course_name}")

            print("")
            print("#### 第二部分：馬匹資料 (Horse Info)")

            table = soup.find('table', class_='draggable')
            if table:
                tbody = table.find('tbody')
                if tbody:
                    for tr in tbody.find_all('tr'):
                        named = racecard_named_fields(table, tr)
                        # Every value follows its official header; optional columns may be absent.
                        head = table.find('thead')
                        headers = head.find('tr').find_all(['td', 'th'], recursive=False) if head and head.find('tr') else []
                        cells = tr.find_all('td', recursive=False)
                        columns = dict(zip((clean_text(c.get_text(' ', strip=True)) for c in headers),
                                           (clean_text(c.get_text(' ', strip=True)) for c in cells)))
                        if not columns.get('馬匹編號'):
                            continue
                        brand = (columns.get('烙號') or '').upper()
                        fields = [('馬號', '馬匹編號'), ('馬名', '馬名'), ('賽績', '6次近績'),
                                  ('烙號', '烙號'), ('負磅', '負磅'), ('騎師', '騎師'),
                                  ('檔位', '檔位'), ('練馬師', '練馬師'), ('評分', '評分'),
                                  ('評分+/-', '評分+/-'), ('排位體重', '排位體重'), ('馬齡', '馬齡'),
                                  ('分齡讓磅', '分齡讓磅'), ('性別', '性別'),
                                  ('優先參賽次序', '優先參賽次序'), ('上賽距今日數', '上賽距今日數'),
                                  ('配備', '配備'), ('父系', '父系'), ('母系', '母系')]
                        for label, header in fields:
                            print(f"{label}: {columns.get(header)}")
                        if english_names.get(brand):
                            print(f"英文馬名: {english_names[brand]}")
                        profile = parse_horse_profile_link(tr)
                        if profile:
                            print(f"HKJC馬匹ID: {profile['hkjc_horse_id']}")
                            print(f"官方馬匹資料: {profile['horse_profile_url']}")
                        for label, value in named.items():
                            print(f"{label}: {value}")
                        print("")
            else:
                print("Could not find racecard table.")

    except Exception as e:
        # stdout 嗰行 `Error:` 係 batch_extract 嘅舊合約（佢逐行搵），要留；
        # 但 exit 0 會令只睇 returncode 嘅 caller（scan_lineup._fetch）當半截
        # 排位表係完整名單，誤報退出馬（審計 2026-12-26 第 8 項）。
        print(f"Error: {e}")
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(extract_racecard(sys.argv[1]))
    else:
        print("Please provide a URL")
