"""Dashboard 發佈鎖：同一把 flock 由讀 live 包到上傳完。

持鎖程序將鎖 fd 號碼寫入 HELD_ENV；要喺交易入面行嘅子程序一定要用
``pass_fds=inherited_fds()`` 繼承同一個 open file description。子程序唔信任何
標記：fd 要指住同一個鎖檔，而且對佢 flock(LOCK_NB) 成功，先當已經持鎖；
否則即刻拋錯（唔會另開一把鎖自己等自己）。
永遠唔 LOCK_UN —— 只 close 自己嗰份引用。咁父程序死咗，鎖照由仲生存、
繼承咗 fd 嘅子程序（例如 wrangler）持有，佢哋全部退出先會放。
HELD_ENV 係內部用，唔好喺排程設定入面設。
"""
from __future__ import annotations

import contextlib
import fcntl
import functools
import os
from pathlib import Path
import subprocess
import sys
import time

HELD_ENV = "_WC_DASHBOARD_PUBLICATION_LOCK_HELD"


def _lock_path() -> Path:
    # 同其他 runtime 狀態用同一個 control root；鎖檔名唔改，舊程序照同步到。
    override = os.environ.get("WC_DASHBOARD_PUBLICATION_LOCK_PATH")
    if override:
        return Path(override)
    repo_root = str(Path(__file__).resolve().parents[3])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    from wongchoi_paths import control_state_root
    return control_state_root() / "dashboard-publication.lock"


def inherited_fds() -> tuple[int, ...]:
    """持鎖時畀 subprocess 用嘅 pass_fds；冇持鎖就係 ()。"""
    held = os.environ.get(HELD_ENV)
    return (int(held),) if held else ()


def _verify_inherited(held: str) -> None:
    try:
        fd = int(held)
        same_file = os.path.samestat(os.fstat(fd), os.stat(_lock_path()))
    except (ValueError, OSError):
        same_file = False
    if not same_file:
        raise RuntimeError(f"{HELD_ENV}={held!r} 唔係繼承落嚟嘅發佈鎖 fd；"
                           "caller 要用 pass_fds=inherited_fds() 開子程序")
    try:
        # 同一個 description 再鎖一次必定成功；唔係同一個而有人持鎖就會撞板。
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise RuntimeError("發佈鎖 fd 唔係由持鎖程序繼承（鎖喺第二個程序手上）") from None


@contextlib.contextmanager
def publication_lock():
    held = os.environ.get(HELD_ENV)
    if held:
        _verify_inherited(held)
        yield
        return
    path = _lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    timeout = float(os.environ.get("WC_DASHBOARD_PUBLICATION_LOCK_TIMEOUT", "3600"))
    deadline = time.monotonic() + max(0, timeout)
    with path.open("a") as handle:
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"dashboard publication lock busy: {path}")
                time.sleep(0.25)
        os.environ[HELD_ENV] = str(handle.fileno())
        try:
            yield
        finally:
            os.environ.pop(HELD_ENV, None)
    # 離開 with 只係 close（唔 LOCK_UN）：仲有子程序揸住同一個 fd 就繼續鎖住。


def serialized_publication(function):
    @functools.wraps(function)
    def wrapped(*args, **kwargs):
        with publication_lock():
            return function(*args, **kwargs)
    return wrapped


def main(argv=None):
    command = list(sys.argv[1:] if argv is None else argv)
    try:
        if command == ["--verify"]:      # deploy.sh 用：確認自己真係喺鎖入面
            with publication_lock():
                return 0
        if command[:1] == ["--"]:
            command.pop(0)
        if not command:
            raise SystemExit("usage: dashboard_publish_lock.py [--verify | -- command [args]]")
        with publication_lock():
            result = subprocess.run(command, check=False, pass_fds=inherited_fds())
    except RuntimeError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
    return result.returncode if result.returncode >= 0 else 128 - result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
