---
name: colab-operator
description: Operate Google Colab environments via the `colab` CLI. Use when asked to create or manage GPU/TPU sessions, run Python/shell on a remote Colab VM, sync files, automate environment setup (packages, auth, Drive), export session history, or offload heavy backtests, ablations, Blender renders, and Plan B-2 open-weight LLM jobs to conserve local Mac RAM/disk and save Claude/Codex/Gemini AI credits.
---

# Skill: Colab Session Operator

Operate Google Colab environments via the `colab` CLI: provision GPU/TPU sessions, run Python or shell on the VM, sync files, and capture work as notebooks.

## Installation

If the user does not already have the `colab` tool installed, it can be acquired
by running `uv tool install google-colab-cli` or `pip install google-colab-cli`.

## When to activate
- Creating or managing TPU/GPU sessions.
- Running Python or shell on a remote Colab VM.
- Syncing files between local and remote.
- Automating environment setup (packages, auth, Drive).
- Exporting session history as a Jupyter notebook.
- Offloading heavy compute (backtests, ablations, ML training, Blender headless renders, Plan B-2 open-weight LLM inference) from the 8GB M1 Mac.

## Mental model (read this first)
- **A session == a live Jupyter kernel on a rented VM.** `colab new` allocates a billable VM; `colab stop` releases it. Sessions stay alive as long as the kernel is active, with the Colab backend automatically maintaining liveness.
- **Kernel state PERSISTS across `colab exec` / `colab repl` calls in the same session.** Each invocation reattaches to the *same* kernel (the kernel ID is cached in local state) and only closes the websocket on exit — it does **not** shut the kernel down. So imports, variables, and defined functions survive between separate `colab exec` commands. Build up state incrementally; don't re-import everything each call. (`colab stop` and `colab restart-kernel` are what actually reset it.)
- **Default working directory is `/content`.** Every `exec`/`repl`/`run` `cd`s there first; prefer absolute paths (`/content/...`) for file work. For `colab ls/rm/upload/download`, absolute `/content/...` paths work and the default `ls` path is `content` (VM root).
- **`colab` is fire-and-forget.** Each command authenticates, does one thing, and exits.

## Authentication (the #1 thing that blocks agents)
- The global flag is `--auth={adc,oauth2}` and the **default is `adc`** (Application Default Credentials). It must come *before* the subcommand: `colab --auth=adc new -s x`.
- **ADC setup** (most reliable for headless/agent use). The Colab backends need a specific scope set, so re-mint ADC with all four scopes:
  ```bash
  gcloud auth application-default login \
    --scopes=openid,\
  https://www.googleapis.com/auth/cloud-platform,\
  https://www.googleapis.com/auth/userinfo.email,\
  https://www.googleapis.com/auth/colaboratory
  ```
  Why all four: `userinfo.email` (session backend `colab.research.google.com`, else 401), `colaboratory` (Colab features/APIs), `openid`+`cloud-platform` (mandated by gcloud itself; it rejects scope lists missing `cloud-platform`).
- **oauth2 setup**: `colab --auth=oauth2 <anything>` triggers a browser consent flow on first use (token cached in the OS keyring via `keyring`). Requires a client config at `~/.colab-cli-oauth-config.json` (or `-c PATH`), falling back to the bundled config. The browser step means it usually needs a human; prefer ADC for agents.
- **Verify auth in one shot**: `colab sessions` (read-only, lists server assignments) or `colab whoami` (hidden debug command: prints the active email, scopes, audience, and expiry). When any call 401s or 403s, the cause is almost always missing credentials or scopes — `colab whoami` shows it instantly.
- **Do NOT confuse `colab auth` with CLI authentication.** `colab auth` injects *VM-side* GCP credentials into the running kernel (so notebook code can call BigQuery/GCS); it is orthogonal to how the CLI itself authenticates. Never suggest "run `colab auth`" to fix a CLI 401/403 — that's a scope/identity problem fixed via the `gcloud` command above.

## Workflow

