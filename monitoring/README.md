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


## Production readiness rehearsal（只在隔離合成環境）

### 容量、保留與安全

各容器設定 CPU 上限、記憶體硬上限（整體上限約 4.2 GiB，不等同預留）、Docker json-file 日誌每容器 10 MB × 3、unless-stopped restart policy、禁止取得新的程序權限。建議主機至少 6 GB 可用 RAM、10 GB 可用磁碟起步，視真實資料量實測。Prometheus 保留 2 天及 512 MB TSDB 尺寸目標（WAL、head block 及清理延遲仍會使用額外空間）；Alertmanager 的通知/靜默資料保留 48h。Aspire 設定 log/trace 各 5,000 筆與 metric 1,000 點的 count limits；不是時間型持久 log archive，不做永久保存。Grafana 的設定資料及 PostgreSQL 帳務資料不受 telemetry retention 刪除。磁碟容量仍需日常檢查，沒有聲稱 compose 能限制資料庫所有磁碟寫入。

Grafana/ API / Aspire 的 host ports 仍只綁 127.0.0.1，其他服務不公開；不用匿名登入、Docker socket 或外部通知服務。Aspire 自身 usage telemetry opt-out；本機 token/ Grafana password / JWT key 請由操作人員透過受保護的環境變數提供，避免出現在 shell 歷史、log 或 Git。正式部署前必須另核准私網 ACL、TLS、帳號權限、secret storage、映像更新、備份加密與個資政策，不能直接把這份合成 Compose 當成 production 設定。

### 獨立 watchdog

在 Docker **主機**（不是監控 Compose 容器）以同一組 local credentials 執行：

```bash
python3 monitoring/watchdog.py --project bookkeeper-monitor-local
```

exit 0 代表所有監控容器 running、Grafana authenticated proxy 可實際查 Prometheus 的 5 個 scrape targets 與 Alertmanager；exit 1 代表監控故障或無法驗證，輸出不含 credentials。以主機 cron/systemd timer 每分鐘執行並在本機 journal 檢查非零退出碼即可，並可在啟動等待後再開始排程。需要 Docker CLI 權限的受信任作業帳號，不新增容器內 docker.sock；不會部署排程、寫外部服務或傳通知。這是另一個 **process failure domain**，Prometheus、Alertmanager 或整個監控 Compose 停止仍能回報本機故障；主機/電源/網路全面中斷時，主機自己不可能通知。真正跨主機監控須另外選擇獨立既有主機，經核准後設定私網認證。watchdog 只檢查服務及 endpoints，不等同整條通知路徑的持續投遞保證。

### 版本、備份與回滾操作手冊

1. 只在獨立合成 project 驗證候選版本：固定 Git SHA 、保留上一個兼容版本、執行 quick 及 monitoring Harness。確保 host 容量、私有 ports、保留期限及 credentials；先備份再升級。正式部署需另行批准。
2. 保留原始備份檔，不把帳務或 telemetry 備份送上 Git。PostgreSQL 一致性邏輯備份（示例只針對合成環境）：

```bash
umask 077
docker compose -f monitoring/compose.yml -p bookkeeper-monitor-local exec -T postgres pg_dump -U bookkeeper_smoke -Fc bookkeeper_smoke > bookkeeper-local.dump
sha256sum bookkeeper-local.dump
# 還原至新的 database；不要覆蓋原始資料
docker compose -f monitoring/compose.yml -p bookkeeper-monitor-local exec -T postgres createdb -U bookkeeper_smoke bookkeeper_restore
docker compose -f monitoring/compose.yml -p bookkeeper-monitor-local exec -T postgres pg_restore -U bookkeeper_smoke --exit-on-error --no-owner --no-privileges -d bookkeeper_restore < bookkeeper-local.dump
```

3. Prometheus/Grafana/Alertmanager 資料卷：一致性備份需先停止其所有 writers，再以 Docker volume 備份工具將唯讀掛載中的內容完整封存，使用固定版本備份工具、保存 checksum 與映像/設定版本清單。以 `docker volume ls --filter label=com.docker.compose.project=bookkeeper-monitor-local` 核對實際名稱；還原至新命名資料卷、新 project，保留舊資料卷以便比對，確認歷史 query、Grafana 登入及告警。Aspire 非長期保存、receiver 計數是 volatile，不視為可還原資料。這次 Harness 驗證 PostgreSQL 實際 dump/restore、Prometheus 歷史跨 stop/start 保留，尚未驗證整個監控資料卷的離線封存/還原、正式備份加密或災難復原 RPO/RTO。
4. 升級後檢查 watchdog、Grafana、原業務 readback 和故障告警。異常時停止新版本、保留原卷、不執行 `down --volumes` 或直接刪除資料。回到已核准、資料格式兼容的上一版本及其 build artifacts/配置後再執行驗證；資料庫 migration 不相容時需恢復至新環境的已驗證備份，禁止直接降版 schema。此範例不會自動觸發 production 回滾。

