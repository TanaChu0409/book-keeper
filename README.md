# BookKeeper

## 簡介
BookKeeper 是一個使用 .NET 10 構建的現代化個人記帳後端 API，採用 **Vertical Slice Architecture** 與 **CQRS** 模式，專注於管理收入 (Incomes)、支出 (Expenditures) 與標籤 (Labels)。專案採用 PostgreSQL 作為資料存儲、MediatR 處理業務邏輯、FluentValidation 進行請求驗證，並完整整合 OpenTelemetry 實現可觀測性。

## 主要功能
- **完整 CRUD 操作**: `labels`（標籤）、`incomes`（收入）、`expenditures`（支出）
- **分頁支援**: 所有列表查詢支援 `page` / `pageSize` 參數
- **Result Pattern**: 函數式錯誤處理，避免異常作為流程控制
- **自動端點探索**: 基於 `IEndpoint` 介面的自動註冊機制
- **Rich Domain Model**: 實體封裝業務邏輯，私有建構函式 + 靜態工廠方法
- **OpenTelemetry**: 完整追蹤與指標收集，支援 OTLP 匯出

## 架構特點
- **Vertical Slice Architecture (VSA)**: 按功能垂直切分，每個 Feature 包含 Command/Query、Validator、Handler、Endpoint
- **CQRS Pattern**: 使用 MediatR 實現 Command/Query 職責分離
- **Minimal API**: ASP.NET Core Minimal API 模式
- **Entity Framework Core**: PostgreSQL + Snake_case 命名轉換

### 系統架構與資料流

BookKeeper 是單一 ASP.NET Core API（不是 microservices）。Vertical Slice 將同一功能的輸入、驗證、業務操作與 HTTP 結果集中維護；共用元件處理認證、EF Core、例外、排程與 telemetry。

```mermaid
flowchart LR
    Client["API client / Swagger"] --> API["ASP.NET Core Minimal API"]
    API --> Auth["JWT authentication / Authorization"]
    Auth --> Slice["Feature endpoint"]
    Slice --> Validate["FluentValidation"]
    Validate --> CQRS["MediatR command / query handler"]
    CQRS --> EF["EF Core DbContext"]
    EF --> DB[("PostgreSQL 17")]
    Job["Quartz scheduled statistics"] --> EF
    API -.-> OTEL["OpenTelemetry"]
    EF -.-> OTEL
    OTEL -.-> Aspire["Aspire Dashboard"]
```

- **端點與 Contracts**：接收 HTTP 路由與 JSON DTO，轉換為 command/query，將結果映射到 HTTP 狀態與回應。不是將 controller/service/repository 逐層重複包裝。
- **Feature Handler / Entities**：處理收入、支出、標籤、認證、使用者與統計的行為。驗證金額、日期與身分，保留擁有者條件；禁止跨帳號讀寫。
- **Database**：`ApplicationDbContext` 處理帳務資料，`ApplicationIdentityDbContext` 處理 ASP.NET Identity；各自維護 migration history。Npgsql 負責 PostgreSQL 存取，NamingConventions 對應 snake_case。
- **Services / Clock / Settings / Middleware**：共用 JWT token、日期來源、設定、Result 與 Problem Details。Development 啟動會套用 migrations 及初始化必要資料；其他環境不應想當然視為已部署。
- **Quartz**：每日、每週、每月、每年統計工作；API 也提供統計相關讀取。不是獨立的 worker service。

#### 一次受保護的寫入請求

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API
    participant H as Handler
    participant D as PostgreSQL
    participant O as OTLP receiver
    C->>A: POST /api/expenditures and Bearer token
    A->>A: Authenticate and validate request
    alt Unauthenticated or invalid
        A-->>C: 401 or validation 400
    else Valid authenticated request
        A->>H: MediatR command with user context
        H->>D: Check ownership and save data
        D-->>H: Result
        H-->>A: Domain result
        A-->>C: HTTP response
    end
    A-->>O: Traces, metrics and safe logs via OTLP
