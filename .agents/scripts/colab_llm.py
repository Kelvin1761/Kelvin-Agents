#!/usr/bin/env python3
"""Colab CLI 開源模型後備（Plan B-2）＋ 官方 Gemini API（Google AI Pro $10/月 Cloud Credit）。

用法：
  python3 colab_llm.py status
  python3 colab_llm.py models
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import codex_delegate as delegate  # noqa: E402

MIN_CU_RESERVE = delegate.COLAB_RESERVE_CU
DEFAULT_TIMEOUT = 900
START_MARKER = "<<<COLAB_LLM_START>>>"
END_MARKER = "<<<COLAB_LLM_END>>>"

DEFAULT_GEMINI_API_MODEL = "gemini-4-hydrogen"
GEMINI_API_BUDGET_AUD = 12.0
GEMINI_API_MAX_DAILY_CALLS = 20
# 保守定價（AUD / 1M tokens，高於實際 USD 匯率換算，確保本機硬停線先於 AUD $15.07 觸發）
INPUT_AUD_PER_M = 4.0
OUTPUT_AUD_PER_M = 20.0

QWEN4_REPO = "Qwen/Qwen4-35B-A3B-FP8"
QWEN38_REPO = "ggml-org/Qwen3.8-27B-GGUF"
GEMMA4_REPO = "ggml-org/gemma-4-31B-it-GGUF"  # 官方 llama.cpp org（M3：唔用第三方 repo）

# 只准由官方／可信 org 下載權重（M3，2026-12-10）
TRUSTED_HF_ORGS = ("Qwen", "google", "ggml-org")

T4_CU_PER_HR = 1.5

COLAB_MODELS: dict[str, dict[str, str | float]] = {
    "qwen4": {"gpu": "A100", "repo": QWEN4_REPO, "filename": "", "engine": "vllm", "cu_per_hr": 7.5, "fallback": "balanced", "use": "FP8 抽取；硬件及引擎未驗證（503 降去 T4 14B）"},
    "qwen38": {"gpu": "L4", "repo": QWEN38_REPO, "filename": "", "engine": "llama", "cu_per_hr": 1.7, "fallback": "balanced", "use": "4-bit GGUF 抽取；未驗證（503 降去 T4 14B）"},
    "gemma4": {"gpu": "L4", "repo": GEMMA4_REPO, "filename": "", "engine": "llama", "cu_per_hr": 1.7, "fallback": "balanced", "use": "4-bit GGUF 跨家族對照；未驗證（503 降去 T4 14B）"},
    "fast": {
        "gpu": "T4",
        "repo": "Qwen/Qwen2.5-7B-Instruct-GGUF",
        "filename": "qwen2.5-7b-instruct-q4_k_m.gguf",
        "cu_per_hr": T4_CU_PER_HR,
        "use": "legacy：每日覆盤解讀 JSON、調查員封包、快速港式中文摘要",
    },
    "balanced": {
        "gpu": "T4",
        "repo": "Qwen/Qwen2.5-14B-Instruct-GGUF",
        "filename": "qwen2.5-14b-instruct-q4_k_m.gguf",
        "cu_per_hr": T4_CU_PER_HR,
        "use": "legacy：每週 AI 總結、複雜個案調查（14B 4-bit ~9GB 喺 T4 跑）",
    },
    "heavy": {
        "gpu": "A100",
        "repo": "Qwen/Qwen2.5-32B-Instruct-GGUF",
        "filename": "qwen2.5-32b-instruct-q4_k_m.gguf",
        "cu_per_hr": 13.0,
        "fallback": "balanced",
        "use": "legacy：大型語料深度覆檢（A100 503 自動降級去 T4 14B）",
    },
}

GEMINI_API_ENV_FILE = Path.home() / ".wongchoi_gemini_api.env"


def colab_available(min_cu: float = MIN_CU_RESERVE, usage: dict | None = None) -> tuple[bool, str]:
    """檢查 Plan B-2 Colab GPU LLM 係咪可用。"""
    if os.environ.get("WC_DISABLE_COLAB_LLM") == "1":
        return False, "WC_DISABLE_COLAB_LLM=1 已停用"
    if shutil.which("colab") is None:
        return False, "colab CLI 唔喺 PATH"
    info = usage if usage is not None else delegate.read_colab_usage()
    if not info:
        return False, "讀唔到 colab usage（未登入或逾時）"
    bal = float(info.get("balance") or 0.0)
    if bal < min_cu:
        return False, f"Colab 餘額 {bal:.1f} CU < 最低保留 {min_cu:.1f} CU"
    return True, f"可用（剩 {bal:.1f} CU）"


def extract_delimited_reply(stdout: str) -> str:
    """從 `colab run` stdout 抽取標記之間嘅模型回覆，避免混入下載日誌。"""
    if not stdout:
        return ""
    pattern = re.escape(START_MARKER) + r"\s*(.*?)\s*" + re.escape(END_MARKER)
    matches = re.findall(pattern, stdout, re.S)
    return matches[-1].strip() if matches else ""


def _build_remote_script(payload_b64: str, spec: dict[str, str | float]) -> str:
    return f'''#!/usr/bin/env python3
"""Ephemeral Colab GPU inference worker for Wong Choi Plan B-2."""
import base64
import json
import os
import subprocess
import sys

PAYLOAD = json.loads(base64.b64decode("{payload_b64}").decode("utf-8"))
REPO = {spec["repo"]!r}
FILENAME = {spec["filename"]!r}

def _pip(*pkgs):
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", *pkgs])

try:
    import llama_cpp  # noqa: F401
except ImportError:
    try:
        subprocess.check_call([
            sys.executable, "-m", "pip", "install", "-q", "llama-cpp-python",
            "--extra-index-url", "https://abetlen.github.io/llama-cpp-python/whl/cu124",
        ])
    except subprocess.CalledProcessError:
        _pip("llama-cpp-python")

try:
    import huggingface_hub  # noqa: F401
except ImportError:
    _pip("huggingface_hub")

from huggingface_hub import hf_hub_download
from llama_cpp import Llama

model_path = hf_hub_download(repo_id=REPO, filename=FILENAME, cache_dir="/tmp/hf_cache")
llm = Llama(model_path=model_path, n_ctx=16384, n_gpu_layers=-1, verbose=False)

parts = [PAYLOAD["prompt"]]
for name, content in sorted((PAYLOAD.get("files") or {{}}).items()):
    parts.append(f"\\n--- FILE: {{name}} ---\\n{{content}}")
full_prompt = "\\n".join(parts)

resp = llm.create_chat_completion(
    messages=[
        {{"role": "system", "content": "你係 Wong Choi 唯讀分析員，嚴格按要求輸出，只引用提供嘅數據，永遠唔好編造數字。"}},
        {{"role": "user", "content": full_prompt}},
    ],
    temperature=0.2,
    max_tokens=2048,
)
text = (resp.get("choices") or [{{}}])[0].get("message", {{}}).get("content", "")
print("{START_MARKER}")
print(text.strip())
print("{END_MARKER}")
'''


def _exec_colab_llm(
    payload_b64: str,
    spec: dict[str, str | float],
    timeout: int,
    runner=None,
) -> tuple[str, str, bool]:
    """執行一次一次性 `colab run --gpu <GPU>`；回傳 (reply, err, is_503)。"""
    gpu = str(spec["gpu"])
    with tempfile.TemporaryDirectory(prefix="colab_llm_") as tmp:
        script_path = Path(tmp) / "run_llm.py"
        script_path.write_text(_build_remote_script(payload_b64, spec), encoding="utf-8")
        cmd = ["colab", "run", "--gpu", gpu, str(script_path)]
        try:
            proc = (runner or subprocess.run)(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return "", f"{type(exc).__name__}: {exc}", False

    reply = extract_delimited_reply(proc.stdout or "")
    combined = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()
    if proc.returncode != 0 or not reply:
        is_503 = proc.returncode != 0 and "503" in combined
        detail = combined[-300:] or f"colab run rc={proc.returncode}"
        return "", detail, is_503
    return reply, "", False


def run_colab_llm(
    prompt: str,
    files: dict[str, str] | None = None,
    tier: str = "fast",
    timeout: int = DEFAULT_TIMEOUT,
    runner=None,
) -> tuple[str, str]:
    """用一次性 `colab run --gpu <GPU>` 跑開源 Qwen 模型；跑完即釋放 VM。高級卡 503 時自動降級去 fallback tier。"""
    if runner is None and os.environ.get("PYTEST_CURRENT_TEST"):
        raise RuntimeError("PYTEST_CURRENT_TEST 下禁止呼叫真實 run_colab_llm，必須注入 runner")
    spec = COLAB_MODELS.get(tier)
    if spec is None:
        return "", f"唔支援嘅 Colab 模型級別：{tier}"
    if tier in ("qwen4", "qwen38", "gemma4"):
        return "", "新模型只供 colab_smoke_llm 測試，未驗證前不可作文字後備"
    if runner is None:
        ok, why = colab_available()
        if not ok:
            return "", f"Colab LLM 不可用：{why}"

    payload = json.dumps({"prompt": prompt, "files": files or {}}, ensure_ascii=False).encode("utf-8")
    payload_b64 = base64.b64encode(payload).decode("ascii")

    reply, err, is_503 = _exec_colab_llm(payload_b64, spec, timeout, runner=runner)
    if reply and not err:
        return reply, ""

    fallback_tier = str(spec.get("fallback") or "")
    if is_503 and fallback_tier and fallback_tier != tier and fallback_tier in COLAB_MODELS:
        orig_gpu = str(spec["gpu"])
        fb_spec = COLAB_MODELS[fallback_tier]
        notice = f"已降級去 T4 14B（原 {tier}/{orig_gpu} 遇 503）"
        print(f"⚠️ {notice}", file=sys.stderr)
        fb_reply, fb_err, _ = _exec_colab_llm(payload_b64, fb_spec, timeout, runner=runner)
        if fb_reply and not fb_err:
            return fb_reply, ""  # 降級只寫 stderr：reply 要保持可 json.loads
        return "", f"{notice}，但 {fallback_tier} 亦失敗：{fb_err}"

    return "", err


def _read_gemini_api_key(env_path: Path | None = None) -> str | None:
    """讀 `WONGCHOI_GEMINI_API_KEY` 或 `~/.wongchoi_gemini_api.env`（Google AI Pro $10/月 Cloud Credit）。"""
    key = os.environ.get("WONGCHOI_GEMINI_API_KEY") or os.environ.get("GEMINI_API_KEY")
    if key and key.strip():
        return key.strip()
    path = env_path or GEMINI_API_ENV_FILE
    if not path.is_file():
        return None
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() in ("WONGCHOI_GEMINI_API_KEY", "GEMINI_API_KEY"):
                val = v.strip().strip("\"'")
                if val:
                    return val
    except OSError:
        return None
    return None


def _gemini_usage_file() -> Path:
    return delegate.control_root() / "gemini_api_usage.jsonl"


def _budget_limits() -> tuple[float, int]:
    try:
        aud = float(os.environ.get("WONGCHOI_GEMINI_API_BUDGET_AUD") or GEMINI_API_BUDGET_AUD)
    except ValueError:
        aud = GEMINI_API_BUDGET_AUD
    try:
        daily = int(os.environ.get("WONGCHOI_GEMINI_API_MAX_DAILY_CALLS") or GEMINI_API_MAX_DAILY_CALLS)
    except ValueError:
        daily = GEMINI_API_MAX_DAILY_CALLS
    return max(0.0, aud), max(1, daily)


def gemini_api_spend_summary(now: float | None = None, path: Path | None = None) -> dict:
    """統計本月估算開支（AUD）同今日呼叫次數。"""
    dt = datetime.fromtimestamp(now if now is not None else time.time(), tz=timezone.utc).astimezone()
    month, day = dt.strftime("%Y-%m"), dt.strftime("%Y-%m-%d")
    target = path or _gemini_usage_file()
    month_aud = 0.0
    month_calls = 0
    day_calls = 0
    if target.is_file():
        try:
            for line in target.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get("month") == month:
                    month_aud += float(row.get("est_aud") or 0.0)
                    month_calls += 1
                if row.get("day") == day:
                    day_calls += 1
        except OSError:
            pass
    return {
        "month": month,
        "day": day,
        "month_aud": round(month_aud, 4),
        "month_calls": month_calls,
        "day_calls": day_calls,
    }


def _record_gemini_api_usage(model: str, usage: dict, path: Path | None = None, now: float | None = None) -> float:
    in_tok = int((usage or {}).get("promptTokenCount") or 0)
    out_tok = int((usage or {}).get("candidatesTokenCount") or 0) + int((usage or {}).get("thoughtsTokenCount") or 0)
    est_aud = round((in_tok * INPUT_AUD_PER_M + out_tok * OUTPUT_AUD_PER_M) / 1_000_000, 6)
    ts = now if now is not None else time.time()
    dt = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone()
    entry = {
        "ts": ts,
        "month": dt.strftime("%Y-%m"),
        "day": dt.strftime("%Y-%m-%d"),
        "model": model,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "est_aud": est_aud,
    }
    target = path or _gemini_usage_file()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return est_aud


def run_gemini_api(
    prompt: str,
    files: dict[str, str] | None = None,
    model: str | None = None,
    timeout: int = 180,
    env_path: Path | None = None,
    opener=None,
    usage_path: Path | None = None,
) -> tuple[str, str]:
    """用官方 Gemini REST API（Pro credit）；設本機月度 AUD 硬上限＋每日次數上限防止超支。"""
    key = _read_gemini_api_key(env_path)
    if not key:
        return "", "未設定 WONGCHOI_GEMINI_API_KEY / ~/.wongchoi_gemini_api.env（跳過）"
    budget_aud, max_daily = _budget_limits()
    spend = gemini_api_spend_summary(path=usage_path)
    if spend["month_aud"] >= budget_aud or spend["day_calls"] >= max_daily:
        return "", (f"官方 Gemini API 已達本機硬上限（本月 {spend['month_aud']:.2f}/{budget_aud:.2f} AUD；"
                    f"今日 {spend['day_calls']}/{max_daily} 次），自動跳過以防超支")

    chosen_model = model or os.environ.get("WONGCHOI_GEMINI_API_MODEL") or DEFAULT_GEMINI_API_MODEL
    parts = [prompt]
    for name, content in sorted((files or {}).items()):
        parts.append(f"\n--- FILE: {name} ---\n{content}")
    body = json.dumps({
        "contents": [{"role": "user", "parts": [{"text": "\n".join(parts)}]}],
        "generationConfig": {"temperature": 0.2},
    }).encode("utf-8")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{chosen_model}:generateContent?key={key}"
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        open_fn = opener or urllib.request.urlopen
        with open_fn(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        _record_gemini_api_usage(chosen_model, data.get("usageMetadata") or {}, path=usage_path)
        cands = data.get("candidates") or []
        text_parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
        text = "".join(str(p.get("text") or "") for p in text_parts).strip()
        return (text, "") if text else ("", "Gemini API 冇輸出")
    except urllib.error.HTTPError as exc:
        msg = str(exc.reason or "")
        try:
            err_body = json.loads(exc.read().decode("utf-8", "replace"))
            msg = str((err_body.get("error") or {}).get("message") or msg)
        except Exception:  # noqa: BLE001
            pass
        msg = msg.replace(key, "[REDACTED]")
        return "", f"HTTP {exc.code}: {msg}"[:300]
    except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError) as exc:
        return "", f"{type(exc).__name__}: {str(exc).replace(key, '[REDACTED]')}"[:300]



def resolve_files(tier, list_files=None):
    spec = COLAB_MODELS[tier]
    if list_files is None:
        from huggingface_hub import list_repo_files
        list_files = list_repo_files
    files = list_files(str(spec["repo"]))
    if spec.get("engine") == "vllm":
        if "config.json" not in files or not any(f.endswith(".safetensors") for f in files):
            raise ValueError(f"{spec['repo']} 缺少 config 或 safetensors")
        return [f for f in files if f == "config.json" or f.endswith(".safetensors")]
    if spec.get("filename"):
        matches = [f for f in files if f == spec["filename"]]
    else:
        matches = [f for f in files if f.lower().endswith("q4_k_m.gguf") and "mmproj" not in f.lower() and "mtp" not in f.lower() and "dflash" not in f.lower()]
    if len(matches) != 1:
        raise ValueError(f"{spec['repo']} 找不到唯一 Q4_K_M GGUF：{matches}")
    return matches

def resolve_on_colab(tier):
    """Resolve metadata on a disposable Colab VM, never on the local host."""
    import argparse
    import tempfile
    import colab_job
    spec = COLAB_MODELS[tier]
    with tempfile.TemporaryDirectory(prefix="colab-resolve-") as tmp:
        script = Path(tmp) / "resolve.py"
        output = Path(tmp) / "result.json"
        script.write_text("from huggingface_hub import list_repo_files\nimport json\n" +
                          "files=list_repo_files(" + repr(str(spec['repo'])) + ")\n" +
                          "open('/content/resolve.json','w').write(json.dumps(files))\n", encoding="utf-8")
        args = argparse.Namespace(script=str(script), input=[], input_dir=[], repo_bundle=[], allow_dirty=False,
            workdir='/content/repo', holdout_after='2024-07-31', allow_post_holdout=False,
            output=[f'/content/resolve.json:{output}'], gpu='none', timeout=600,
            title=f'resolve public model metadata {tier}', pip=['huggingface_hub'], dry_run=False)
        if colab_job.run_job(args):
            raise RuntimeError("Colab resolve 失敗")
        files = json.loads(output.read_text(encoding="utf-8"))
        return resolve_files(tier, list_files=lambda _: files)


def cmd_status() -> int:
    usage = delegate.read_colab_usage()
    ok, why = colab_available(usage=usage)
    print(f"Colab LLM（Plan B-2）：{'✓ ' + why if ok else '✗ ' + why}")
    if usage:
        print(f"  餘額：{usage['balance']:.2f} CU｜速率：{usage['rate_per_hr']:.2f}/hr｜進行中：{usage['active']}")
        if surplus := delegate.colab_surplus(usage):
            print(f"  💡 {surplus}")
    has_key = _read_gemini_api_key() is not None
    spend = gemini_api_spend_summary()
    budget_aud, max_daily = _budget_limits()
    print(f"官方 Gemini API（$10 USD / ~15.07 AUD 月度 Credit，預設 {DEFAULT_GEMINI_API_MODEL}）："
          + (f"✓ 已設定（本月估算已用 {spend['month_aud']:.2f}/{budget_aud:.2f} AUD，今日 {spend['day_calls']}/{max_daily} 次）"
             if has_key else "— 未設定（可選，放去 ~/.wongchoi_gemini_api.env）"))
    return 0


def cmd_models() -> int:
    print("Colab Plan B-2 模型級別：")
    for tier, spec in COLAB_MODELS.items():
        fb = f" [503→{spec['fallback']}]" if spec.get("fallback") else ""
        print(f"  {tier:<9} GPU={spec['gpu']:<4} ~{spec['cu_per_hr']:.1f} CU/hr  {spec['repo']} ({spec['filename']}){fb}")
        print(f"            用途：{spec['use']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("models")
    resolve = sub.add_parser("resolve")
    resolve.add_argument("tier", choices=COLAB_MODELS)
    args = ap.parse_args(argv)
    if args.cmd == "resolve":
        try:
            print(json.dumps(resolve_on_colab(args.tier), ensure_ascii=False))
            return 0
        except Exception as exc:
            print(f"無法解析模型：{exc}", file=sys.stderr)
            return 1
    return cmd_status() if args.cmd == "status" else cmd_models()


if __name__ == "__main__":
    sys.exit(main())