`./harness/verify.sh monitoring` 另驗證 Docker 實際資源/存取設定、PG backup restore 到另一資料庫的合成資料指紋、停止整套監控後 host watchdog 的非零結果、恢復後 Grafana 認證和 Prometheus 歷史，並保留所有之前的告警驗證。未測真實硬體負載、主機斷電、正式 deployment、實際外部通知或完整離線監控卷還原。


## 獨立 Disaster Recovery 演練

```bash
./harness/verify.sh quick
./harness/verify.sh disaster-recovery
```

需要完整 Git 歷史（舊相容版本 commit 必須在本機，shallow checkout 請先取得歷史），及 Docker Compose v2。Harness 使用兩個完全隨機的合成 project，先建立一筆真的 API 支出與一個非 provisioned Grafana dashboard，等待 Prometheus 真實歷史樣本。停止 Grafana/Prometheus writers，PostgreSQL 用一致性 pg_dump，Prometheus/Grafana 使用固定 Python Alpine 映像 tar 冷備份（唯讀掛載，無網路）；暫存目錄保存三個檔案及 SHA-256 比對值，不上傳、不保留。故障前再提交一筆合成支出，然後刪除**本次測試自己的來源 project 與 named volumes**，驗證原儲存確實不存在。新 project 使用全新 volumes，還原備份，再驗證原支出內容、Grafana 密碼登入及非 provisioned 設定、原時間點 Prometheus historical query、目前 scrape 健康。復原耗時從故障開始到驗證完成記錄為 RTO，備份點到故障的時間及第二筆支出預期遺失記錄為本場景 RPO；不等同正式 SLA。

版本回滾：使用 Git 真實前一相容 Compose 設定 `7415210375791d01b49c314baa8e67a0f2c7b230`，先確認 DB schema/配置與掛載監控設定一致，從該 Git revision 實際重新 build 舊 API Release artifact 並使用相容映像；對已恢復的新 project 重建而不刪 volumes，重新通過 readback、Grafana 設定與歷史 query，再回到目前設定並驗證。演練 **既有相容 API 與 Compose runtime 版本回退**，不演練跨 DB schema migration，不應直接用於正式環境，若未來程式碼不相容，先更新已核準相容基線與演練方案，禁止直接略過檢查。

正式操作須由有權限人員先建立加密、異地、具 retention 的備份，實際資料庫 restore 至新資源，重新配置秘密及受保護流量切換，驗證後才切換；不得因本測試成功而刪除真實來源。Alertmanager/Aspire 非此輪完整備份目標；Alertmanager 的靜默/通知歷史及長期 telemetry 保存策略需另規劃。沒有模擬主機故障、備份異地傳輸、外部通知、真正 production switching 或多租戶負載。所有本次合成環境於 finally 清理，備份檔於暫存目錄結束時刪除。


## Performance Harness（免費、合成資料）

```bash
./harness/verify.sh quick
./harness/verify.sh performance
```

隔離隨機 Compose 專案；4 個 synthetic users × 30 cycles，每 cycle 依序 POST expenditure、GET expense list、GET daily statistics，間隔 200ms；併發 4，總計 360 次，每 endpoint 120 次。註冊、label、warm-up 排除；Quartz 非同步 materialized statistics 使用由 warm-up 真實支出建立的歷史合成報表，測非空真實 API read query 與使用者隔離，不測 Quartz 排程計算速度。健康工作負載要求 HTTP 200、資料正確性、總筆數、真實 metric 增量及監控可用；故障場景另計。

報告 `artifacts/performance/<project>.json` 與 Actions artifact 僅 aggregate 數字。E2E 延遲由 client monotonic clock 計算，nearest-rank P95/P99（120 samples；P99 對個別慢請求敏感）；吞吐 attempts / wall-clock（含 pacing），不是最大容量。PostgreSQL docker stats CPU%/memory usage 及 DB counters/connection samples（含背景與取樣成本），非瞬時峰值。Prometheus histogram P95 與 client P95 不能直接等同。正常流量驗證 5xx=0、無 error/availability 通知；另停止 disposable PG 並持續 4 users concurrent GET 約 40s，驗證 HTTP500、5xx metric、ready firing/resolved、live 不誤警、資料恢復。未持續兩分鐘以觸發 high 5xx/P95 告警；這兩規則仍由既有 promtool 測試，非本輪高負載實測。

至少連跑三次、同版本、相同 CPU/RAM/映像/workload、空閒 runner，比較 P95/P99、吞吐、錯誤率與資源中位數及波動，再討論 SLO/回歸 gate。未設任意效能門檻；CI gate 是正確性與訊號。此小型場景不代表正式 SLA、長期大資料或壓力極限。無付費服務、外部通知、正式資料/部署，所有測試後清理自身 project 與 volumes。


