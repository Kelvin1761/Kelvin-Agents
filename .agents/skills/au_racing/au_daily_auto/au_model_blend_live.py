#!/usr/bin/env python3
"""澳洲賽前：攞新模型（TabICL）預測，寫入場次 `Model_Blend.json`（D11；EXP-20261224-61）。

排程喺第一次評分之後、封存同發佈之前叫呢個檔；成功先帶 WC_AU_MODEL_BLEND=1 逐場重評。
特徵、上傳、雲端程式全部用返紙上測試嗰套（au_tabicl_paper），只係用自己一條隊列同資料夾。
同一份特徵（CSV 雜湊一樣）唔會再計。任何失敗 = 非零退出碼、舊檔留低；過期與否由引擎逐場核對。
退出碼分三種：1 = 雲端失敗；LOCAL_EXIT = 本機原因（太近開跑、排位未齊），冇開過雲端；
UNVERIFIED_EXIT = 未能核實雲端機已停，一定要人睇。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
for item in (ROOT, ROOT / ".agents/scripts", HERE, HERE.parent / "au_wong_choi_auto/scripts"):
    if str(item) not in sys.path:
        sys.path.insert(0, str(item))

import au_tabicl_paper as paper  # noqa: E402
from au_racing_engine import model_blend  # noqa: E402

LEAD_MINUTES = 30    # 逐場計：少過呢個時間就開跑嘅場次唔再混合（排程都用呢個數）
JOB_TIMEOUT = 240    # 正常 2–3 分鐘；連開機、上載要喺排程嘅 BLEND_CLOUD_SECONDS 入面做完
CAPACITY_WAIT = 1    # 雲端冇機位就算，只試一次，出單優先
LOCAL_EXIT, UNVERIFIED_EXIT = 10, 11


class LocalProblem(ValueError):
    """本機原因，未開過雲端或者唔關雲端事。"""


class StopUnverified(RuntimeError):
    """雲端機可能仲開緊。"""


def build(manifest: dict, predictions: dict, meeting: Path, now: dt.datetime) -> dict:
    """齊場齊馬先寫得出；指紋讀返而家份 Logic。"""
    if set(predictions) != set(manifest["races"]):
        raise ValueError("prediction races mismatch")
    races = {}
    for rid, info in manifest["races"].items():
        number = str(info["race_no"])
        horses = {str(k): h for k, h in json.loads((meeting / f"Race_{number}_Logic.json").read_text(encoding="utf-8"))["horses"].items()}
        if not set(predictions[rid]) == set(horses) == set(info["engine_raw"]):
            raise ValueError(f"R{number}: prediction horses mismatch")
        if now >= paper.start_time(info["start_utc"]):
            raise ValueError(f"R{number}: already started")
        try:
            prints = {n: model_blend.fingerprint(h) for n, h in horses.items()}
        except ValueError:      # 一場排位資料唔齊，淨係嗰場照舊
            continue
        races[number] = {"start_utc": info["start_utc"], "horses": {
            n: {"p": predictions[rid][n]["p_win"], "engine_score": info["engine_raw"][n], "fingerprint": prints[n]} for n in horses}}
    if not races:
        raise ValueError("no race has complete card data")
    doc = {"schema": 1, "date": manifest["date"], "meeting": meeting.name, "generated_at": now.isoformat(),
           "input_sha256": manifest["prerace_sha256"], "races": races}
    return {**doc, "seal": model_blend.seal(doc)}


def _prepare(meeting: Path, root: Path, clock, races=None) -> dict:
    try:
        with tempfile.TemporaryDirectory(prefix=".blend-", dir=root) as temp:
            return paper.prepare([meeting], Path(temp) / "x", allow_paper_root=True, clock=clock, races=races)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise LocalProblem(f"{type(exc).__name__}: {exc}") from exc


def _is_current(target: Path, manifest: dict, meeting: Path) -> bool:
    """舊預測係咪仲啱今張卡：同一份特徵，而且重砌出嚟嘅名單、指紋、引擎分、開跑時間完全一樣。"""
    try:
        old = json.loads(target.read_text(encoding="utf-8"))
        if old["seal"] != model_blend.seal(old) or old["input_sha256"] != manifest["prerace_sha256"]:
            return False
        # 上次因為排位未齊冇寫嘅場次放空機率：今次仍然未齊 = 一樣會略過；齊咗 = 同舊檔唔同，要重計
        again = build(manifest, {rid: {n: {"p_win": h["p"]} for n, h in old["races"][str(i["race_no"])]["horses"].items()}
                                 if str(i["race_no"]) in old["races"] else {n: {"p_win": None} for n in i["engine_raw"]}
                                 for rid, i in manifest["races"].items()}, meeting, paper.start_time(old["generated_at"]))
        return again == old
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def _result(queue, job: dict, manifest: dict) -> dict:
    """核實預測真係屬於今張卡、今個凍結模型，先讀。"""
    folder = queue.root / "results" / job["id"] / f"attempt-{job['attempt_serial']}"
    pred, meta = folder / "pred.csv", json.loads((folder / "pred_meta.json").read_text(encoding="utf-8"))
    frozen = json.loads(paper.FROZEN.read_text(encoding="utf-8"))
    model = {"model": frozen["model"], "script_sha256": frozen["cloud_sha256"], "training_sha256": frozen["training_sha256"]}
    if (any(meta.get(k) != v for k, v in model.items()) or meta.get("input_sha256") != manifest["prerace_sha256"]
            or job["args"]["input_sha256"] != manifest["prerace_sha256"] or meta.get("output_sha256") != paper.digest(pred)):
        raise ValueError("prediction does not belong to this card")
    return paper.read_predictions(pred)


def _recover(queue) -> None:
    try:
        failed = queue.recover(unblock=True) or bool(queue.items("running"))
    except Exception as exc:
        raise StopUnverified("無法核實雲端機已停") from exc
    if failed:
        raise StopUnverified("上次雲端機未核實已停")


def _check_queue_stopped(queue):
    try:
        needs_recovery = (queue.root / "blocked.json").exists() or bool(queue.items("running"))
    except Exception:
        _recover(queue)
        return
    if needs_recovery:
        _recover(queue)


def refresh(meeting: Path, root: Path, *, races=None, queue=None, clock=paper.now_utc, train_dir=paper.DEFAULT_TRAIN) -> str:
    """`races` = 淨係要嗰幾場；就嚟開跑嘅場次逐場剔走，唔會拖冧其他場次。"""
    import colab_queue
    meeting, root = Path(meeting).resolve(), Path(root)
    root.mkdir(parents=True, exist_ok=True)
    target = meeting / model_blend.FILE_NAME
    manifest = _prepare(meeting, root, clock, races)
    limit = clock() + dt.timedelta(minutes=LEAD_MINUTES)
    keep = {r["race_no"] for r in manifest["races"].values() if paper.start_time(r["start_utc"]) > limit}
    if not keep:
        raise LocalProblem("too close to the next race")
    if len(keep) < len(manifest["races"]):
        manifest = _prepare(meeting, root, clock, keep)
    queue = queue or colab_queue.Queue(root / "queue")
    _check_queue_stopped(queue)
    if _is_current(target, manifest, meeting):
        return "unchanged"
    try:       # 開雲端之前先知寫唔寫得出：全部場次排位未齊就唔好嘥
        build(manifest, {rid: {n: {"p_win": .5} for n in i["engine_raw"]} for rid, i in manifest["races"].items()}, meeting, clock())
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise LocalProblem(str(exc)) from exc
    try:
        ident = paper.submit([meeting], root, train_dir=train_dir, queue=queue, clock=clock, timeout=JOB_TIMEOUT, races=keep)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise LocalProblem(f"{type(exc).__name__}: {exc}") from exc
    try:
        rc = colab_queue.run_job(queue, ident, CAPACITY_WAIT)
    except Exception:
        _recover(queue)
        raise
    _check_queue_stopped(queue)        # 回傳失敗亦要確認機已停
    job = next((j for _, j in queue.items("done") if j["id"] == ident), None)
    if job is None:
        failed = next((j for _, j in queue.items("failed") if j["id"] == ident), None)
        raise RuntimeError(f"cloud prediction not available (rc={rc}): " + str((failed or {}).get("error") or "雲端額度或同時上限未許可")[:300])
    predictions = _result(queue, job, manifest)
    if _prepare(meeting, root, clock, keep)["prerace_sha256"] != manifest["prerace_sha256"]:   # 雲端計緊嗰陣卡有變
        raise LocalProblem("card changed while the cloud job was running")
    paper.write_atomic(target, build(manifest, predictions, meeting, clock()))
    return "updated"


def main(argv=None) -> int:
    import codex_delegate
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("meeting", type=Path)
    parser.add_argument("--root", type=Path, default=codex_delegate.control_root() / "au_model_blend")
    parser.add_argument("--race", type=int, action="append", help="淨係要呢場（可重覆）；唔寫 = 全部未開跑")
    parser.add_argument("--recover", action="store_true", help="只核實上次中斷嘅雲端機已停")
    a = parser.parse_args(argv)
    try:
        if a.recover:
            import colab_queue
            _recover(colab_queue.Queue(a.root / "queue"))
            return 0
        print("model blend:", refresh(a.meeting, a.root, races=set(a.race) if a.race else None))
        return 0
    except Exception as exc:  # noqa: BLE001 — 排程要一行講得清嘅原因
        print(f"model blend failed: {type(exc).__name__}: {exc}")
        return LOCAL_EXIT if isinstance(exc, LocalProblem) else UNVERIFIED_EXIT if isinstance(exc, StopUnverified) else 1


if __name__ == "__main__":
    raise SystemExit(main())
