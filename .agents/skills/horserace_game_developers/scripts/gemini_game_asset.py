#!/usr/bin/env python3
"""HK 賽馬遊戲 ＋ Dashboard 視覺／創意輔助工具（待命安裝，需要時先手動呼叫）。

整合 Google AI Pro 三項創意資源：
  1. `flow-prompt`：生成 Google Flow / Flow Music（1,000 credits/月，網頁零 API 扣數）專用提示詞。
  2. `canvas-prompt`：生成 Gemini 網頁版（1M Context ＋ Canvas）UI 原型提示詞。
  3. `generate-image`：經官方 Gemini API（`gemini-3-pro-image` / `gemini-nano-banana-2.1`）生圖並寫入 PNG；
     共用 `colab_llm` 嘅 AUD $12/月硬上限＋每日次數上限，並支援 `--dry-run`。

用法：
  python3 gemini_game_asset.py flow-prompt --kind concept --desc "Happy Valley night racecourse"
  python3 gemini_game_asset.py canvas-prompt --target dashboard --desc "Race card value chip polish"
  python3 gemini_game_asset.py generate-image --prompt "..." --out assets/out.png --dry-run
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS_ROOT = HERE.parents[2] / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

import colab_llm  # noqa: E402

ALLOWED_IMAGE_MODELS = ("gemini-3-pro-image", "gemini-nano-banana-2.1")
DEFAULT_IMAGE_MODEL = "gemini-3-pro-image"
EST_IMAGE_AUD = 0.08

FLOW_TEMPLATES = {
    "concept": (
        "Cinematic Hong Kong horse racing scene — {desc}. "
        "Style: crisp floodlit turf, Sha Tin / Happy Valley skyline, retro-futuristic HK neon highlights "
        "(cyan #00FFFF, magenta #FF00FF, neon green #39FF14, amber #FFBF00), dynamic motion, no text watermark."
    ),
    "silk": (
        "Top-down seamless tileable fabric texture of Hong Kong jockey racing silks — {desc}. "
        "Flat studio lighting, crisp geometric pattern, clean 1024x1024 PBR albedo ready for Three.js/Blender."
    ),
    "skybox": (
        "360 equirectangular environment skybox of Hong Kong racecourse — {desc}. "
        "Balanced exposure, dramatic dusk/night floodlight glow over Victoria Harbour mountains, seamless horizon."
    ),
    "sfx": (
        "Clean isolated sound effect for Hong Kong horse racing arcade game — {desc}. "
        "No background music, punchy transient, broadcast-ready stereo WAV."
    ),
    "bgm": (
        "Energetic Cantonese retro-arcade synthwave race-day soundtrack — {desc}. "
        "128 BPM, driving bassline, triumphant brass/synth build-up for final 200m home straight, seamless loop."
    ),
    "trailer": (
        "10-second high-energy cinematic teaser of 14 thoroughbreds rounding the Happy Valley bend under night floodlights — {desc}. "
        "Tracking rail camera, turf spray, neon telemetry atmosphere."
    ),
}

CANVAS_TEMPLATES = {
    "dashboard": (
        "Open Gemini Web (gemini.google.com, Gemini 4 Neon + Canvas mode) and paste with your component code:\n\n"
        "You are polishing the Wong Choi Horse Racing / Sports Telemetry Dashboard UI ({desc}).\n"
        "Constraints:\n"
        "- Sportsbook/telemetry aesthetic (high-contrast slate/obsidian or warm newsprint, NO generic purple AI gradients or marketing bento clichés).\n"
        "- Use `font-variant-numeric: tabular-nums` and right-aligned columns for all odds, percentages, margins, and ROI.\n"
        "- Enforce 1 concept = 1 unified chip (breakdown in tooltip) and ≥44px mobile tap targets.\n"
        "- Return a self-contained interactive HTML/React Canvas prototype we can visually test before porting back."
    ),
    "game-ui": (
        "Open Gemini Web (gemini.google.com, Gemini 4 Neon + Canvas mode) and paste:\n\n"
        "Prototype an arcade HUD & betting slip overlay for '旺財街機' Hong Kong Horse Racing ({desc}).\n"
        "Style: Retro-futuristic HK neon palette (#00FFFF cyan, #FF00FF magenta, #39FF14 green, #FFBF00 amber) on dark slate.\n"
        "- Top bar: Race # / Track (Sha Tin / Happy Valley) / Distance / Live countdown.\n"
        "- LiveRankingPanel: compact horse rows with 8x8 jockey silk swatch, barrier, speed bar, tabular odds.\n"
        "- Keep overlays crisp and ≥44px touch-friendly; output interactive HTML/React Canvas."
    ),
}


def build_flow_prompt(kind: str, desc: str) -> str:
    tmpl = FLOW_TEMPLATES[kind]
    return tmpl.format(desc=(desc or "Sha Tin & Happy Valley turf").strip())


def build_canvas_prompt(target: str, desc: str) -> str:
    tmpl = CANVAS_TEMPLATES[target]
    return tmpl.format(desc=(desc or "layout & visual polish").strip())


def _extract_image_bytes(payload: dict) -> tuple[bytes | None, str]:
    for cand in payload.get("candidates") or []:
        parts = ((cand.get("content") or {}).get("parts") or [])
        for part in parts:
            inline = part.get("inlineData") or part.get("inline_data")
            if isinstance(inline, dict) and inline.get("data"):
                try:
                    return base64.b64decode(inline["data"]), str(inline.get("mimeType") or "image/png")
                except (ValueError, TypeError) as exc:
                    return None, f"Base64 解碼失敗：{exc}"
    return None, "Gemini 圖像 API 冇回傳 inlineData 圖片"


def generate_image(
    prompt: str,
    out_path: Path | str,
    *,
    model: str = DEFAULT_IMAGE_MODEL,
    timeout: int = 180,
    dry_run: bool = False,
    env_path: Path | None = None,
    usage_path: Path | None = None,
    opener=None,
) -> tuple[Path | None, str]:
    """用官方 Gemini 圖像模型生成 PNG（強制遵守共用 AUD $12/月硬上限）。"""
    if model not in ALLOWED_IMAGE_MODELS:
        return None, f"唔支援嘅圖像模型：{model}（只可用 {ALLOWED_IMAGE_MODELS}）"
    dest = Path(out_path)
    budget_aud, max_daily = colab_llm._budget_limits()
    spend = colab_llm.gemini_api_spend_summary(path=usage_path)
    if dry_run:
        return dest, (
            f"DRY-RUN：model={model}, out={dest}, 本月估算 {spend['month_aud']:.2f}/{budget_aud:.2f} AUD, "
            f"今日 {spend['day_calls']}/{max_daily} 次"
        )
    if opener is None and os.environ.get("PYTEST_CURRENT_TEST"):
        raise RuntimeError("PYTEST_CURRENT_TEST 下禁止呼叫真實 Gemini 圖像 API，請用 --dry-run 或注入 opener")
    key = colab_llm._read_gemini_api_key(env_path)
    if not key:
        return None, "未設定 WONGCHOI_GEMINI_API_KEY / ~/.wongchoi_gemini_api.env"
    if spend["month_aud"] + EST_IMAGE_AUD > budget_aud or spend["day_calls"] >= max_daily:
        return None, (
            f"已達本機安全預算上限（本月 {spend['month_aud']:.2f}/{budget_aud:.2f} AUD；"
            f"今日 {spend['day_calls']}/{max_daily} 次），請改用 `flow-prompt` 貼去 Google Flow（1,000 免費 credits/月）"
        )

    body = json.dumps({
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"responseModalities": ["IMAGE"]},
    }).encode("utf-8")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        open_fn = opener or urllib.request.urlopen
        with open_fn(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        img_bytes, info = _extract_image_bytes(data)
        if not img_bytes:
            return None, info
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(img_bytes)
        usage_meta = data.get("usageMetadata") or {"promptTokenCount": 500, "candidatesTokenCount": 2000}
        colab_llm._record_gemini_api_usage(model, usage_meta, path=usage_path)
        return dest, ""
    except urllib.error.HTTPError as exc:
        msg = str(exc.reason or "")
        try:
            err_body = json.loads(exc.read().decode("utf-8", "replace"))
            msg = str((err_body.get("error") or {}).get("message") or msg)
        except Exception:  # noqa: BLE001
            pass
        return None, f"HTTP {exc.code}: {msg.replace(key, '[REDACTED]')}"[:300]
    except (urllib.error.URLError, OSError, ValueError, KeyError) as exc:
        return None, f"{type(exc).__name__}: {str(exc).replace(key, '[REDACTED]')}"[:300]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    fp = sub.add_parser("flow-prompt", help="生成 Google Flow / Flow Music（1,000 credits/月）提示詞")
    fp.add_argument("--kind", choices=sorted(FLOW_TEMPLATES), required=True)
    fp.add_argument("--desc", required=True)

    cp = sub.add_parser("canvas-prompt", help="生成 Gemini 網頁版 Canvas UI 原型提示詞")
    cp.add_argument("--target", choices=sorted(CANVAS_TEMPLATES), required=True)
    cp.add_argument("--desc", required=True)

    gi = sub.add_parser("generate-image", help="經官方 Gemini API 生成遊戲／UI PNG 素材")
    gi.add_argument("--prompt", required=True)
    gi.add_argument("--out", required=True)
    gi.add_argument("--model", choices=ALLOWED_IMAGE_MODELS, default=DEFAULT_IMAGE_MODEL)
    gi.add_argument("--dry-run", action="store_true")
    gi.add_argument("--timeout", type=int, default=180)

    args = ap.parse_args(argv)
    if args.cmd == "flow-prompt":
        print(build_flow_prompt(args.kind, args.desc))
        return 0
    if args.cmd == "canvas-prompt":
        print(build_canvas_prompt(args.target, args.desc))
        return 0

    dest, msg = generate_image(
        args.prompt,
        args.out,
        model=args.model,
        timeout=args.timeout,
        dry_run=args.dry_run,
    )
    if args.dry_run:
        print(msg)
        return 0
    if not dest:
        print(f"⛔ 生成失敗：{msg}", file=sys.stderr)
        return 1
    print(f"✅ 已寫入圖像：{dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
