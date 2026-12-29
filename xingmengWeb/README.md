# 星梦 Web（xingmengWeb）统一商业后端与零阉割沙箱

面向桌面 Web、移动 H5、未来新版 APP 及后台管理系统的统一商业级架构。

## 目录结构
- `docs/`：架构基线（`01-ARCHITECTURE.md`）、数据库设计（`02-DATABASE-SCHEMA.md`）、API/SSE 与沙箱协议（`03-API-AND-SSE-SPEC.md`）、开发验收进度（`PROGRESS.md`）以及导出的 `openapi.json`。
- `infra/`：Docker Compose（PostgreSQL 16 + `pgvector` + Redis 7 + 可选 MinIO）与本地 Qwen-Image2 / ComfyUI workflow 模板。
- `backend/`：Python 3.12 + FastAPI + SQLAlchemy 2.0 Async + Alembic + ARQ Worker 核心后端。
- `sandbox/`：独立跨源零阉割渲染沙箱（`frame.html` + `XingmengBridge v1` + `host-demo.html`）。

## 快速启动（Windows PowerShell）

```powershell
# 1. 启动 PostgreSQL 16 (pgvector, :5433) 与 Redis 7 (:6380)
cd C:\project\xingmengAPP\xingmengWeb\infra
docker compose up -d

# 2. 执行数据库迁移并初始化默认种子数据
cd C:\project\xingmengAPP\xingmengWeb\backend
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m app.seed

# 3. 启动 API 服务 (Swagger 文档: http://127.0.0.1:8000/docs)
.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000 --reload

# 4. 启动 ARQ 异步 Worker（记忆抽取 & 本地生图队列）
.\.venv\Scripts\arq.exe app.worker.WorkerSettings
```

## 质量门禁命令

```powershell
cd C:\project\xingmengAPP\xingmengWeb\backend
.\.venv\Scripts\ruff.exe check app tests
.\.venv\Scripts\pyright.exe
$env:TEST_DATABASE_URL = "postgresql+asyncpg://xingmeng:xingmeng_dev_pass@127.0.0.1:5433/xingmeng_web_test"
.\.venv\Scripts\pytest.exe -v
```
