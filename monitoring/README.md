# BookKeeper 本機監控（免費 OSS、自架）

此獨立、選用的 Compose 專案供開發/demo/Harness 使用；不改既有 `BookKeeper/BookKeeper/docker-compose.yml`，不連正式資料或部署到任何雲端。Grafana OSS、Prometheus、OTel Collector Contrib、Blackbox Exporter 、Alertmanager 與既有 Aspire Dashboard 都可在自己的電腦執行，不需要付費服務、雲端帳號、API key 或訂閱。容器映像使用固定版本。首次需下載映像，使用本機 CPU/RAM/磁碟；建議預留至少 4 GB RAM、10 GB 可用磁碟，依實際負載調整（非基準測量）。Prometheus 設定 2 日、512 MB retention 上限，Grafana 設定專案資料卷。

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

業務指標排除 health/Swagger 和未匹配 API 路由，無業務流量顯示 N/A；健康探針可獨立顯示。此單一 API instance demo 已驗證 histogram 聚合，若日後多副本須保留 instance identity 並重新驗證聚合。5xx ratio 與 P95 是近 5 分鐘歷史，恢復不會立即抹去歷史錯誤。告警使用下述獨立規則；不傳送外部通知。

## 驗收

```bash
./harness/verify.sh monitoring
```

此命令自動使用隨機 Compose project 名稱、隨機 local credentials、合成 DB/API requests，驗證 Grafana authenticated provisioned panels（透過實際 dashboard datasource query，不保證所有瀏覽器的視覺呈現）、Collector→Prometheus 真實 metrics、label allowlist、Trace/Log forwarding、無業務 traffic no-data、故障/恢復。測試只停止本次獨立 PostgreSQL，不修改正式環境，也不會留下該次測試容器或資料卷。原始業務 payload 不輸出；CI 若有失敗顯示必要的診斷。正常的 quick/coverage/smoke/observability/negative/health 驗證仍保留。

## 免費自架告警（Alertmanager）

同一 Compose 內新增 Alertmanager 與小型 Python 本機 webhook receiver，均不對 host 發佈埠；Grafana 以已登入帳號透過內部 datasource 查閱 Alertmanager。登入 Grafana → Alerting → Notification policies / Alert groups，選擇 BookKeeper Alertmanager（亦可透過 Grafana 已認證的 `/api/datasources/proxy/uid/bookkeeper-alertmanager/api/v2/alerts` 查看）。Prometheus 負責評估規則，Alertmanager 分組、重送與通知 resolved；receiver 只保留固定名稱及 firing/resolved 計數，不紀錄 payload、token、帳務或 IP。確認本機接收結果：

```bash
docker compose -f monitoring/compose.yml -p bookkeeper-monitor-local exec -T alert-receiver python -c 'from urllib.request import urlopen; print(urlopen("http://127.0.0.1:8080/events").read().decode())'
```

| 告警 | 本機規則與建議處置 |
|---|---|
| BookKeeperApiUnreachable | live 探針失敗持續 30 秒；查 API process、容器和網路，先別重啟資料庫。 |
| BookKeeperDatabaseNotReady | live=1 且 ready HTTP 503 持續 30 秒；查 PostgreSQL service、網路、連線容量、必要時檢查受保護的日誌。 |
| BookKeeperHighErrorRatio | 近 5 分鐘至少 20 次業務請求，5xx 比率 >5% 持續 2 分鐘；查部署、Trace 和依賴，不把 4xx 當成伺服器錯誤。 |
| BookKeeperHighLatency | 同樣至少 20 次請求，P95 >1 秒持續 2 分鐘；查慢 SQL、資源及依賴。 |
| BookKeeperMonitoringDataMissing | scrape 失敗或必要監控 target/探針 30 秒未收到資料，再持續 30 秒；查 Collector/Blackbox/Prometheus 連線。業務流量零/太低不是故障。 |

以上是保守起始門檻，非正式服務 SLO。正式環境建議 probe dwell 起始 1 分鐘，依實際 traffic、SLO 與歷史 baseline 調整窗口/門檻；5xx/P95 仍受五分鐘滑動窗口影響，不會立即消失。監控程序自身完全停止時不能自行告警；正式環境需獨立 watchdog 才能辨識整套監控失效。規則以單一 API instance 為前提；不得直接拿去部署多副本。Alertmanager 預設分組等待 2 秒、組間隔 5 秒、重送 4 小時。receiver 只供本機/Harness，重啟會清除計數，不是持久 incident store。若需通知，可在取得部署許可後，將 `monitoring/alertmanager.yml` 的 webhook URL 指向自己的受認證免費內網接收端，保留 resolved 並限制網路、TLS 和 payload；不要把 credentials 放進 Git。現在沒有外部通知或額外 API key，硬體與電力使用既有資源。

`./harness/verify.sh monitoring` 同時執行實際 promtool rule tests（健康、無流量、低流量、故障、復原、高 5xx、P95、監控遺失），以及隔離 Compose 的 DB/ API / Blackbox 中斷及復原測試，驗證 Prometheus 告警與 Alertmanager 實際本機 webhook firing/resolved。5xx/P95 門檻由 promtool 合成時間序列驗證；不是對正式環境壓測。停止/清除範圍只限本次測試 project。