```

認證與資料授權是兩層：JWT 驗證失敗攔截在 API；已登入不代表可存取別人的資料。請勿把 token、真實帳務內容、帳號或 exception stack trace 寫入公開報告。

## 使用技術
| 類別 | 技術 | 版本 |
|------|------|------|
| 運行時 | .NET | 10.0.16 LTS / SDK 10.0.405 |
| ORM | Entity Framework Core | 10.0.16 |
| DB driver / provider | Npgsql / Npgsql EFCore | 10.0.4 |
| Schema naming | EFCore.NamingConventions | 10.0.1 |
| 資料庫 | PostgreSQL | 17.12 |
| CQRS | MediatR | 12.5.0 |
| 驗證 | FluentValidation | 12.0.0 |
| 可觀測性 | OpenTelemetry | Hosting 1.13.1、OTLP Exporter 1.15.3（其他 instrumentation 見 central props） |
| 排程 | Quartz | 3.15.1 |
| 驗證測試 | xUnit / coverlet | 2.9.3 / 6.0.4 |
| ID 生成 | Ulid | 1.4.1 |
| API 文檔 | Swashbuckle | 9.0.6 |

版本權威來源：[`Directory.Packages.props`](BookKeeper/BookKeeper/Directory.Packages.props)、[`global.json`](BookKeeper/BookKeeper/global.json)、[API Dockerfile](BookKeeper/BookKeeper/BookKeeper.Api/Dockerfile) 與 [monitoring Compose](monitoring/compose.yml)。只在已確認適用的範圍更新版本。

## 專案結構
```
BookKeeper/BookKeeper/
├── BookKeeper.Api/          # API 主專案
│   ├── Features/            # 功能切片（VSA）
│   │   ├── Labels/          # 標籤管理 CRUD
│   │   ├── Incomes/         # 收入管理 CRUD
│   │   └── Expenditures/    # 支出管理 CRUD
│   ├── Entities/            # 領域實體
│   ├── Database/            # EF Core DbContext + Configurations
│   ├── Contracts/           # API Request/Response DTO
│   ├── Endpoints/           # IEndpoint 介面定義
│   ├── Shared/              # Result Pattern + Error
│   ├── Middleware/          # 全域異常處理
│   └── Migrations/          # EF Core Migrations
├── BookKeeper.Api.Tests/    # xUnit 與整合測試
├── Directory.Build.props    # 共同 target framework / compiler checks
├── Directory.Packages.props # 集中 NuGet 版本
├── global.json              # SDK 版本
├── docker-compose.yml       # Docker Compose 配置
└── BookKeeper.sln           # 解決方案檔

harness/                     # 共同本機/CI 的驗證命令與 smoke compose
monitoring/                  # 可選的本機監控/告警/DR/security Harness
.github/workflows/           # GitHub Actions CI
my-ai-swarm/                 # AI Copilot 記憶系統
├── project-memory.md        # 專案決策日誌與架構約束
├── copilot-service-memory.md# Features/Endpoints/Handlers 映射
├── QUICK-REFERENCE.md       # 快速參考指南
├── procedures/              # 工作流程文檔
└── decisions/               # 架構決策記錄
```

## 快速開始

### 前提需求
- .NET 10 SDK
- Docker Desktop（推薦）
- PostgreSQL Client（可選）

使用 Bash/WSL，確認 `dotnet --version`（在 `BookKeeper/BookKeeper` 下）與 `docker compose version`；若使用 Windows PowerShell，請改用當地 shell 的環境變數語法。需要 Python 3 與可執行 venv/pip 以跑完整 Harness。

### 使用 Docker（推薦）
1. 啟動完整開發環境：

```bash
# 用受保護環境變數或 user-secrets 提供至少 32 bytes JWT key，勿提交實際值
export Jwt__Key="$(openssl rand -hex 32)"
cd BookKeeper/BookKeeper
docker compose up --build
```

2. 訪問服務：
   - **API**: http://localhost:9000
   - **Swagger UI**: http://localhost:9000/swagger
   - **Aspire Dashboard** (OpenTelemetry): http://localhost:18888
   - **PostgreSQL**: `127.0.0.1:5432`，使用本機開發設定（帳密請自行設定，不在文件中列出）

### 本地執行（不使用 Docker）
1. 設定連線字串：
   - 設定環境變數 `ConnectionStrings__Database` 與 `Jwt__Key`（至少 32 bytes），或用 .NET user-secrets。
   - 僅使用本機開發資料庫；不可將正式憑證提交至 Git。

2. 設定環境變數或 user-secrets（以下只使用安全佔位字元，勿將真實值存入 Git）：

```bash
cd BookKeeper/BookKeeper
export Jwt__Key="$(openssl rand -hex 32)"
export ConnectionStrings__Database='<LOCAL_DEV_CONNECTION_STRING>' # 請先替換為自己的 local-only 設定
export ASPNETCORE_ENVIRONMENT=Development
dotnet run --project BookKeeper.Api/BookKeeper.Api.csproj
```

如需單獨執行建置，從上述工作目錄執行 `dotnet build BookKeeper.Api/BookKeeper.Api.csproj`。

Development 啟動會自動套用資料庫 migrations；確認連線指向自己的開發資料庫。其他環境不得未經評估直接套用。

## 開發驗證

本機與 GitHub Actions 共用 [Harness 驗證入口](harness/README.md)：`./harness/verify.sh quick` 執行 .NET 檢查，`./harness/verify.sh smoke` 執行 PostgreSQL API 測試。

### 完整 Harness / CI

從 repo 根目錄執行（使用 Bash、Python 3、Docker Compose v2、.NET 10 SDK；測試資料均為隔離合成資料）：

```bash
./harness/verify.sh quick
./harness/verify.sh coverage
./harness/verify.sh smoke
./harness/verify.sh observability
./harness/verify.sh negative
./harness/verify.sh health
./harness/verify.sh monitoring
./harness/verify.sh disaster-recovery
./harness/verify.sh performance
./harness/verify.sh security
./harness/verify.sh security-audit
```

CI 以實際 PR merge result 執行上述入口，API coverage 至少 80%；不以單次延遲作正式 SLA。安全盤點涵蓋 NuGet、容器 runtime、build inputs 與隔離回滾限定的舊版 images，不承諾零漏洞；若掃描器不可用則失敗。詳見 [Harness](harness/README.md) 與 [Monitoring、告警、安全與復原操作](monitoring/README.md)。監控使用免費自架開源工具，依文件啟停、不開放公網或匿名 Grafana；故障演練不通知外部服務。

### 選用的 Observability / Monitoring

開發 Compose 將 OTLP 資料送入 Aspire。另一份獨立 monitoring Compose 提供 Grafana/Prometheus 告警與健康監控，不需雲端帳號或額外費用。

```mermaid
flowchart LR
    API["API / OTLP exporter"] --> Collector["OTel Collector"]
    Collector --> Aspire["Aspire: traces / logs"]
    Collector --> Prom["Prometheus: HTTP metrics"]
    Probe["Blackbox exporter"] -->|HTTP health| API
    Probe --> Prom
    Prom --> Grafana["Grafana dashboard"]
    Prom --> AM["Alertmanager"]
    AM --> Receiver["Local receiver"]