## Security Harness

```bash
./harness/verify.sh quick
./harness/verify.sh security
./harness/verify.sh security-audit
```

安全測試使用隨機獨立本機 Compose 及兩位合成會員；JWT 使用一次性隨機 key。對每個已要求身份的讀寫 route 驗證 anonymous/修改簽章/過期 token 401、普通會員不能查 admin user route (403)、兩方向租戶 read/list/update/delete/foreign-label association 的 404 與原資料完整性。修正 filtered expenditure/income labels 的遺漏 UserId 條件，避免他人標籤外洩；收入、支出、標籤明確 RequireAuthorization（未認證由原 handler 的 400 改 401）。查詢統計使用隔離合成資料。輸入測試包含 SQL-like 字串的 literal 正向儲存、查詢失敗、超長內容、負數、invalid login、malformed JSON；不是全面滲透或攻擊所有輸入。如果遺漏或弱 JWT key，API fail closed。實際 runtime 測試無 privileged、only loopback published ports、Grafana auth、API log private sentinel；原 OTLP Harness 另檢驗真實 logs/traces/metrics。未做 XSS browser rendering、refresh token concurrency/rate limiting 或外部攻擊。

`security-audit` 使用 .NET CLI NuGet public advisories（含 transitive、全部 severity）及固定版本 [Trivy](https://github.com/aquasecurity/trivy/releases/tag/v0.77.0)（公開 vulnerability DB，Docker registry remote image scan HIGH/CRITICAL）。不傳帳務資料，不掛 Docker socket、無 API key；掃描 repo 內 Compose 與 Dockerfile 引用的 image/base/build tags；本機應用程式的 NuGet 另查。Mutable tag 以 report digest/時間標識，不能假設永久相同。Artifact `artifacts/security/summary.json` 及各來源 JSON：findings/no_findings/unavailable；scanner 或 feed 不可用不得當 clean，CI 失敗。初次 inventory 避免把既有 findings 當成未知新 gate：已知漏洞 report-only、不得忽略/隱藏；依實際 fixed version、reachability 與 severity 分 issue 後再設定 regression gate。沒有宣稱全部漏洞都可以安全升級，未發佈公開 vulnerability details。漏洞資料庫更新而非固定 CVE 清單；定期重跑、複核可修補版本。

### 舊 development 環境的安全設定變更

既有 development 設定曾含固定 JWT key；已移除，任何曾用於真實環境的舊值都應視為已暴露，由擁有者安排輪替及 token 失效（本 PR 不操作正式設定）。本機 API 可用受保護環境變數 `Jwt__Key` 或 .NET user-secrets 組態，至少 32 bytes；請勿打印/提交 key。測試自動產生 ephemeral key。CLI 開發者可先在受保護的 shell 設定 `export Jwt__Key="$(openssl rand -hex 32)"`（或從既有 secret store 讀取穩定且未外洩的 key；重新產生會使舊 token 失效），再執行既有 Docker Compose 啟動指令。Compose pass-through 不會將未設定的變數寫成空 key；Visual Studio 的 dev override 保留只讀 user-secrets 掛載；舊 dev Compose 映射 API/DB/Aspire 僅 127.0.0.1、Aspire 預設 browser-token 驗證。舊 dev DB 的既有預設密碼只允許 local development，不可用正式資料；既有資料卷的資料庫密碼變更需先備份，經核准使用 postgres 管理機制輪替再同步 ConnectionStrings，單改環境變數不會更新已初始化資料庫，也不要刪除資料卷。正式部署需私網、TLS、secret storage、不同帳戶權限及密碼管理政策。Docker 主機權限本身仍可讀容器環境；非 secrets vault。

此 PR 的災難復原回滾進一步編譯真實上一相容 Git 版本 API artifact，確保 DB migration/DB configuration 與 mounted monitoring 設定相同，使用合成資料及隨機 JWT key 測試；不讓 production 回滾重新引入已修正漏洞。


### Security runtime patch policy

本批保留 net8.0 / PostgreSQL 17 的相容性邊界，使用 [Microsoft 最後 .NET 8 安全修補版](https://dotnet.microsoft.com/en-us/download/dotnet/8.0) ASP.NET 8.0.34 / SDK 8.0.428（包括 Docker build-only SDK 與 CI），以及 [PostgreSQL 17.12 安全修補](https://www.postgresql.org/docs/17/release-17-12.html)（現有 Compose、Harness、CI 一致）。.NET 8 已終止支援；本次補到最後安全修補版並不代表長期安全，需另規劃受支援的 .NET LTS 版本遷移。NuGet 本次 advisory inventory 無 findings，未隨意改動套件版本。仍須掃描新版 image，依實際 advisory entry 及修補版本評估，不承諾零 CVE；OS 套件尚無 fixed-version 的項目與 build-only 依賴需分流評估。

DR 使用真實舊版 API source/build 和 Compose runtime settings，但 **保留目前安全修補過且資料相容的 container images**；禁止把已用新版 PG/Grafana/Prometheus 開啟的持久化 volume 掛回舊版 engine。若必須退回資料引擎版本，另外使用已核准版本的備份還原到新環境，驗證相容性與資料再切換。本次不操作正式環境，也不恢復漏洞版本到正式用途。


### Monitoring security patch batch

版本固定至官方發行版：[Grafana OSS 12.4.17](https://grafana.com/grafana/download/12.4.17?edition=oss)、[Prometheus 3.13.7 LTS](https://prometheus.io/download/)（原 3.5 LTS 已於 2026-07-31 [停止支援](https://prometheus.io/docs/introduction/release-cycle/)，同 major 升至仍支援 LTS）、[Alertmanager 0.35.1](https://github.com/prometheus/alertmanager/releases/tag/v0.35.1)、[Blackbox 0.30.0](https://github.com/prometheus/blackbox_exporter/releases/tag/v0.30.0)、[OTel Collector Contrib 0.167.0](https://github.com/open-telemetry/opentelemetry-collector-releases/releases/tag/v0.167.0)、[Python 3.12.16 Alpine](https://hub.docker.com/_/python/tags?name=3.12.16)、[Aspire Dashboard 13.6.5](https://github.com/microsoft/aspire/releases/tag/v13.6.5)。Aspire 僅獨立 OTLP viewer，不遷移 API framework/AppHost/SDK；13 系列的舊 image repository 仍提供 servicing，保留 browser-token auth 與 private OTLP port。升級前後以完整 Harness 驗證 actual API、metrics/queries/alerts、安全存取及 backup/restore，不降級已更新的資料卷。Trivy 持續回報固定版、digest、HIGH/CRITICAL、修補版本存在與否；若仍有 findings 是後續 remediation 輸入，不代表安全清零。正式環境不得直接使用此合成設定。


### 僅更新同發行版的 Alpine OS packages

Grafana OSS 與 Python helper 維持同一上游應用程式版本／Alpine stable 分支，透過兩個小型 Dockerfile 更新既有 BusyBox、OpenSSL 或 SQLite packages 至安全的最低修補版本（容許同分支後續更新）。不加入第三方 repo、不改 runtime UID、Grafana 權限、Python receiver 隔離或 DB engine。Compose 會建置 `bookkeeper-local/` images；若需重新取用最新同分支安全 package，執行 `docker compose -f monitoring/compose.yml build --pull --no-cache grafana alert-receiver`（需正常設定既有合成環境 variables），再用原啟動方式驗證。DR 使用同一個 patched Python image 做 archival，回滾仍保留當前 patched images。初次需下載並建置映像；Runtime-only 結果不能與 upstream build-input advisory entries 相加當作實際暴露。

Security audit 會同時保留兩個 upstream inputs 的原始 inventory，以及以 `docker save` 將實際本機建置的 image 傳給 Trivy `--input` 的完整報告，依 immutable Docker image ID 匯出、核對完整有序的 filesystem layer SHA256，保存 Docker 與 scanner config ID；不掛 Docker socket 或帳務資料。Summary 的 role 區分 derived_runtime、derived_build_input、build_only、runtime；兩個 patched image 的 targeted OS package 如仍出現有修復版本的 HIGH/CRITICAL，CI 失敗。其他 binary 或未知修復的 advisory 仍完整揭露於報告，不能視為已清除。不要手動替換第三方的 compiled binary 或 distroless 系統文件；上游 rebuild、受支援的 .NET LTS 遷移另行檢視。未部署正式環境。


### .NET 10 LTS 升級

日常 SDK/runtime 使用 10.0.405 / 10.0.16；EF Core 10.0.16、Npgsql provider 與 telemetry 10.0.4。既有 PostgreSQL 17.12 和監控 engine 不變。DR 使用精確前一 .NET 8 安全修補版的 source、side-by-side 原 SDK 8.0.428（以 archive 內臨時 global.json 嚴格選版）及 runtime 8.0.34 container（僅 synthetic rehearsal），檢查實際舊 DB 升級的 schema-only fingerprint 與授權資料讀回、復原後回滾與 reapply；不嘗試不相容的資料引擎降版。DR 本機需額外安裝指定的舊 SDK（日常由 global.json 使用 .NET 10）；CI side-by-side 安裝。Security inventory 將舊 runtime 分類為 rollback_only，舊 SDK image 僅 historical_reference（實際 build 由原 SDK host 安裝），仍保留原始 findings，勿在正式環境長期運行 EOL runtime。
