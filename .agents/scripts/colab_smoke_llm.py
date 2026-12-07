#!/usr/bin/env python3
"""Run a synthetic, structured extraction smoke test on a disposable Colab VM."""
import argparse
import json
import os
from pathlib import Path
import tempfile
import time

import codex_delegate as delegate
import colab_job
import colab_llm

# All names and incidents below are fictional.
SAMPLES = [
    {"text": f"Stewards report: runner Horse {i} was checked at the {i * 100} metre mark.",
     "answer": {"subject": f"Horse {i}", "status": "checked"}} for i in range(1, 11)
] + [
    {"text": f"NBA injury news: Player {i} is ruled out with a sprained ankle.",
     "answer": {"subject": f"Player {i}", "status": "out"}} for i in range(1, 6)
] + [
    {"text": f"請用港式中文填寫狀態：虛構球員{i}因傷缺陣。", "answer": {"subject": f"虛構球員{i}", "status": "缺陣"}} for i in range(1, 4)
]
SCHEMA = {"type": "object", "properties": {"subject": {"type": "string"}, "status": {"type": "string"}},
          "required": ["subject", "status"], "additionalProperties": False}


def remote_script(tier, samples):
    spec = colab_llm.COLAB_MODELS[tier]
    return '''import json, time
from huggingface_hub import list_repo_files, hf_hub_download
spec = %s
samples = %s
schema = %s
files = list_repo_files(spec['repo'])
started = time.monotonic()
if spec['engine'] == 'vllm':
    if 'config.json' not in files or not any(f.endswith('.safetensors') for f in files):
        raise RuntimeError('repo missing config or safetensors')
    from vllm import LLM, SamplingParams
    from vllm.sampling_params import StructuredOutputsParams
    model = LLM(model=spec['repo'], max_model_len=4096)
    params = SamplingParams(temperature=0, max_tokens=128, structured_outputs=StructuredOutputsParams(json=schema))
    def infer(text):
        return model.chat([{'role':'user','content':text}], sampling_params=params)[0].outputs[0].text
else:
    import torch
    small_gpu = torch.cuda.is_available() and torch.cuda.get_device_properties(0).total_memory < 20 * 1024**3
    quant = 'q2_k.gguf' if small_gpu and spec['repo'] == %s else 'q4_k_m.gguf'
    matches = [f for f in files if f.lower().endswith(quant) and not any(x in f.lower() for x in ('mmproj','mtp','dflash'))]
    if len(matches) != 1:
        raise RuntimeError('expected one ' + quant + ' GGUF, found: ' + repr(matches))
    import os, subprocess, sys
    env = dict(os.environ, CMAKE_ARGS='-DGGML_CUDA=on', FORCE_CMAKE='1')
    subprocess.check_call([sys.executable, '-m', 'pip', 'install', '--no-cache-dir', 'llama-cpp-python'], env=env)
    from llama_cpp import Llama
    model = Llama(model_path=hf_hub_download(spec['repo'], matches[0]), n_ctx=4096, n_gpu_layers=-1, verbose=False)
    def infer(text):
        return model.create_chat_completion(messages=[{'role':'user','content':text}], temperature=0, max_tokens=128, response_format={'type':'json_object','schema':schema})['choices'][0]['message']['content']
load_seconds = time.monotonic() - started
results = []
for sample in samples:
    t = time.monotonic()
    raw = infer('Extract subject and status as JSON. ' + sample['text'])
    results.append({'raw':raw, 'seconds':time.monotonic()-t, 'answer':sample['answer']})
with open('/content/smoke_result.json', 'w') as f:
    json.dump({'load_seconds':load_seconds,'results':results}, f, ensure_ascii=False)
''' % (repr(spec), repr(samples), repr(SCHEMA), repr(colab_llm.QWEN38_REPO))


def score(result):
    rows = result['results']
    valid = correct = 0
    for row in rows:
        try:
            parsed = json.loads(row['raw'])
            if not isinstance(parsed, dict) or set(parsed) != {'subject', 'status'} or not all(isinstance(v, str) for v in parsed.values()):
                continue
            valid += 1
            correct += sum(parsed[k] == v for k, v in row['answer'].items())
        except (ValueError, TypeError):
            continue
    return {'samples': len(rows), 'json_valid_rate': valid / len(rows) if rows else 0,
            'field_accuracy': correct / (2 * len(rows)) if rows else 0,
            'seconds_per_sample': sum(r['seconds'] for r in rows) / len(rows) if rows else 0,
            'load_seconds': result['load_seconds']}


def run(tier, samples=18, dry_run=False, runner=None):
    if not 1 <= samples <= len(SAMPLES):
        raise ValueError('samples 必須介乎 1 至 18')
    if runner is None and os.environ.get('PYTEST_CURRENT_TEST') and not dry_run:
        raise RuntimeError('測試不得開真 Colab')
    if not dry_run and runner is None:
        ok, reason = colab_llm.colab_available()
        if not ok:
            raise RuntimeError(reason)
    before = delegate.read_colab_usage(runner=runner) if not dry_run else None
    with tempfile.TemporaryDirectory(prefix='smoke-llm-') as tmp:
        script = Path(tmp) / 'smoke.py'
        output = Path(tmp) / 'result.json'
        script.write_text(remote_script(tier, SAMPLES[:samples]), encoding='utf-8')
        spec = colab_llm.COLAB_MODELS[tier]
        packages = ['huggingface_hub', 'vllm'] if spec['engine'] == 'vllm' else ['huggingface_hub']
        args = argparse.Namespace(script=str(script), input=[], input_dir=[], repo_bundle=[], allow_dirty=False,
            workdir='/content/repo', holdout_after='2024-07-31', allow_post_holdout=False,
            output=[f'/content/smoke_result.json:{output}'], gpu=spec['gpu'], timeout=7200,
            title=f'synthetic LLM smoke {tier}', pip=packages, dry_run=dry_run)
        args.gpu_fallbacks = {'qwen4': ['G4'], 'qwen38': ['A100', 'T4'], 'gemma4': ['A100', 'T4']}[tier]
        rc = colab_job.run_job(args, runner=runner)
        if dry_run or rc:
            return rc
        result = json.loads(output.read_text(encoding='utf-8'))
    after = delegate.read_colab_usage(runner=runner)
    record = {'ts': time.time(), 'tier': tier, 'cu_before': before, 'cu_after': after, **score(result)}
    ledger = delegate.control_root() / 'colab_llm_smoke.jsonl'
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open('a', encoding='utf-8') as f:
        f.write(json.dumps(record, ensure_ascii=False) + '\n')
    print(json.dumps(record, ensure_ascii=False))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    cmd = sub.add_parser('run')
    cmd.add_argument('--tier', required=True, choices=['qwen4', 'qwen38', 'gemma4'])
    cmd.add_argument('--samples', type=int, default=18)
    cmd.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    try:
        return run(args.tier, args.samples, args.dry_run)
    except (ValueError, RuntimeError, OSError) as exc:
        print(f'⛔ {exc}')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