```

- Prometheus 的業務 HTTP metrics 排除 health traffic，Grafana 顯示 API rate、5xx ratio、P95、live/ready；無流量不是零延遲。Blackbox 狀態反映 HTTP probes。
- Collector 將 trace/logs 傳入本機 Aspire，監控只聚合必要的 metrics labels。Security Harness 檢驗私密 sentinel 未洩漏，但不能代替完整正式資安評估。
- 告警包含 API unreachable、DB not ready、5xx/P95 與 scrape missing；低流量條件防誤警。通知僅送內部測試 receiver；同主機停電不能靠同主機自我告警。
- 本機啟停、隨機 loopback port 查詢、資源限制、資料保留、告警 runbook 皆見 [監控文件](monitoring/README.md)。不要將測試用 Compose 暴露至公網或接正式資料。

### CI / PR 工作流程

1. 從受保護的 `main` 建功能分支；走相關 unit/smoke/monitoring Harness。
2. 開 PR、等待 CI `PR merge result`（GitHub 預計合併的 checkout）與 Codex review，修正問題後重跑。
3. 確認最新 commit 的檢查及 reviewer feedback；由維護者核准合併。main push 再跑 CI/Publish（不是部署）。
4. 分析 coverage、performance、security audit artifacts；報告 scanner unavailable 或殘留 findings，不能以綠燈等同全部安全。

### .NET 10 升級與資料庫安全

PostgreSQL 仍使用 17.12；此次維持既有 schema/migrations，不針對正式資料執行 migration。完整 DR Harness 以真實前一版 .NET 8 source + 對應 SDK 8.0.428（並排安裝、只於臨時 archive 精確選用）與 runtime 8.0.34 container 建立舊版 synthetic DB，驗證升級、備份/新儲存復原、舊 API rollback 與重新升級，持久化引擎不降版。如執行 DR，需額外安裝 .NET SDK 8.0.428；過時 .NET 8 SDK/runtime 僅供隔離回滾演練、不可作為日常/正式環境。正式切換前依 runbook 備份並驗證還原，回滾為臨時應變，盡快恢復受支援的 .NET 10。

## 資料庫管理

### Migration 操作

從根目錄執行；先安裝或更新對應 EF Core 10.0.16 CLI tool（僅需本機免費工具）：

```bash
dotnet tool install --global dotnet-ef --version 10.0.16
# 已安裝時改用 dotnet tool update --global dotnet-ef --version 10.0.16
```

有兩個 DbContext 時須指定 `--context ApplicationDbContext` 或 `--context ApplicationIdentityDbContext`。實際操作前備份、確認 migration 檔及 SQL 內容、用隔離 DB 演練。請勿在正式 DB 上直接執行以下範例。

```bash
# 新增 Migration
dotnet ef migrations add {MigrationName} -p BookKeeper/BookKeeper/BookKeeper.Api --context ApplicationDbContext

