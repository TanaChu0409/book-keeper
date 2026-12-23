# BookKeeper 本機監控（免費 OSS、自架）

此獨立、選用的 Compose 專案供開發/demo/Harness 使用；不改既有 `BookKeeper/BookKeeper/docker-compose.yml`，不連正式資料或部署到任何雲端。Grafana OSS、Prometheus、OTel Collector Contrib、Blackbox Exporter 與既有 Aspire Dashboard 都可在自己的電腦執行，不需要付費服務、雲端帳號、API key 或訂閱。容器映像使用固定版本。首次需下載映像，使用本機 CPU/RAM/磁碟；建議預留至少 4 GB RAM、10 GB 可用磁碟，依實際負載調整（非基準測量）。Prometheus 設定 2 日、512 MB retention 上限，Grafana 設定專案資料卷。

## 啟動（從 repo 根目錄，Bash / WSL）

```bash
./harness/verify.sh quick
# 使用新的隨機 local-only 密碼和測試 JWT key，不要重用正式密碼。
export BOOKKEEPER_MONITOR_GRAFANA_PASSWORD="$(openssl rand -hex 24)"
export BOOKKEEPER_MONITOR_JWT_KEY="$(openssl rand -hex 32)"
docker compose -f monitoring/compose.yml -p bookkeeper-monitor-local up -d
docker compose -f monitoring/compose.yml -p bookkeeper-monitor-local port grafana 3000
docker compose -f monitoring/compose.yml -p bookkeeper-monitor-local port api 8080
docker compose -f monitoring/compose.yml -p bookkeeper-monitor-local port aspire 18888
```

使用列出的 `http://127.0.0.1:動態埠` 登入 Grafana，帳號 admin，密碼為自身設定的變數（可在自己的終端查閱）。Dashboard 位於 BookKeeper 資料夾。Aspire 保留預設 browser-token 登入（到該容器 log 查看自己的 token）；其 OTLP 接收埠、Prometheus、Collector、Blackbox、PostgreSQL 都不發佈到 host。API、Grafana、Aspire 只綁 loopback，Grafana 匿名與 signup 關閉。不要公開這些埠或用於正式資料；若未來正式部署，應另規劃網路 ACL、TLS、帳號權限、telemetry privacy、容量、映像安全更新與保留期，並取得部署許可。不要把密碼貼到 PR 或記錄檔。

每次使用同一手動 project 名稱會保留 volume；Grafana 已建立帳號的密碼不會因重設環境變數而更新。停止保留資料用：

```bash
docker compose -f monitoring/compose.yml -p bookkeeper-monitor-local down
```

確認不需保留本機合成資料後可刪除**這個專案**的 volume：

```bash
docker compose -f monitoring/compose.yml -p bookkeeper-monitor-local down --volumes
```

## 指標契約

Collector 只將 BookKeeper 的 `http.server.request.duration` 且 `http.route` 屬於 `/api/*` 的 datapoints 匯到 Prometheus；移除 route 與任意業務 attributes 並按 method/status 聚合。Prometheus 再只保留 histogram bucket/count/sum。Trace/log 仍由既有 .NET OTLP instrumentation 經 Collector 傳到本機 Aspire，不進入 Prometheus；正常的原 Compose 維持原有資料流。

| Dashboard panel | 意義 |
|---|---|
| API request rate | 每秒業務 API 請求數，5 分鐘滾動窗口 |
| API 5xx error ratio | 伺服器端 5xx / 業務請求數，5 分鐘窗口；4xx 非伺服器錯誤 |
| API P95 latency | 由 histogram buckets 估算的第 95 百分位秒數 |
| API liveness | Blackbox HTTP /health/live 是否 200 |
| PostgreSQL readiness | Blackbox HTTP /health/ready 是否 200；表示 API 能執行 SELECT 1，非 PostgreSQL 直接進程或 pool 容量 |

業務指標排除 health/Swagger 和未匹配 API 路由，無業務流量顯示 N/A；健康探針可獨立顯示。此單一 API instance demo 已驗證 histogram 聚合，若日後多副本須保留 instance identity 並重新驗證聚合。5xx ratio 與 P95 是近 5 分鐘歷史，恢復不會立即抹去歷史錯誤。告警與通知未包含於本階段。

## 驗收

```bash
./harness/verify.sh monitoring
```

此命令自動使用隨機 Compose project 名稱、隨機 local credentials、合成 DB/API requests，驗證 Grafana authenticated provisioned panels（透過實際 dashboard datasource query，不保證所有瀏覽器的視覺呈現）、Collector→Prometheus 真實 metrics、label allowlist、Trace/Log forwarding、無業務 traffic no-data、故障/恢復。測試只停止本次獨立 PostgreSQL，不修改正式環境，也不會留下該次測試容器或資料卷。原始業務 payload 不輸出；CI 若有失敗顯示必要的診斷。正常的 quick/coverage/smoke/observability/negative/health 驗證仍保留。
