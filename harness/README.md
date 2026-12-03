# BookKeeper Harness 驗證

本機、Codex 和 GitHub Actions 使用同一支 `verify.sh`。從 repo 根目錄用 Bash 執行（Windows 建議 WSL 及 Docker Desktop 的 WSL 整合）。

## 快速檢查

需要 .NET 8 SDK，不用啟動資料庫：

```bash
./harness/verify.sh quick
```

依序執行 NuGet restore、Release build 和 solution 的 `dotnet test`；任一步失敗會回傳非零退出碼。此模式不會跑 PostgreSQL smoke test。

## PostgreSQL smoke test

本機需要 Python 3、Docker Compose v2（支援 `up --wait`）和前一步的 Release build：

```bash
./harness/verify.sh quick
./harness/verify.sh smoke
```

預設會為每次執行建立獨立的 Compose project、PostgreSQL 17.2 和資料卷。project 名稱含 worktree 識別碼及每次執行的隨機值。同一台電腦的不同 worktree 可並行，Docker 與 Kestrel 各自分配 loopback port，不佔用固定 port。測試會透過 HTTP 註冊、建標籤、新增支出並讀回。

不論成功或失敗，腳本都會停止自己的 API，並移除該次 Compose project 的容器、網路和測試資料卷。失敗會輸出診斷日誌。若因強制中斷或 Docker 失聯而未能自動清理，請在原 worktree 根目錄，使用該次輸出的完整 project 名稱：

```bash
docker compose -f harness/compose.smoke.yml -p 'bookkeeper-smoke-實際名稱' down --volumes
```

### 已有暫用 PostgreSQL（包括 CI）

GitHub Actions 繼續使用原來的 PostgreSQL service；設定 `BOOKKEEPER_SMOKE_DB_PORT` 時腳本會沿用它，不會建立或停止任何 Compose 資源。也可在本機用此模式測試：

```bash
BOOKKEEPER_SMOKE_DB_PORT=55432 ./harness/verify.sh smoke
```

只支援 loopback 上的暫用 `bookkeeper_smoke` 資料庫、同名使用者及測試專用密碼 `ci-smoke-only`。腳本不會沿用外部連線字串。請勿指向含有需保留資料的 PostgreSQL；啟動 API 時會套用 migrations，並由測試寫入資料。