# 套用 Migration（Development 自動套用）
dotnet ef database update -p BookKeeper/BookKeeper/BookKeeper.Api --context ApplicationDbContext

# 查看 Migration 清單
dotnet ef migrations list -p BookKeeper/BookKeeper/BookKeeper.Api --context ApplicationDbContext

# 移除最後一個 Migration（未套用前）
dotnet ef migrations remove -p BookKeeper/BookKeeper/BookKeeper.Api --context ApplicationDbContext
```

### 連接 PostgreSQL 容器

```bash
docker exec -it bookkeeper.database psql -U postgres -d bookkeeper
```

## API 端點參考

Development Swagger 可查看目前 JSON schema。先以測試帳號註冊/登入，保存回傳 access token，將它放入自己的 HTTP client Authorization Header；下列命令用佔位符，不傳送實際憑證：

```bash
curl http://127.0.0.1:9000/health/live
curl http://127.0.0.1:9000/health/ready
curl -H 'Authorization: Bearer <ACCESS_TOKEN>' 'http://127.0.0.1:9000/api/expenditures?page=1&pageSize=10'
```

實際 token 勿放進 shell history、圖片、PR、log 或公開報告。

### Health（健康檢查）
| HTTP | 端點 | 功能 |
|------|------|------|
| GET | `/health/live` | API 程序可回應（不查 PostgreSQL） |
| GET | `/health/ready` | 確認 PostgreSQL 可執行唯讀 SELECT 1；不可用時回 503 |

只回傳 `Healthy` / `Unhealthy`，無敏感詳細資料。部署探針應分別使用 live / ready，避免資料庫故障導致不必要的 API 重啟。[本機及 CI 驗證方式](harness/README.md#health-checksliveness-與-readiness)。

### Auth（認證）
| HTTP | 端點 | 功能 |
|------|------|------|
| POST | `/api/auth/register` | 註冊帳號、指派 Member 角色並回傳 access/refresh token |
| POST | `/api/auth/login` | 驗證帳密並回傳新的 token pair |
| POST | `/api/auth/refresh` | 驗證 refresh token，過期/無效即清除並輪替新 token |

**說明**:
- JWT Bearer 驗證，Access Token 需放在 `Authorization: Bearer {token}`。
- Refresh Token 採單一活躍策略，新簽發會清除舊值。

### Labels（標籤管理）
| HTTP | 端點 | 功能 |
|------|------|------|
| GET | `/api/labels` | 分頁查詢所有標籤 |
| GET | `/api/labels/{id}` | 查詢單個標籤 |
| GET | `/api/labels/incomes` | 查詢收入類標籤 |
| GET | `/api/labels/expenditures` | 查詢支出類標籤 |
| POST | `/api/labels` | 建立標籤 |
| PUT | `/api/labels/{id}` | 更新標籤 |
| DELETE | `/api/labels/{id}` | 軟刪除標籤 |

**Request 範例** (POST):
```json
{
  "name": "薪資",
  "isIncome": true
}
```

### Incomes（收入管理）
| HTTP | 端點 | 功能 |
|------|------|------|
| GET | `/api/incomes` | 分頁查詢收入記錄 |
| GET | `/api/incomes/{id}` | 查詢單筆收入 |
| POST | `/api/incomes` | 建立收入記錄 |
| PUT | `/api/incomes/{id}` | 更新收入記錄 |
| DELETE | `/api/incomes/{id}` | 刪除收入記錄 |

**Request 範例** (POST):
```json
{
  "incomeName": "兼職收入",
  "amount": 1000.00,
  "incomeDateOnUtc": "2025-12-01",
  "labelId": "l_01J9KT..."
}
```

### Expenditures（支出管理）
| HTTP | 端點 | 功能 |
|------|------|------|
| GET | `/api/expenditures` | 分頁查詢支出記錄 |
| GET | `/api/expenditures/{id}` | 查詢單筆支出 |
| POST | `/api/expenditures` | 建立支出記錄 |
| PUT | `/api/expenditures/{id}` | 更新支出記錄 |
| DELETE | `/api/expenditures/{id}` | 刪除支出記錄 |

**Request 範例** (POST):
```json
{
  "paymentName": "晚餐",
  "amount": 200.00,
  "paymentDateOnUtc": "2025-12-01",
  "labelId": "l_01J9KT..."
}
```

## 錯誤處理
專案使用 **Problem Details** 標準與自訂例外處理器（`BookKeeper.Api/Middleware`）來一致回傳驗證錯誤與內部錯誤。

### 錯誤回應格式
```json
{
  "type": "https://tools.ietf.org/html/rfc7231#section-6.5.1",
  "title": "One or more validation errors occurred.",
  "status": 400,
  "errors": {
    "Amount": ["Amount must be greater than 0"]
  }
}
```

## AI Copilot 工作流程

BookKeeper 專案配置了完整的 AI Copilot 協作系統，支援 GitHub Copilot 與 Subagent 工作流程。

### 記憶系統文檔

| 文檔 | 用途 |
|------|------|
| [project-memory.md](./my-ai-swarm/project-memory.md) | 專案決策日誌、架構約束、命名約定 |
| [copilot-service-memory.md](./my-ai-swarm/copilot-service-memory.md) | Features/Endpoints/Handlers 完整映射 |
| [QUICK-REFERENCE.md](./my-ai-swarm/QUICK-REFERENCE.md) | 常用指令、快速檢查清單 |
| [WORKFLOW_ROUTES.md](./my-ai-swarm/procedures/WORKFLOW_ROUTES.md) | 任務複雜度判斷與角色路由 |

### 工作流程

根據任務複雜度，系統會自動選擇適當的流程：

| 任務類型 | 流程 | 參與角色 | 預計工時 |
|---------|------|---------|---------|
| Bug 修復 | 流程 C | Developer → QA → Memory | 1-2 天 |
| 新增 Feature | 流程 B | Architect → Developer → QA → Memory | 3-5 天 |
| 新增 Entity + CRUD | 流程 A | Architect → Impact → Developer → QA → Memory | 1-2 週 |

### 開始開發

1. 查閱 [project-memory.md](./my-ai-swarm/project-memory.md) 了解架構約束
2. 使用 [FEATURE_TEMPLATE.md](./my-ai-swarm/procedures/FEATURE_TEMPLATE.md) 規劃新功能
3. 遵循 [QUICK-REFERENCE.md](./my-ai-swarm/QUICK-REFERENCE.md) 的檢查清單
4. 完成後更新決策日誌

## 開發指南

### 新增 Feature 標準流程

1. **規劃階段**（Architect）
   - 確認需求清晰
   - 決定 Domain 分類
   - 設計 API 端點

2. **實作階段**（Developer）
   - 建立 Entity（若需要）+ EF Configuration
   - 建立 Feature 檔案（Command/Query + Validator + Handler + Endpoint）
   - 建立 Contracts（Request/Response）
   - 執行 Migration

3. **測試階段**（QA Reviewer）
   - 本地測試成功場景
   - 驗證錯誤處理
   - 檢查 OpenTelemetry Traces

4. **記錄階段**（Memory Manager）
   - 更新 `project-memory.md` 決策日誌
   - 更新 `copilot-service-memory.md` Feature 映射

詳細流程請參考 [FEATURE_TEMPLATE.md](./my-ai-swarm/procedures/FEATURE_TEMPLATE.md)

## 參考資源

- [.NET 10 文檔](https://learn.microsoft.com/en-us/dotnet/core/whats-new/dotnet-10)
- [Entity Framework Core](https://learn.microsoft.com/en-us/ef/core/)
- [MediatR](https://github.com/jbogard/MediatR/wiki)
- [FluentValidation](https://docs.fluentvalidation.net/en/latest/)
- [Vertical Slice Architecture](https://www.jimmybogard.com/vertical-slice-architecture/)
- [OpenTelemetry .NET](https://opentelemetry.io/docs/instrumentation/net/)

## 授權
授權條款以 repository 實際 LICENSE 檔為準；若未提供，不應推定為特定開源授權。

---

**最後更新**: 2026-12-24  
**專案狀態**: ✅ Active Development  
**維護者**: GitHub Copilot + AI Swarm Agents