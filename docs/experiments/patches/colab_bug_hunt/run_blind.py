#!/usr/bin/env python3
"""Run inside Colab. Inputs: /content/cases.jsonl and /content/config.json."""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

SCHEMA = {"type": "object", "properties": {"why": {"type": "string"}, "has_bug": {"type": "boolean"},
    **{key: {"type": "string"} for key in ("category", "line_quote", "repro_test_idea")}},
    "required": ["why", "has_bug", "category", "line_quote", "repro_test_idea"]}

def worker():
    config = json.loads(Path('/content/config.json').read_text(encoding='utf-8'))
    output = Path('/content/results.jsonl')
    from huggingface_hub import hf_hub_download
    try:
        from llama_cpp import Llama
    except ImportError:
        env = dict(os.environ, CMAKE_ARGS='-DGGML_CUDA=on', FORCE_CMAKE='1')
        subprocess.check_call([sys.executable, '-m', 'pip', 'install', '--no-cache-dir', 'llama-cpp-python'], env=env)
        from llama_cpp import Llama
    model_file = hf_hub_download(config['repo'], config['filename'])
    model = Llama(model_path=model_file, n_ctx=int(config.get('n_ctx', 8192)),
                  n_gpu_layers=-1, verbose=False)
    with Path('/content/cases.jsonl').open(encoding='utf-8') as cases, output.open('a', encoding='utf-8') as out:
        for line in cases:
            case = json.loads(line)
            t = time.monotonic()
            prompt = ('Review the Python snippet for a concrete defect. Return JSON. First reason in why, then has_bug, '
                      'category, line_quote, repro_test_idea. quote exact code, not line numbers. '
                      'Use categories empty_output, hardcoded_date, timezone, future_data, path, stuck_state, unit_denominator, or other. '
                      'If unsure report no bug.\n\n' + case['snippet'])
            try:
                raw = model.create_chat_completion(messages=[{'role': 'user', 'content': prompt}],
                    temperature=0, max_tokens=900,
                    response_format={'type': 'json_object', 'schema': SCHEMA})['choices'][0]['message']['content']
                row = {'id': case['id'], 'seconds': time.monotonic()-t, 'response': json.loads(raw)}
            except Exception as exc:
                row = {'id': case['id'], 'seconds': time.monotonic()-t, 'error': type(exc).__name__}
            out.write(json.dumps(row, ensure_ascii=False) + '\n')
            out.flush()
            os.fsync(out.fileno())

def supervise(command, deadline_seconds):
    """Keep the watchdog outside the native inference process and its children."""
    child = subprocess.Popen(command, start_new_session=True)
    try:
        return child.wait(timeout=deadline_seconds), False
    except subprocess.TimeoutExpired:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass  # The process exited between wait() and killpg().
        child.wait()
        return 0, True


def main():
    if sys.argv[1:] == ['--worker']:
        worker()
        return
    config = json.loads(Path('/content/config.json').read_text(encoding='utf-8'))
    outer = int(config.get('outer_timeout_seconds', 3600))
    deadline = int(config.get('deadline_seconds', outer - 600))
    if deadline <= 0 or deadline > outer - 600:
        raise ValueError('deadline_seconds must be positive and at least 600 seconds before outer_timeout_seconds')
    Path('/content/results.jsonl').write_text('', encoding='utf-8')
    started = time.monotonic()
    code, partial = supervise([sys.executable, __file__, '--worker'], deadline)
    if partial:
        # A kill can interrupt a JSONL write. Preserve only complete lines.
        with Path('/content/results.jsonl').open('rb+') as out:
            data = out.read()
            out.truncate(data.rfind(b'\n') + 1)
    print('status:', 'partial (internal deadline)' if partial else 'completed' if code == 0 else 'failed', flush=True)
    print('Elapsed seconds:', round(time.monotonic() - started, 1), flush=True)
    if code:
        raise SystemExit(code)

if __name__ == '__main__':
    main()
