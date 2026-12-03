# BookKeeper Harness 驗證

本機、Codex 和 GitHub Actions 使用同一支 `verify.sh`。在 repo 根目錄以 Bash 執行（Windows 可用 WSL；Git Bash 需能執行 `dotnet` 和 `python3`）。

## 快速檢查

需要 .NET 8 SDK，不用啟動資料庫：

```bash
./harness/verify.sh quick
```

依序執行 NuGet restore、Release build 和 solution 的 `dotnet test`；任一步失敗會回傳非零退出碼。此模式不會跑 PostgreSQL smoke test。

## PostgreSQL smoke test

需要 Python 3、前一步的 Release build，以及新的 PostgreSQL 17.2 測試資料庫。以下是可丟棄的本機 Docker 範例；帳密僅供測試：

```bash
docker run --rm -d --name bookkeeper-smoke \
  -p 127.0.0.1:55432:5432 \
  -e POSTGRES_DB=bookkeeper_smoke -e POSTGRES_USER=bookkeeper_smoke \
  -e POSTGRES_PASSWORD=ci-smoke-only postgres:17.2

# 若還沒 ready，稍後再執行這一行。
docker exec bookkeeper-smoke pg_isready -h 127.0.0.1 -U bookkeeper_smoke -d bookkeeper_smoke

BOOKKEEPER_SMOKE_DB_PORT=55432 ./harness/verify.sh smoke
docker stop bookkeeper-smoke
```

驗證沿用既有的 HTTP 測試：註冊、建標籤、新增支出並讀回。腳本只會使用指定 port 上的本機測試資料庫，不會沿用外部連線字串。API 會暫時占用 `127.0.0.1:5088`，結束時由腳本停止；失敗時 API 日誌會輸出到 stderr。測試會寫入資料，不要指向需保留的資料庫。

GitHub Actions 使用同一套指令，由 job 的 PostgreSQL service 提供測試資料庫，並保持原有的觸發設定與 `main` 專用 Publish 步驟。
