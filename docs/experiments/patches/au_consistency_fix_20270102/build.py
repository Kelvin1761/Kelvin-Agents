#!/usr/bin/env python3
"""EXP-20270102-21 第二步：逐臂正式重播，再砌 Colab 上傳檔（唔讀 2026-11-24 起資料；上傳檔冇馬名、冇 SP）。

喺 repo 根目錄（worktree）行。兩個子命令：

1. replay：用 -61 `replay_official.py` 逐臂重播（S2 開，同 live 一樣）；每臂一個全新資料夾，
   因為 replay_official 會重用 `_shards/` 快取，舊資料夾會令臂之間靜靜混埋。四臂可以同時開四個終端機跑。

    S="/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-consistency-20270102"
    PACK="/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-colab-dev/pack"   # 要同 -61 用同一個 pack
    for ARM in base arm1 arm2 both; do
      python3 docs/experiments/patches/au_consistency_fix_20270102/build.py replay --arm $ARM --pack "$PACK" --root "$S"
    done

   base＝兩個開關都關；arm1＝WC_AU_RESEARCH_REPEAT_FIX=1；arm2＝WC_AU_RESEARCH_MARGIN_FIX=1；both＝兩個都開。
   開關由本程式設落子程序環境（唔會繼承你個 shell 嘅值），WC_AU_S2_LIVE 固定 1。
   日期喺重播階段按場次夾：逐行讀名單，一見 > 2026-11-23 即停；只將 2026-08-05 → 11-23 嘅場次用 `--meetings`
   交畀 replay_official，之後嘅場次資料夾唔會打開。arm_env.json 記低 dev_end 同場次範圍。
   第一步 `compare.py` 亦係食呢度嘅 replay_<arm> 資料夾（唔再用 au_dump_engine_leaves 嘅 dump）。

2. pack：核對四份重播，砌上傳分片、自足 Colab 腳本同 job.json（唔會入隊、唔會上傳）。

    python3 docs/experiments/patches/au_consistency_fix_20270102/build.py pack --root "$S" --out "$S/pack"

   核對（任何一項唔過即拒絕）：四份重播都係 `build.py replay` 夾咗 dev_end = 2026-11-23 產生；四份欄位 == D11
   `au_tabicl_frozen.json` input_columns；同場同馬集合四份一致、而且等於 -61 名單；日期全部喺 2026-08-05 → 11-23；
   重播冇漏場；S2 四份一樣有接通；每臂 `f_consistency_score` 真係有郁（否則「冇接通」）；除咗 consistency 同佢下游
   （表現質素、近績質素、含呢啲 leaf 嘅維度、ability）之外冇其他欄郁；標籤（race_id, horse_no）集合 = 名單（唔齊就停，
   空白名次照留）；上傳欄名全部喺 `colab_queue.DOMAIN_COLUMNS["au"]`；每檔 ≤ 8 MiB（pack_au.split_csv_under_limit）、
   總數 ≤ 20；最後交 `colab_queue.validate_job` 行正式閘。唔讀第一步 dump（i628_*.json）。
   完成後印入隊命令同 colab_followup 登記命令（judge.py 用 WC_REPO_ROOT 搵依賴，`--dep` 記低依賴同本機檔）。
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
AU_SCRIPTS = REPO / ".agents/skills/au_racing/au_wong_choi_auto/scripts"
REPLAY = HERE.parent / "au_mix_rejudge_20261224/replay_official.py"
RUN_TABICL = HERE.parent / "au_tabicl_20261222/run_tabicl.py"
STEP2 = HERE / "run_step2.py"
JUDGE = HERE / "judge.py"
JUDGE_DEPS = ("docs/experiments/patches/au_tabicl_20261222/evaluate.py",     # 同 judge.JUDGE_DEPS 一致
              ".agents/skills/shared_racing/eval_metrics.py",
              ".agents/skills/shared_racing/model_evaluation_decision.py",
              ".agents/skills/shared_racing/scripts/market_ruler.py")
QUEUE_ID = "au-consistency-20270102"
FROZEN_JSON = REPO / ".agents/skills/au_racing/au_daily_auto/resources/au_tabicl_frozen.json"
for _p in (REPO / ".agents/scripts", HERE.parent / "racing_blend_refit_20261228", AU_SCRIPTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

ARCHIVE = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch")
ROSTER = ARCHIVE / "au-mix-rejudge-20261224/full/features.csv.gz"
LABELS = ARCHIVE / "au-tabicl-20261222/full_v3/labels.csv.gz"

START, DEV_END, HOLDOUT_START = "2026-08-05", "2026-11-23", "2026-11-24"
FLAG_NAMES = ("WC_AU_RESEARCH_REPEAT_FIX", "WC_AU_RESEARCH_MARGIN_FIX")
ARM_FLAGS = {
    "base": {},
    "arm1": {"WC_AU_RESEARCH_REPEAT_FIX": "1"},
    "arm2": {"WC_AU_RESEARCH_MARGIN_FIX": "1"},
    "both": {"WC_AU_RESEARCH_REPEAT_FIX": "1", "WC_AU_RESEARCH_MARGIN_FIX": "1"},
}
ARMS = tuple(ARM_FLAGS)
RUNNER_ID = ["race_id", "horse_no"]
ID_COLS = ("race_id", "date", "horse_no", "horse")
DOWNSTREAM_LEAVES = ("consistency_score", "performance_quality_score", "form_quality_score")
MAX_FILES = 20
START_TAG, END_TAG = "# === RUN_TABICL_IMPORT_START ===", "# === RUN_TABICL_IMPORT_END ==="
EXPECTED_LINE = "EXPECTED_INPUT_SHA256: dict[str, str] = {}"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def engine_digest() -> str:
    """AU scripts 目錄所有 .py（引擎、orchestrator）合併指紋；四臂要一樣。"""
    h = hashlib.sha256()
    for p in sorted(AU_SCRIPTS.rglob("*.py")):
        if "__pycache__" in p.parts or "tests" in p.parts:
            continue
        h.update(p.relative_to(AU_SCRIPTS).as_posix().encode("utf-8") + b"\0" + p.read_bytes())
    return h.hexdigest()


def iso_day(s) -> bool:
    """YYYY-MM-DD 而且係真實存在嘅日期（2026-09-31、2026-10-00 唔收）。"""
    s = str(s)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return False
    try:
        date.fromisoformat(s)
    except ValueError:
        return False
    return True


# ---------------------------------------------------------------- replay

def dev_meetings(roster: Path) -> list[str]:
    """逐行讀名單（只讀 race_id、date），一見 dev 窗以外嘅日期即停；回 2026-08-05 → 11-23 嘅場次資料夾名。"""
    names = set()
    with gzip.open(roster, "rt", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            d, rid = str(r["date"]), str(r["race_id"])
            if not iso_day(d) or not (START <= d <= DEV_END):
                raise SystemExit(f"名單有 dev 窗（{START} → {DEV_END}）以外嘅日期 {d!r}，即停，唔重播")
            name = rid.split("|")[1]
            if name[:10] != d:
                raise SystemExit(f"名單場次名同日期對唔上：{rid}")
            names.add(name)
    if not names:
        raise SystemExit("名單冇場次")
    return sorted(names)


def cmd_replay(a) -> int:
    out = a.root / f"replay_{a.arm}"
    if out.exists():
        raise SystemExit(f"{out} 已經存在：replay_official 會重用 _shards 快取，臂之間會混；請用全新資料夾")
    meetings = dev_meetings(a.roster)      # 重播階段按場次夾日期：只交 ≤ 11-23 嘅場次，之後嘅場次資料夾唔會打開
    env = {k: v for k, v in os.environ.items() if k not in FLAG_NAMES}
    env.update(ARM_FLAGS[a.arm])
    env["WC_AU_S2_LIVE"] = "1"
    before = engine_digest()
    out.mkdir(parents=True)
    cmd = [sys.executable, str(REPLAY), "--pack", str(a.pack), "--v3", str(a.roster), "--out", str(out),
           "--meetings", *meetings]
    print("跑：", " ".join(f"{k}={v}" for k, v in ARM_FLAGS[a.arm].items()), *cmd[:8],
          f"--meetings <{len(meetings)} 場次：{meetings[0]} → {meetings[-1]}>", flush=True)
    subprocess.run(cmd, env=env, check=True, cwd=REPO)
    after = engine_digest()
    if after != before:
        raise SystemExit("重播期間引擎程式改咗，呢份重播作廢")
    meta = {"arm": a.arm, "flags": ARM_FLAGS[a.arm], "WC_AU_S2_LIVE": "1", "engine_sha256": after,
            "roster": str(a.roster), "roster_sha256": sha256_file(a.roster), "pack": str(a.pack),
            "dev_end": DEV_END, "meetings": len(meetings), "meeting_dates": [meetings[0][:10], meetings[-1][:10]]}
    (out / "arm_env.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"完成 {a.arm} → {out}")
    return 0


# ---------------------------------------------------------------- pack

def check_dates(dates: pd.Series, what: str) -> None:
    ds = dates.astype(str)
    if not ds.str.fullmatch(r"\d{4}-\d{2}-\d{2}").all():
        raise SystemExit(f"{what} 有唔係 ISO 嘅日期")
    if pd.to_datetime(ds, format="%Y-%m-%d", errors="coerce").isna().any():
        raise SystemExit(f"{what} 有唔存在嘅日期（例如 2026-09-31）")
    if ds.max() >= HOLDOUT_START:
        raise SystemExit(f"{what} 有 2026-11-24 起嘅資料，拒絕")
    if ds.min() < START:
        raise SystemExit(f"{what} 有 {START} 之前嘅資料")


def load_replay(root: Path, arm: str, input_columns: list[str]):
    d = root / f"replay_{arm}"
    meta_path = d / "arm_env.json"
    if not meta_path.is_file():
        raise SystemExit(f"{d} 冇 arm_env.json：要用 `build.py replay` 產生，唔收手動重播")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if meta.get("arm") != arm or meta.get("flags") != ARM_FLAGS[arm] or meta.get("WC_AU_S2_LIVE") != "1":
        raise SystemExit(f"{arm} 嘅開關記錄唔啱：{meta}")
    md = meta.get("meeting_dates") or []
    if (meta.get("dev_end") != DEV_END or len(md) != 2 or not all(iso_day(x) for x in md)
            or not (START <= md[0] <= md[1] <= DEV_END)):
        raise SystemExit(f"{arm} 唔係喺重播階段夾到 {DEV_END} 嘅輸出（arm_env.json 冇 dev_end／場次範圍），唔收")
    summ = json.loads((d / "summary.json").read_text(encoding="utf-8"))
    if summ.get("races_missing"):
        raise SystemExit(f"{arm} 重播漏咗 {len(summ['races_missing'])} 場，拒絕")
    feat = pd.read_csv(d / "features.csv.gz", dtype={"race_id": str, "date": str, "horse": str})
    check_dates(feat["date"], f"{arm} features")
    if list(feat.columns) != input_columns:
        raise SystemExit(f"{arm} 欄位同 D11 input_columns 唔同")
    if feat.duplicated(RUNNER_ID).any():
        raise SystemExit(f"{arm} 有重覆馬匹")
    comp = pd.read_csv(d / "components.csv.gz", usecols=["race_id", "horse_no", "s2_ok"], dtype={"race_id": str})
    feat = feat.sort_values(["date", "race_id", "horse_no"]).reset_index(drop=True)
    comp = comp.sort_values(RUNNER_ID).reset_index(drop=True)
    return feat, comp, meta


def changed_mask(a: pd.Series, b: pd.Series) -> pd.Series:
    return ~((a == b) | (a.isna() & b.isna()))


def moved_columns(base: pd.DataFrame, other: pd.DataFrame) -> dict[str, int]:
    out = {}
    for c in base.columns:
        if c in ID_COLS:
            continue
        n = int(changed_mask(base[c], other[c]).sum())
        if n:
            out[c] = n
    return out


def allowed_moves() -> set[str]:
    from au_racing_engine import dimensions as au_dims

    dims = {f"m_{s.key}" for s in au_dims.DIMENSION_SPECS if any(leaf in DOWNSTREAM_LEAVES for leaf, _ in s.leaves)}
    return {"ability", *(f"f_{k}" for k in DOWNSTREAM_LEAVES), *dims}


def load_labels(path: Path, ids: pd.DataFrame) -> pd.DataFrame:
    """標籤只讀 race_id、horse_no、finish_pos；身份集合要同名單完全一樣（唔齊就停），空白名次合法、照留。"""
    labels = pd.read_csv(path, usecols=["race_id", "horse_no", "finish_pos"], dtype={"race_id": str})
    if (labels["race_id"].str[:10] > DEV_END).any():
        raise SystemExit("標籤檔有 2026-11-24 起嘅場，拒絕")
    labels["horse_no"] = pd.to_numeric(labels["horse_no"], errors="raise").astype(int)
    if labels.duplicated(RUNNER_ID).any():
        raise SystemExit("標籤有重覆馬匹")
    want = set(zip(ids["race_id"], ids["horse_no"].astype(int)))
    got = set(zip(labels["race_id"], labels["horse_no"]))
    if got != want:
        raise SystemExit(f"標籤馬匹集合同名單唔同：缺 {len(want - got)} 匹、多 {len(got - want)} 匹（揀錯標籤檔？）")
    return labels


def register_command(out: Path, labels: Path) -> str:
    """colab_followup 登記：判官封存後經 WC_REPO_ROOT 搵共用程式；依賴同本機檔全部 --dep 記雜湊。"""
    local = out.resolve() / "local"
    args = ["--pred", "{result}/pred.csv", "--summary", "{result}/summary.json", "--local", str(local),
            "--labels", str(labels.resolve()), "--out", "{out}"]
    deps = [f"repo:{d}" for d in JUDGE_DEPS]
    deps += [str(local / f"features_{arm}.csv.gz") for arm in ARMS] + [str(local / "manifest.json"), str(labels.resolve())]
    parts = ["python3", ".agents/scripts/colab_followup.py", "register", "--id", QUEUE_ID,
             "--judge", str(JUDGE.relative_to(REPO)), "--title", "EXP-20270102-21 第二步"]
    parts += [f"--arg={x}" for x in args] + [f"--dep={d}" for d in deps]
    return " ".join(shlex.quote(p) for p in parts)


def bundle_script(hashes: dict[str, str], dest: Path) -> str:
    body = RUN_TABICL.read_text(encoding="utf-8").split('\nif __name__ == "__main__":\n')[0]
    body = "\n".join(ln for ln in body.splitlines() if ln.strip() != "from __future__ import annotations")
    src = STEP2.read_text(encoding="utf-8")
    if src.count(START_TAG) != 1 or src.count(END_TAG) != 1 or src.count(EXPECTED_LINE) != 1:
        raise SystemExit("run_step2.py 標記唔啱")
    pre, rest = src.split(START_TAG, 1)
    _, post = rest.split(END_TAG, 1)
    post = post.replace(EXPECTED_LINE, f"EXPECTED_INPUT_SHA256: dict[str, str] = {hashes!r}", 1)
    text = (pre + "# === BUNDLED run_tabicl.py（" + sha256_file(RUN_TABICL)[:12] + "）START ===\n" + body
            + "\n# === BUNDLED run_tabicl.py END ===" + post)
    compile(text, str(dest), "exec")
    dest.write_text(text, encoding="utf-8")
    return sha256_file(dest)


def cmd_pack(a) -> int:
    """先用 mkdir 原子佔住 --out（兩個程序同時打包同一個 --out，後嗰個即刻失敗，唔會搬入 pack/pack/）；
    中途失敗就清返自己佔咗嘅資料夾。"""
    a.out.parent.mkdir(parents=True, exist_ok=True)
    try:
        a.out.mkdir()
    except FileExistsError:
        raise SystemExit(f"{a.out} 已經存在，唔覆寫") from None
    try:
        return _pack(a)
    except BaseException:
        shutil.rmtree(a.out, ignore_errors=True)
        raise


def _pack(a) -> int:
    import colab_queue
    from pack_au import split_csv_under_limit

    input_columns = json.loads(FROZEN_JSON.read_text(encoding="utf-8"))["input_columns"]
    frames, comps, metas = {}, {}, {}
    for arm in ARMS:
        frames[arm], comps[arm], metas[arm] = load_replay(a.root, arm, input_columns)
        print(f"{arm}: {len(frames[arm])} 匹、{frames[arm]['race_id'].nunique()} 場", flush=True)

    # 四份同一個引擎、同一份名單
    if len({m["engine_sha256"] for m in metas.values()}) != 1 or len({m["roster_sha256"] for m in metas.values()}) != 1:
        raise SystemExit("四臂唔係同一個引擎版本／名單重播")
    if metas["base"]["roster_sha256"] != sha256_file(a.roster):
        raise SystemExit("重播用嘅名單同 --roster 唔同")
    base = frames["base"]
    for arm in ARMS[1:]:
        f = frames[arm]
        if len(f) != len(base) or not f[["race_id", "horse_no", "date", "horse"]].equals(base[["race_id", "horse_no", "date", "horse"]]):
            raise SystemExit(f"{arm} 同場同馬集合同 base 唔一致，拒絕")
        if not comps[arm].equals(comps["base"]):
            raise SystemExit(f"{arm} 嘅 S2 接通情況同 base 唔同")
    if int(comps["base"]["s2_ok"].sum()) == 0:
        raise SystemExit("S2 冇接通（s2_ok 全部 0），唔係 live 設定")
    roster = pd.read_csv(a.roster, usecols=["race_id", "horse_no", "date"], dtype={"race_id": str, "date": str})
    check_dates(roster["date"], "名單")
    if set(zip(roster["race_id"], roster["horse_no"])) != set(zip(base["race_id"], base["horse_no"])) or len(roster) != len(base):
        raise SystemExit("重播名單同 -61 名單唔一致")

    # 只准 consistency 同佢下游郁
    allowed = allowed_moves()
    report = {"runners": len(base), "races": int(base["race_id"].nunique()), "s2_ok": int(comps["base"]["s2_ok"].sum()),
              "allowed_moves": sorted(allowed), "arms": {}}
    for arm in ARMS[1:]:
        moved = moved_columns(base, frames[arm])
        extra = set(moved) - allowed
        if extra:
            raise SystemExit(f"{arm} 有預期以外嘅欄郁咗：{sorted(extra)}，停低查")
        if "f_consistency_score" not in moved:
            raise SystemExit(f"{arm} consistency 一匹都冇變：冇接通，停低查")
        cm = changed_mask(base["f_consistency_score"], frames[arm]["f_consistency_score"])
        am = changed_mask(base["ability"], frames[arm]["ability"])
        d = frames[arm]["f_consistency_score"] - base["f_consistency_score"]
        report["arms"][arm] = {"moved_columns": moved, "consistency_runners": int(cm.sum()),
                               "consistency_races": int(base.loc[cm, "race_id"].nunique()),
                               "up": int((d[cm] > 0).sum()), "down": int((d[cm] < 0).sum()),
                               "ability_runners": int(am.sum()), "ability_races": int(base.loc[am, "race_id"].nunique())}
        print(f"{arm}: consistency 郁 {int(cm.sum())} 匹／ability 郁 {int(am.sum())} 匹；郁咗嘅欄 {moved}", flush=True)
    old = pd.read_csv(a.roster, usecols=["race_id", "horse_no", "ability"], dtype={"race_id": str})
    old = old.merge(base[["race_id", "horse_no", "ability"]], on=RUNNER_ID, suffixes=("_61", "_now"), validate="one_to_one")
    report["vs_roster_file_ability_changed"] = int(((old["ability_61"] - old["ability_now"]).abs() > 1e-6).sum())

    # 上傳表：base 帶 finish_pos；臂只有特徵。欄名一律過 DOMAIN_COLUMNS["au"]
    labels = load_labels(a.labels, base[RUNNER_ID])
    feature_cols = [c for c in input_columns if c != "horse"]
    uploads = {arm: frames[arm][feature_cols].copy() for arm in ARMS}
    uploads["base"] = uploads["base"].merge(labels, on=RUNNER_ID, how="left", validate="one_to_one", indicator=True)
    if not (uploads["base"].pop("_merge") == "both").all():
        raise SystemExit("標籤對唔齊名單")
    allowed_re = colab_queue.DOMAIN_COLUMNS["au"][1]
    for arm, df in uploads.items():
        bad = [c for c in df.columns if not re.fullmatch(allowed_re, c)]
        if bad:
            raise SystemExit(f"{arm} 有未批欄名：{bad}")
    report["labelled_runners"] = int(uploads["base"]["finish_pos"].notna().sum())

    with tempfile.TemporaryDirectory(dir=a.out, prefix=".staging-") as tmp:   # 喺自己佔咗嘅 --out 入面砌
        stage = Path(tmp) / "pack"
        up, local = stage / "upload", stage / "local"
        up.mkdir(parents=True)
        local.mkdir()
        parts = []
        for arm in ARMS:
            parts += split_csv_under_limit(uploads[arm], up, f"au_{arm}")
        if len(parts) > MAX_FILES:
            raise SystemExit(f"分片 {len(parts)} 個，超過 {MAX_FILES}")
        hashes = {p.name: sha256_file(p) for p in parts}
        script = up / "step2_colab.py"
        script_sha = bundle_script(hashes, script)
        job = dict(domain="au", script=str(script), input=[str(p) for p in parts],
                   output=["/content/pred.csv", "/content/summary.json"],
                   gpu="L4", gpu_fallbacks=["T4"], pip=["tabicl==2.2.1"], timeout=a.timeout)
        _, est_cu = colab_queue.validate_job(job, "EXP-20270102-21 第二步", priority=1, est_cu=a.est_cu, max_attempts=1)
        for arm in ARMS:
            frames[arm].to_csv(local / f"features_{arm}.csv.gz", index=False)
        final = a.out.resolve()
        job = {**job, "script": str(final / "upload" / script.name),
               "input": [str(final / "upload" / p.name) for p in parts]}
        (up / "job.json").write_text(json.dumps(job, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        manifest = {"experiment": "EXP-20270102-21", "upload_sha256": hashes, "script_sha256": script_sha,
                    "labels": {"path": str(a.labels), "sha256": sha256_file(a.labels)},
                    "local_features_sha256": {arm: sha256_file(local / f"features_{arm}.csv.gz") for arm in ARMS},
                    "replays": metas, "queue_reserve_cu": round(est_cu, 2), "report": report}
        (local / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        for sub in ("upload", "local"):          # 同一個檔案系統內 rename；目標由本程序獨佔，唔會撞
            os.rename(stage / sub, final / sub)
    print(f"分片 {len(parts)} 個；隊列預留 {est_cu:.2f} CU → {a.out}")
    print("以下兩個命令要 Kelvin／總指揮決定先做；先登記判官、後入隊（登記要喺結果出之前）：")
    print("登記判官：" + register_command(a.out, a.labels))
    print(f"入隊：python3 .agents/scripts/colab_queue.py add --job-json "
          f"\"{a.out / 'upload/job.json'}\" --title \"EXP-20270102-21 第二步\" --est-cu {a.est_cu} --id {QUEUE_ID}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("replay")
    r.add_argument("--arm", required=True, choices=ARMS)
    r.add_argument("--pack", required=True, type=Path)
    r.add_argument("--root", required=True, type=Path)
    r.add_argument("--roster", type=Path, default=ROSTER)
    p = sub.add_parser("pack")
    p.add_argument("--root", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--roster", type=Path, default=ROSTER)
    p.add_argument("--labels", type=Path, default=LABELS)
    p.add_argument("--timeout", type=int, default=7200)
    p.add_argument("--est-cu", type=float, default=4.0)
    a = ap.parse_args(argv)
    return cmd_replay(a) if a.cmd == "replay" else cmd_pack(a)


if __name__ == "__main__":
    raise SystemExit(main())