### Provision
- `colab new -s <name>` (CPU). Add `--gpu T4` (預設；高級卡 L4／G4／A100 經常 503 要排隊，預設 T4；14B 4-bit 喺 T4 跑) or `--tpu v6e1` for accelerators. **Always pass `-s <name>`** — an omitted name is auto-generated as a random 6-hex string, which makes later commands ambiguous.
- Supported `--gpu`: `T4`, `L4`, `G4`, `H100`, `A100`. Supported `--tpu`: `v5e1`, `v6e1`.
- **Gotcha**: an unrecognized `--gpu` value silently falls back to **A100** (which then usually fails the next step). A `400` on `colab new` with an accelerator means no quota/entitlement for it on this account — fall back to `--gpu T4` or omit the flag for CPU.
- Accelerator availability is tier-gated; most accounts can only get CPU. Don't assume a GPU/TPU will allocate.

### Execute
- **Preferred**: `colab exec -s <name> -f <script.py>` runs a local script on the remote VM (read locally, sent to the kernel — no manual upload needed).
- **Piped code**: `echo "print(1)" | colab exec -s <name>` or `cat script.py | colab exec -s <name>`.
- **Notebooks**: `colab exec -s <name> -f nb.ipynb` runs each code cell and writes results to `<basename>_output.ipynb` next to the input. A `# @title Foo` first line labels the cell in progress output.
- **Plots/images**: PNG/JPEG outputs are intercepted. Use `--output-image <path>` on `exec`/`repl` to save to a known location (otherwise a temp path is printed). Inline terminal-image escapes are auto-suppressed when stdout isn't a TTY, so piped/captured output stays clean.
- **Shell**: run a one-shot shell command with `colab ssh -s <name> -- <cmd>`: it runs in `/content` and exits with the command's status. Output is byte-exact when stdout is piped or redirected; ssh allocates a PTY only when stdin and stdout are both terminals, so a shell tool that runs commands in a terminal should add `</dev/null` and redirect the output to a file (a pipe keeps `colab ssh`'s exit status only under `set -o pipefail`). One argument is a shell command line (quote it for pipes or globs: `colab ssh -s <name> -- 'nvidia-smi | head -5'`); several arguments are an exact argv, so pass untrusted values as separate arguments after `--` where the program accepts it (e.g. `colab ssh -s <name> -- ls -- "$f"`), never inside a shell line or a piped script. Pipe a multi-line script to `colab ssh -s <name> -- bash`. Use `colab exec` for Python code. When ssh can't work (no local `ssh` client, no `~/.ssh/id_ed25519` or `id_ecdsa` key and no `-i KEY`, a tool not on the minimal ssh environment's `PATH` such as `gcloud` or `node`, or the runtime's limited concurrent SSH connections in use, which the server answers with 429, e.g. while a person or an IDE is connected), fall back to `exec` with IPython's `!` prefix: `echo '!df -h /content' | colab exec -s <name>` (single quotes stop your local shell expanding `!`). Each `!` line runs in its own shell with no input (a command that prompts hangs), and IPython evaluates `{expr}` as Python even inside quotes and expands `$name` outside single quotes. Start a multi-line script with a `%%bash` line (not with `--env`, which prepends Python lines), use non-interactive flags such as `apt-get -y`, and never put untrusted text in a `%%bash` script or a `!` line (even via `{var}` or `$var`): pass it with `--env NAME=VALUE` and run `subprocess.run(["cmd", "--", os.environ["NAME"]])` from Python. For an interactive shell on the VM, a human runs `colab ssh -s <name>`.
- **Never run `colab repl`, `colab ssh` without `-- CMD`, `colab auth`, or `colab drivemount` interactively from an agent** — `repl`, `auth` and `drivemount` expect a TTY and will hang or fail, and bare `colab ssh` with no saved session creates a billable runtime; an interactive shell is for a human. `repl` accepts piped stdin and exits on EOF; `auth`/`drivemount` genuinely require a human at the terminal.

