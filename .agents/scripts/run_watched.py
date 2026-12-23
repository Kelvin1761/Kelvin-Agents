#!/usr/bin/env python3
"""背景長工作嘅看門狗：冇輸入可以等、冇動靜就停並報錯（Kelvin 2026-12-23，K119）。

用法：python3 .agents/scripts/run_watched.py [--stall-min 5] [--expect <輸出檔>] -- <指令…>
- stdin 永遠係 /dev/null，指令唔會靜靜等輸入。
- 連續 N 分鐘冇新輸出，兼且成組程序冇用過 CPU → 停咗佢（只停自己開嘅程序組），退出碼 124。
- 指令報成功但 --expect 嘅檔冇更新過或者係空 → 退出碼 3。
純粹等時間／等雲端嘅工作本身冇 CPU，請加大 --stall-min。
"""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import tempfile
import time


def group_cpu(pgid: int) -> tuple:
    """程序組內每個程序嘅 (pid, CPU 時間)；有任何變化 = 有動靜。"""
    out = subprocess.run(["ps", "-axo", "pgid=,pid=,time="], capture_output=True, encoding="utf-8", errors="replace").stdout
    return tuple(sorted(tuple(f[1:]) for f in map(str.split, out.splitlines()) if len(f) == 3 and f[0] == str(pgid)))


def stop(proc: subprocess.Popen) -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(10)
            return
        except subprocess.TimeoutExpired:
            continue


def run(cmd: list, stall: float, expect: list, poll: float = 5.0) -> int:
    started = time.time()
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        sent, seen, last = 0, None, time.monotonic()
        try:
            while True:
                code = proc.poll()
                data = os.pread(log.fileno(), os.fstat(log.fileno()).st_size - sent, sent)
                if data:
                    sys.stdout.buffer.write(data)
                    sys.stdout.buffer.flush()
                    sent += len(data)
                if code is not None:
                    break
                now = group_cpu(proc.pid)
                if data or now != seen:
                    seen, last = now, time.monotonic()
                elif time.monotonic() - last >= stall:
                    stop(proc)
                    print(f"\n❌ 卡住：{stall / 60:g} 分鐘冇輸出亦冇用 CPU，已停止", flush=True)
                    return 124
                time.sleep(poll)
        except BaseException:
            stop(proc)
            raise
    if code == 0:
        bad = [p for p in expect if not os.path.exists(p) or not os.path.getsize(p) or os.path.getmtime(p) < started - 1]
        if bad:
            print(f"❌ 指令報成功，但輸出冇更新：{'、'.join(bad)}", flush=True)
            return 3
    return code if code >= 0 else 128 - code


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stall-min", type=float, default=5)
    ap.add_argument("--expect", action="append", default=[])
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    a = ap.parse_args()
    cmd = a.cmd[1:] if a.cmd[:1] == ["--"] else a.cmd
    if not cmd or a.stall_min <= 0:
        ap.error("要有指令，而且 --stall-min 要大過 0")
    return run(cmd, a.stall_min * 60, a.expect)


if __name__ == "__main__":
    sys.exit(main())
