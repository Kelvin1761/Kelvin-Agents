"""Synthetic CPU and GPU smoke tests for Google Colab."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

FIXTURE = {"races": 4, "missing_sectionals": 2}
# Minimum free VRAM in MiB, including headroom beyond Q4 weights.
GPU_MODELS = {
    "T4": (10 * 1024, "qwen3.5:9b-q4_K_M"),
    "L4": (20 * 1024, "qwen3.8:27b-q4_K_M"),
}
OLLAMA_URL = "https://ollama.com/download/ollama-linux-amd64.tar.zst"
API_URL = "http://127.0.0.1:11435/api/"
LOCAL_OPENER = build_opener(ProxyHandler({}))


def ollama_api(endpoint, payload=None, timeout=10):
    body = None if payload is None else json.dumps(payload).encode()
    request = Request(API_URL + endpoint, data=body, headers={"Content-Type": "application/json"})
    with LOCAL_OPENER.open(request, timeout=timeout) as response:
        return json.load(response)


def wait_for_server(server, log):
    deadline = time.monotonic() + 45
    while server.poll() is None and time.monotonic() < deadline:
        try:
            ollama_api("version", timeout=2)
            return
        except (URLError, TimeoutError):
            time.sleep(0.5)
    raise RuntimeError(f"Ollama failed to start: {log.read_text(errors='replace')[-2000:]}")


def load_and_generate(model):
    options = {"num_ctx": 2048, "num_predict": 128, "temperature": 0}
    print(f"Loading {model} into GPU memory", flush=True)
    ollama_api("generate", {"model": model, "options": options, "stream": False}, timeout=180)
    loaded = next(
        (entry for entry in ollama_api("ps")["models"] if entry["name"] == model),
        None,
    )
    if not loaded or not 0 < loaded["size"] == loaded["size_vram"]:
        raise RuntimeError("Model did not fit fully on the assigned GPU")
    print(f"Verified GPU model {model}: {loaded['size_vram'] / 2**30:.1f} GiB", flush=True)
    response = ollama_api(
        "chat",
        {
            "model": model,
            "messages": [{
                "role": "user",
                "content": (
                    f"用港式繁中寫一句資料質素摘要。只用以下數字：{json.dumps(FIXTURE)}。"
                    '只回傳 JSON，保留兩個原有整數欄位，另加 "summary" 字串。'
                ),
            }],
            "format": "json",
            "think": False,
            "stream": False,
            "keep_alive": 0,
            "options": options,
        },
        timeout=75,
    )
    result = json.loads(response["message"]["content"])
    if not isinstance(result, dict):
        raise ValueError("Expected a JSON object")
    for key, expected in FIXTURE.items():
        if type(result.get(key)) is not int or result[key] != expected:
            raise ValueError(f"Unexpected model output for {key}")
    summary = result.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("Expected a non-empty summary")
    print(json.dumps({"status": "passed", "model": model, "result": result}, ensure_ascii=False))


def install_ollama(scratch):
    from zstandard import ZstdDecompressor

    archive = scratch / "ollama.tar.zst"
    subprocess.run(
        ["curl", "-fsSL", "--max-time", "180", "-o", str(archive), OLLAMA_URL],
        check=True,
    )
    with archive.open("rb") as compressed, ZstdDecompressor().stream_reader(compressed) as unpacked:
        with tarfile.open(fileobj=unpacked, mode="r|") as bundle:
            bundle.extractall(scratch, filter="data")
    archive.unlink()
    return str(scratch / "bin" / "ollama")


def qwen_smoke(gpu):
    if not Path("/content").is_dir():
        raise RuntimeError("Run the GPU smoke test on Colab")
    minimum_mib, model = GPU_MODELS[gpu]
    line = subprocess.check_output(
        ["nvidia-smi", "-i", "0", "--query-gpu=name,memory.free", "--format=csv,noheader,nounits"],
        text=True,
        timeout=10,
    )
    name, free_mib = line.strip().rsplit(",", 1)
    if gpu not in name.split() or int(free_mib) < minimum_mib:
        raise RuntimeError(f"Expected {gpu} with at least {minimum_mib} MiB free, got {line.strip()}")
    print(f"Assigned {name} with {free_mib.strip()} MiB free. Using {model}", flush=True)

    with tempfile.TemporaryDirectory(prefix="wc-colab-", dir="/content") as folder:
        scratch = Path(folder)
        ollama = install_ollama(scratch)
        env = dict(
            os.environ,
            OLLAMA_HOST="127.0.0.1:11435",
            OLLAMA_MODELS=str(scratch / "models"),
            OLLAMA_NO_CLOUD="1",
            OLLAMA_NUM_PARALLEL="1",
        )
        log = scratch / "ollama.log"
        with log.open("w") as stream, subprocess.Popen(
            [ollama, "serve"], env=env, stdout=stream, stderr=subprocess.STDOUT
        ) as server:
            try:
                wait_for_server(server, log)
                print(f"Downloading {model} inside Colab", flush=True)
                subprocess.run([ollama, "pull", model], env=env, check=True, timeout=420)
                load_and_generate(model)
            except (URLError, TimeoutError, RuntimeError):
                print(log.read_text(errors="replace")[-4000:], file=sys.stderr, flush=True)
                raise
            finally:
                if server.poll() is None:
                    server.terminate()
                    try:
                        server.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        server.kill()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gpu", choices=GPU_MODELS, nargs="?")
    gpu = parser.parse_args().gpu
    if gpu:
        qwen_smoke(gpu)
    else:
        print(json.dumps({"status": "Wong Choi Colab CPU smoke passed", **FIXTURE}))


if __name__ == "__main__":
    main()