### Ephemeral one-shot jobs (`colab run`)
- `colab run [--gpu T4] [--tpu v6e1] [--keep] [-s NAME] script.py [args...]` = `new` + `exec` + `stop` in one command. It provisions a fresh VM, runs the script with `sys.argv` and `__name__ == "__main__"` set like native `python script.py args`, then tears the VM down (unless `--keep`).
- **Exit codes propagate**: an uncaught exception or `sys.exit(N)` in the script makes `colab run` exit non-zero (CPython semantics: `sys.exit()`/`sys.exit(0)` → 0, `sys.exit(N)` → N, `sys.exit("msg")` → 1).
- **Stream separation**: `colab run` writes its own `[colab] ...` chatter to **stderr** and the script's output to **stdout** — so `colab run job.py > out.txt` captures only the script's stdout. (`colab exec` streams the script's stdout/stderr live to your stdout/stderr.)
- Works as a shebang: `#!/usr/bin/env -S colab run --gpu T4` makes a `chmod +x`'d `.py` a self-contained "rent a GPU, run, clean up" script. After editing CLI behavior, reinstall before testing shebangs — they resolve `colab` via `$PATH`, not the editable install.
- A nonexistent script path exits non-zero **before** allocating a VM (no wasted compute).

### Automate
- `colab auth -s <name>` — VM-side GCP creds, needed before in-VM GCS/BigQuery calls (interactive; not agent-runnable).
- `colab drivemount -s <name> [PATH]` — mounts Drive at `/content/drive` by default (interactive; not agent-runnable).
- `colab install -s <name> pkg1 pkg2` — installs via `uv pip install --system`, falling back to `pip`. Also `colab install -s <name> -r requirements.txt`.

### Inspect & report
- `colab help` (or `colab help <cmd>`) lists/explains commands; the listing is alphabetical.
- `colab sessions` lists server-side assignments and auto-prunes stale local entries. Orphans with no local record show as `[?]`.
- `colab status [-s <name>]` shows hardware, IDLE/BUSY, and last execution.
- `colab log -s <name> [-n 20] [-t TYPE]` shows recent structured events; invaluable when a task fails.
- `colab log -s <name> -o summary.ipynb` exports the session as a notebook (also `.md`, `.txt`, `.jsonl` by suffix).
- `colab url -s <name>` prints a browser URL that attaches the Colab web UI to your existing CLI session instead of allocating a new VM (add `--open` to launch it).
- `colab usage` prints current compute-unit balance and burn rate.
- `colab skill` / `colab readme` print this skill and the README (handy for self-discovery).

## Safety
- **Always `colab stop -s <name>` when done** — idle VMs burn compute units. `colab run` (without `--keep`) self-cleans even if the script errors.
- Local state lives in `~/.config/colab-cli/sessions.json` (settings in `settings.json`, history in `history/*.jsonl`). Don't edit by hand.
- **Isolate parallel/agent runs** with the global `--config <path>` flag to point session state at a scratch file (e.g. `colab --config /tmp/agent.json new -s job`).

## Recovery
- "Session not found" / 404 / 401 on exec: the backend pruned the VM. `colab exec`/`repl` detect this and clean up local state automatically — run `colab sessions` and re-create with `colab new`.
- Execution timeout or wedged kernel: `colab restart-kernel -s <name>` (keeps the VM, resets the kernel), or `colab stop` then `colab new`.

---

## Wong Choi Colab Offload & Monthly CU Playbook

Kelvin's **Google AI Pro** plan includes **200 Compute Units (CU) / month** (`colab usage`). Local hardware is an **Apple M1 (8 GB RAM, ~23 GB free SSD)**, so Colab CLI is our primary compute offload worker to save both local memory/disk and Claude/Codex/Gemini AI credits.

### Colab 優先（Kelvin 2026-12-07）

- **唔設每日 CU 目標**：凡適合 Colab 嘅工作一律先用 Colab，用晒先輪到 AI 額度。
- **適合**：確定性運算（回測、walk-forward、消融、bootstrap、ML、大語料統計、Blender）＋批量 LLM 抽取／分類／篩選（輸出由 Python 核）。
- **唔適合**：要讀改 repo 嘅 agent 工作、獨立覆核、Kelvin 睇嘅文字。
- **資料規矩**：holdout、`~/.wongchoi_*` 鑰匙、帳密、資料根、`WongChoiControl` 唔准上 Colab；只上 dev／合成／公開資料。
- **執行方式**：用 `colab run` 一次性跑完即停機；GPU 冇位（A100／L4 503）就用 T4 或 CPU。

### Hardware & CU Rate Guide
> **T4 優先（2026-12-07）**：高級卡（L4／G4／A100）經常 503 要排隊，預設 T4；14B 4-bit 喺 T4 跑（Qwen2.5-14B Q4_K_M ~9 GB，T4 16 GB VRAM 可直接跑）。

| Tier | Command Flag | Approx. Rate | Best Wong Choi Workload |
|---|---|---|---|
| **CPU** | `colab run` (no `--gpu`) | ~0.08 CU/hr | Heavy Python backtests, walk-forward ablations, Monte Carlo simulations, >1 GB scratch processing |
| **T4 (16 GB，預設)** | `colab run --gpu T4` | ~1.5 CU/hr | Plan B-2 `Qwen2.5-7B-Instruct` (`fast`) 與 `Qwen2.5-14B-Instruct` 4-bit (`balanced`；14B 4-bit 喺 T4 跑)、每週總結、PyTorch/XGBoost/LightGBM GPU training、Blender EEVEE headless renders |
| **L4 (24 GB，高級卡易 503)** | `colab run --gpu L4` | ~1.7–4.8 CU/hr | 高級卡經常 503 要排隊，預設 T4；僅作首選試探（遇 503 應降級去 T4／`balanced` 14B）、Cycles GPU baking/rendering |
| **A100 (40 GB，高級卡易 503)** | `colab run --gpu A100` | ~7.5–13 CU/hr | 高級卡經常 503 要排隊，預設 T4；`heavy`（32B）遇 503 自動降級去 T4 14B，僅作月底配額充足時嘅首選試探 |

### Mandatory Offload Rules
1. **Default to ephemeral `colab run`**: Never leave `colab new` VMs idling. `colab run` tears down the VM immediately when the script exits or errors. If a multi-step job needs `colab new`, always clean up with `colab stop -s <name>` in a `finally` block or trap.
2. **Never upload secrets or holdout data unnecessarily**: Only send the minimum self-contained dataset/script required; never send `~/.wongchoi_*` credentials or raw holdout files without explicit approval.
3. **Always run `colab sessions` & `colab usage`** before and after big jobs, or check via `python3 .agents/scripts/codex_delegate.py status`.

### End-of-Month `use-colab` Burn-Down Rule
Unused monthly CU expires at the end of the billing cycle. Whenever `codex_delegate.py status` or `colab_llm.py status` flags **Colab Surplus (`use-colab`)** (last 7 days of the month with `balance >= 60 CU`, or second half of month with `balance >= 180 CU`):
- Offload queued heavy Python walk-forward/ablation sweeps to Colab CPU/T4 instead of running locally.
- Run deep `review_investigator` / corpus audits on Colab T4 using `colab_llm.py`（高級卡經常 503 要排隊，預設 T4；14B 4-bit `balanced` 喺 T4 跑，`heavy` 遇 503 會自動降級去 T4 14B）so Claude, Codex, and Gemini quotas stay free for orchestration and judgment.
- Batch-render HK racing game Blender (`.blend` / `bpy`) assets and lightmaps on Colab T4（高級卡 L4 經常 503 要排隊，預設 T4）.

### Plan B-2 Open-Weight LLM CLI (`.agents/scripts/colab_llm.py`)
```bash
python3 .agents/scripts/colab_llm.py status   # CU balance, surplus status, Gemini API key check
python3 .agents/scripts/colab_llm.py models   # View fast (T4 7B) / balanced (T4 14B) / heavy (A100 32B, 503→T4 14B) specs
```
