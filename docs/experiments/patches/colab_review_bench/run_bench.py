#!/usr/bin/env python3
"""Standalone Colab runner. Configure with environment variables, no repo imports."""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

def install(module, package, extra=()):
    try: __import__(module)
    except ImportError: subprocess.check_call([sys.executable, '-m', 'pip', 'install', '-q', package, *extra])

def main():
    started = time.monotonic()
    install('huggingface_hub', 'huggingface_hub')
    try: import llama_cpp  # noqa: F401
    except ImportError:
        env = dict(os.environ, CMAKE_ARGS='-DGGML_CUDA=on', FORCE_CMAKE='1')
        subprocess.check_call([sys.executable, '-m', 'pip', 'install', '--no-cache-dir', 'llama-cpp-python'], env=env)
    from huggingface_hub import hf_hub_download
    from llama_cpp import Llama
    with open('/content/bench_config.json', encoding='utf-8') as f: config = json.load(f)
    repo, filename = config['model_repo'], config['model_file']
    path = hf_hub_download(repo_id=repo, filename=filename, cache_dir='/tmp/hf_cache')
    llm = Llama(model_path=path, n_ctx=int(config.get('context', 16384)), n_gpu_layers=-1, flash_attn=True, type_k=8, type_v=8, verbose=False)
    print('model loaded', flush=True)
    pack = Path(os.environ.get('BENCH_PACK', '/content/pack.jsonl'))
    output = Path(os.environ.get('BENCH_OUTPUT', '/content/results.jsonl'))
    deadline = float(config.get('seconds', 3000))
    with pack.open(encoding='utf-8') as src, output.open('a', encoding='utf-8', buffering=1) as dst:
        done = sum(1 for _ in output.open(encoding='utf-8')) if output.exists() else 0
        for i, line in enumerate(src):
            if i < done: continue
            print('case', i, flush=True)
            if time.monotonic() - started >= deadline: break
            row = json.loads(line); t = time.monotonic()
            prompt = row['prompt'] + '\n\n--- FILE: review.json ---\n' + row['review']
            record = {'domain': row['domain'], 'date': row['date'], 'model_repo': repo, 'model_file': filename}
            def expired(signum, frame):
                raise TimeoutError('benchmark deadline reached')
            remaining = max(1, int(deadline - (time.monotonic() - started)))
            signal.signal(signal.SIGALRM, expired); signal.alarm(remaining)
            try:
                res = llm.create_chat_completion(messages=[{'role': 'system', 'content': '你係 Wong Choi 唯讀分析員，嚴格按要求輸出，只引用提供嘅數據，永遠唔好編造數字。'}, {'role': 'user', 'content': prompt}], temperature=0, max_tokens=3000, response_format={'type': 'json_object'})
                record['text'] = res['choices'][0]['message']['content']
            except Exception as e:
                record['error'] = str(e)
            finally:
                signal.alarm(0)
            record['seconds'] = round(time.monotonic() - t, 3)
            dst.write(json.dumps(record, ensure_ascii=False) + '\n'); dst.flush(); os.fsync(dst.fileno())
def supervise():
    """原生推理死機唔好拖冧 kernel：子程序跑，死咗就記一行錯誤再由下一份繼續。"""
    out = Path(os.environ.get('BENCH_OUTPUT', '/content/results.jsonl'))
    for _ in range(4):
        r = subprocess.run([sys.executable, '-u', __file__], env=dict(os.environ, BENCH_WORKER='1'), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
        print(r.stdout[-2500:], 'worker rc', r.returncode, flush=True)
        if r.returncode == 0 or 'model loaded' not in r.stdout: return
        with out.open('a', encoding='utf-8') as f: f.write(json.dumps({'error': f'worker rc {r.returncode}'}) + '\n')

if __name__ == '__main__':
    if os.environ.get('BENCH_WORKER'): main()
    else: supervise()
