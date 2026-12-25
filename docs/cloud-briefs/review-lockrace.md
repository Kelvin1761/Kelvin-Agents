### 一、覆核範圍與實作檢查結果

我只讀檢查咗 [dev_pack_verifier.py](file:///Users/imac/wt/wc-lockrace/.agents/skills/shared_wong_choi/dev_pack_verifier.py)（全檔，重點 L48、L122–L134、L930–L1011）同 [test_dev_pack_verifier.py](file:///Users/imac/wt/wc-lockrace/.agents/skills/shared_wong_choi/tests/test_dev_pack_verifier.py)（L475–L570、L2286–L2302），並用 `hydrogen_ro.py grep` 掃過全 repo 嘅 `_open_lock_at`、`I238`、`dir_fd=`、`O_CREAT` 同 `SUPPORTED_*DOMAINS`。

**產品碼（[dev_pack_verifier.py](file:///Users/imac/wt/wc-lockrace/.agents/skills/shared_wong_choi/dev_pack_verifier.py#L122-L134)、[L941-L969](file:///Users/imac/wt/wc-lockrace/.agents/skills/shared_wong_choi/dev_pack_verifier.py#L941-L969)）未發現邏輯、併發、崩潰、吞錯或安全放寬問題：**
1. **邏輯**：`_open_lock_at` 固定最多試 50 次（`attempt` 0..49），每次失敗間隔 `0.002s`（最多等 ~0.098s，最後一次唔再 sleep 直接 `raise`），只捕獲 `FileNotFoundError`（POSIX `ENOENT`），其餘錯誤第 1 次就即拋。
2. **併發與進程被殺**：
   - 同進程多線程／多進程各自拿到獨立 open file description，配合 `fcntl.flock(lock_fd, LOCK_EX)` 可正確互斥；鎖檔永不被 `unlink`，唔存在 unlink-vs-flock 鎖錯 inode 競態。
   - 若喺 `_open_lock_at` 期間出現異常或 `KeyboardInterrupt`，未分配到 `lock_fd`（維持 `-1`），外層 `finally`（L1007–L1011）照常關閉 `lock_dir_fd` 同 `dir_fd`，無 fd 洩漏；若被 `SIGKILL`，核心自動釋放 fd 與 `flock`，且未到達 `os.link`，唔會留低半成品 attestation。
   - 重試期間 `dir_fd`/`lock_dir_fd` 已釘死，且每次重試仍帶 `O_NOFOLLOW`，即使 2ms 內有人將鎖檔換成 symlink（包括 dangling symlink），下一次 `openat` 都會立即回 `ELOOP` 並轉成 `AttestationCollision`。
3. **狀態檔讀寫**：`lock_flags` 為 `O_CREAT | O_WRONLY | O_APPEND | O_NOFOLLOW | _cloexec_flag()`（mode `0o600`，無 `O_TRUNC`），唔會截斷或改寫狀態檔。
4. **錯誤處理**：冇靜靜吞錯；資料夾真係被刪時，50 次皆 `ENOENT`，最終原樣拋出 `FileNotFoundError`，唔會當成功。
5. **安全限制**：原有閘口（`SUPPORTED_DOMAINS = ()`、`SUPPORTED_PIT_DOMAINS = ()`、`issue_attestation` 與 `publish_atomic_exclusive` 停用、唔做 `mkdir`、`O_NOFOLLOW`、`O_CLOEXEC`、`ELOOP -> AttestationCollision`）全部冇放寬。

---

### 二、發現嘅問題

1. **檔案:行**：[test_dev_pack_verifier.py:2286-2302](file:///Users/imac/wt/wc-lockrace/.agents/skills/shared_wong_choi/tests/test_dev_pack_verifier.py#L2286-L2302)
   - **具體情境**：新測試 `test_lock_creation_survives_the_macos_race_but_not_a_removed_directory` 只靠 200 輪 × 6 線程無 `threading.Barrier` 嘅 `pool.map` 碰運氣觸發 macOS 競態，之後靠 `folder.rmdir()` 驗 `pytest.raises(FileNotFoundError)`；全程冇用 `monkeypatch` 確定性注入 `FileNotFoundError`、冇驗證重試次數上限、亦冇驗證非 `ENOENT` 錯誤（特別係 symlink 鎖檔嘅 `ELOOP`）唔會被重試。
   - **會出咩錯結果**：
     - 如果日後有人刪走 `_open_lock_at` 嘅重試迴圈（退化成單次 `os.open`），喺 Linux 或競態未剛好撞中嘅 macOS 執行下，呢個測試**照樣全綠通過**，驗唔到重試真係有效；
     - 如果有人將 `except FileNotFoundError:` 誤寫成 `except OSError:`（令 `ELOOP`/`EACCES` 白白重試 50 次），或者將上限改成 1 次，呢個測試都捉唔到；
     - `_publish_verified_attestation` 嘅 `lock_path is not None` 分支及 symlink 鎖檔經 `_open_lock_at` 轉 `AttestationCollision` 亦無測試覆蓋。
   - **嚴重程度**：中（測試未確定性驗證核心改動路徑）。建議補一個確定性測試（例如 `monkeypatch` `os.open`：首 N 次 `FileNotFoundError` 後成功；連續 50 次 `FileNotFoundError` 後拋出且呼叫數 == 50；`OSError(errno.ELOOP, ...)` 第 1 次即拋且唔重試，以及 `_publish_verified_attestation` 對 symlink 鎖檔拋 `AttestationCollision`）。

2. **檔案:行**：[test_dev_pack_verifier.py:2294-2295](file:///Users/imac/wt/wc-lockrace/.agents/skills/shared_wong_choi/tests/test_dev_pack_verifier.py#L2294-L2295)
   - **具體情境**：`for lock in pool.map(lambda _: dpv._open_lock_at(...), range(6)): os.close(lock)` 當同輪其中一條線程拋異常時，`pool.map` 疊代中斷，其餘已成功返回嘅工作線程 fd 唔會執行 `os.close(lock)`。
   - **會出咩錯結果**：僅喺測試失敗路徑下洩漏最多 5 個檔案描述符（不影響產品碼，亦唔會造成誤通過）。
   - **嚴重程度**：低。

---

### 三、改咗邊啲檔

冇改任何檔（只讀覆核）。

---

### 四、未確定／需總指揮確認事項

1. **未睇到 `git diff` / `git status`**：此唯讀環境禁止行 `git`（只准 `hydrogen_ro.py grep/ls/wc` 同讀檔），因此我**無法確認** worktree 內除咗 [dev_pack_verifier.py](file:///Users/imac/wt/wc-lockrace/.agents/skills/shared_wong_choi/dev_pack_verifier.py) 同 [test_dev_pack_verifier.py](file:///Users/imac/wt/wc-lockrace/.agents/skills/shared_wong_choi/tests/test_dev_pack_verifier.py) 之外，有冇其他未 commit 改動；亦無法同 `HEAD` 逐行比對。請總指揮自行以 `git status` / `git diff HEAD` 核實改動範圍。
2. **未執行測試**：此環境唔可以跑 `pytest` 或 `./檢查.sh`，故唔聲稱測試通過；補齊確定性測試後請喺本機實跑驗證。
3. **`policy_sha256()` 會變更**：[dev_pack_verifier.py](file:///Users/imac/wt/wc-lockrace/.agents/skills/shared_wong_choi/dev_pack_verifier.py#L75) 屬於 `POLICY_FILES`，修改佢會改變 `policy_sha256()`（目前仍屬 PR2c 只診斷模式、無正式簽發 attestation，屬預期行為；若有任何既存快取／草稿綁定舊 hash，請總指揮留意）。

VERDICT: FIX
