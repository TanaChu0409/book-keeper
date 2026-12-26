# BookKeeper Harness 驗證

本機、Codex 和 GitHub Actions 使用同一支 `verify.sh`。從 repo 根目錄用 Bash 執行（Windows 建議 WSL 及 Docker Desktop 的 WSL 整合）。

## 快速檢查

需要 .NET 10 SDK，不用啟動資料庫：

```bash
./harness/verify.sh quick
```

依序執行 NuGet restore、Release build 和 solution 的 `dotnet test`；任一步失敗會回傳非零退出碼。此模式只跑 xUnit 單元測試，不會啟動 PostgreSQL。

## 前端驗證

安裝 [frontend/.node-version](../frontend/.node-version) 指定的 Node.js 與 npm，從 repo 根目錄執行：

```bash
./harness/verify.sh frontend
```

同一個入口供本機及 GitHub Actions 使用。依 lockfile 安裝，執行 ESLint、Angular production build、Vitest、npm 依賴稽核（高風險與重大等級使檢查失敗）。這個模式使用合成資料，獨立於 API 測試與覆蓋率門檻。

要在本機串接，使用暫用 PostgreSQL 與 API 的 `https` launch profile（`https://localhost:7193`）。讓 Node 信任本機 API 開發憑證（例如在開發程序設定 `NODE_EXTRA_CA_CERTS` 指向已匯出的公用 PEM）。在 `frontend/` 執行 `npm ci` 和 `npm start`，再開啟 `https://localhost:4200`。Angular HTTPS 開發入口將 `/api/**` 代理到 API，Cookie 會話使用同源請求。前端 Harness 的 HTTP 測試使用替身；真實資料驗收仍須使用隔離的 API 與 PostgreSQL。

## PostgreSQL smoke test

本機需要 Python 3、Docker Compose v2（支援 `up --wait`）和前一步的 Release build：

```bash
./harness/verify.sh quick
./harness/verify.sh smoke
```

預設會為每次執行建立獨立的 Compose project、PostgreSQL 17.12 和資料卷。project 名稱含 worktree 識別碼及每次執行的隨機值。同一台電腦的不同 worktree 可並行，Docker 與 Kestrel 各自分配 loopback port，不佔用固定 port。測試會透過 HTTP 註冊、建標籤、新增支出並讀回。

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

## 全 API 覆蓋率

先執行 `./harness/verify.sh quick` 編譯 Release，再執行 `./harness/verify.sh coverage`。與 smoke 一樣，預設為本次執行建立獨立 PostgreSQL；CI 會沿用現有的測試資料庫。coverage 會在同一次 xUnit 執行中收集單元測試與 PostgreSQL 整合測試的覆蓋率，輸出 Cobertura 到 `artifacts/test-results/`，並檢查整個 `BookKeeper.Api` assembly 的行覆蓋率至少 80%。不排除遷移檔；測試專案本身不計入。分支覆蓋率會另外顯示，不列入門檻。

CI 的 `bookkeeper-xunit-coverage` artifact 可下載完整報告。原有黑箱 smoke test 仍會以獨立程序驗證 API；它不灌入 xUnit 覆蓋率數字。

## Observability smoke test (OTLP)

```bash
./harness/verify.sh quick
./harness/verify.sh observability
```

沿用 smoke 的隔離 PostgreSQL（CI service 或本次 Compose project），需要 Python 3、venv、pip 及套件下載。使用暫時 venv 安裝固定版本 OTLP protobuf parser；每次以獨立 loopback 隨機 port 啟動記憶體內的 OTLP/HTTP receiver。API 真實執行註冊、標籤、新增支出及讀回，並匯出至 receiver。驗證 POST 和 GET 各自的 HTTP server trace、同 Trace ID/parent chain 下的 PostgreSQL span、HTTP request duration histogram 以及相同 Trace/Span ID 的 endpoint 執行完成日誌。所有接收的三種信號均檢查 synthetic 帳號、金鑰、token、支出名稱、金額與日期等 sentinel；不輸出原始 telemetry，不保留檔案。此測試只驗證走過的合成流程及其資料，不代表所有 production telemetry 或告警策略已驗證。失敗會回傳非零退出碼，指出缺少的訊號；原始 API/receiver 內容不會被輸出。

CI 同樣執行此命令，不更動 PR merge result check 名稱、原本的 smoke、80% API coverage 或 Publish 條件。

## 負向驗證（確認 Harness 真的阻擋錯誤）

```bash
./harness/verify.sh quick
./harness/verify.sh negative
```

此入口沿用本次獨立 PostgreSQL（或指定的 CI 暫用 service）、不更動任何外部服務，確認三個實際驗證器的預期失敗：

- 用合成 Cobertura report 執行真實 `check_coverage.py`：80.00% 邊界必須成功、79.99% 必須非零且對應低於門檻的診斷。
- 隨機保留一個 loopback TCP port、不啟動 listener，透過原本 `verify.sh smoke` 實際啟動 API 並確認 PostgreSQL connection refused 與啟動失敗。真實測試資料庫不會被停止。
- 使用真實 `verify.sh observability` 執行支出新增/讀回及 OTLP 匯出。測試專用 fault injection 在隔離 receiver 接收並解碼實際 HTTP metrics 後刻意不交給驗證器，其餘訊號照常。必須只因 POST/GET HTTP duration metrics 不足而非零退出；不能把任意錯誤視為預期成功。

負向檢查均要求正確失敗原因，測試 harness 本身失敗會使 CI 紅燈。正向 quick、coverage、smoke、observability 仍獨立執行；正常 observability 不注入故障。原始診斷內容不外流，僅輸出預期測試結果。

## Health checks：Liveness 與 Readiness

```bash
./harness/verify.sh quick
./harness/verify.sh health
```

此檢查以 Production-mode API 程序、隨機 loopback port 與 disposable PostgreSQL 驗證實際 HTTP probe。不執行 Production migration、不連線正式資料庫。正常資料庫時兩端點都是 HTTP 200；連線拒絕或 TCP 連線後無 PostgreSQL 握手時，readiness 必須在測試的 6 秒上限內回 HTTP 503，liveness 前後仍回 HTTP 200。故障使用本次程序保留的獨立 TCP port，不停止共用 PostgreSQL。

- `GET /health/live`：只檢查 API HTTP 程序，不依賴資料庫。
- `GET /health/ready`：以設定中的 PostgreSQL 連線執行唯讀 `SELECT 1`，連線/指令 timeout 各 2 秒、整體 health-check cancellation budget 3 秒。不檢查 migration 完整性、背景工作或商業資料。
- 成功回傳 `Healthy`，失敗 `Unhealthy`，純文字，不回傳連線字串、主機、例外或帳務內容。使用匿名 probe，禁止快取；正式部署應僅讓必要的監控/負載平衡器存取，依部署 TLS/反向代理設定使用正確的 probe scheme。

CI 保留原有六項檢查；此新增步驟同時納入 main push 與 PR merge result。

## 免費自架 monitoring dashboard

執行 `./harness/verify.sh quick` 後，另執行 `./harness/verify.sh monitoring` 驗證完整的獨立 Docker Compose 監控環境。詳細啟停、權限、資源和指標語意請見 [monitoring/README.md](../monitoring/README.md)。此檢查會建立本次合成 API、PostgreSQL、Collector、Prometheus、Grafana、Blackbox 與 Aspire，不使用既有 CI DB 或正式資料；結束後僅刪除本次 project 資源。
