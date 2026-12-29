# 星梦 Web（xingmengWeb）分阶段开发路线图与验收总账（PROGRESS）

> **长任务推进规则**：每完成一个切片（Slice），必须在本文件勾选对应项，并执行强制门禁：
> 1. `ruff check app tests`（0 lint 错误）
> 2. `pyright`（类型检查 0 报错）
> 3. `pytest -v`（单元测试 + 集成测试 + 真实 ST 角色卡 PNG 导入全绿）

---

## 里程碑 M0：工程脚手架、基础设施与数据库基线
- [x] **M0.1 基础设施编排** (`infra/docker-compose.yml`, `infra/init-pg.sql`, `infra/env/.env.example`, `infra/workflows/`)
  - PostgreSQL 16 (`pgvector/pgvector:pg16`) + Redis 7 + MinIO 一键编排与本地 Qwen-Image2 (`qwen.json`, `edit1.json`) / ComfyUI (`comfy-workflow.example.json`) 模板
- [x] **M0.2 Python 后端脚手架与质量门禁** (`backend/pyproject.toml`, `backend/app/config.py`, `backend/app/main.py`, `backend/app/db/`)
  - FastAPI 入口、统一 `AppError` 错误封装、`/health`、`.venv` 依赖安装、`ruff` + `pyright` + `pytest-asyncio` 门禁通过
- [x] **M0.3 全站核心数据库 ORM & Migration 001** (`backend/app/db/models.py`, `backend/alembic/versions/001_initial_schema.py`)
  - 覆盖 8 大域、21 张核心表、GIN 索引与 `pgvector` 兼容类型装饰器

---

## 里程碑 M1：核心闭环（鉴权 + 角色卡/开局页 + 多厂商/本地LLM流式对话 + 记忆L0-L4 + 剧场共用）
- [x] **M1.1 账号、JWT 鉴权与钱包初始化** (`modules/auth/`, `modules/billing/service.py`)
  - 注册自动初始化星尘钱包、Refresh Token 轮换与吊销、主题偏好、RBAC 管理员鉴权
- [x] **M1.2 角色卡、零清洗开局页与真实 ST 导入** (`modules/cards/st_parser.py`, `modules/cards/router.py`)
  - 经典 ST 卡 + 原生剧场卡 CRUD、零清洗 `opening_html` 字节级无损往返、世界书与卡级 MOD、自动扫描 `has_inline_cot`
  - 已使用 `D:\AIproject\roleCard\Chinese\ChubCN\` 下真实 ST PNG 角色卡（含《修仙之路 91k token 超重世界书》《无职转生 RPG》《樱岛麻衣》）实测导入通过
- [x] **M1.3 多厂商 + 本地 LLM 路由层** (`modules/ai/providers.py`)
  - `OpenAICompatAdapter`（统一中转）、`LocalOpenAIAdapter`（本地 vLLM/Ollama 独立并发信号量）、5 大原生直连插槽（Gemini / Anthropic / DeepSeek / Qwen / xAI）
- [x] **M1.4 树状会话、剧场共用存档与 SSE 流式对话** (`modules/stories/router.py`, `modules/ai/composer.py`)
  - 会话创建、SSE 流式对话、节点重写（`revision+1` 原地覆盖，严格不做 Swipe）、`theater ↔ reading` 无缝切换、剧场道具揭示直连 `knowers[]`
  - Prefix Cache 友好 Prompt 组装器：自动剥离历史 `<details>` 状态块，展示轨 `raw_content` 100% 原样保留
- [x] **M1.5 五层记忆系统核心流水线（L0–L4）与 ARQ Worker** (`modules/memory/`, `app/worker.py`)
  - 同步状态解析、`user_edit` 最高优先级保护、规则一致性校验（着装/地点跳变 + `knowers[]` 越界）
  - 混合检索（实体倒排 + 关键词 + 必带高权项 + `cooldown` 防复读 + `pgvector`）
  - 分支/重写版本戳防污染（`expected_revision` 不匹配自动丢弃）+ `quote_ref` 原文回查防抽取幻觉

---

## 里程碑 M2：星梦核心特色与商业化闭环
- [x] **M2.1 星轨分叉树与写时复制分支记忆视图** (`modules/stories/router.py`, `modules/memory/engine.py`)
  - 任意历史 `turn_id` 创建平行分支、分支切换、星轨分叉图接口、沿祖先链精确隔离记忆
- [x] **M2.2 「预检 Preflight」思维链检查系统** (`modules/preflight/engine.py`)
  - 静态宪章 + 情感向 / 悬疑推理 / 群像 3 套官方模板 + 规则筛选器 + M2 双阶段写作备忘 + 超时熔断静默降级 + 与卡内 `<think>` 默认共存策略 + 透视镜接口
- [x] **M2.3 星尘双轨不可变账本与精准 Token 结算** (`modules/billing/service.py`)
  - 区分 `cached_input_tokens` 精准扣费、乐观锁并发预冻结（15 并发压测零超扣）
- [x] **M2.4 本地 Qwen-Image2 (`ai-stack-jobs-v1`) + ComfyUI 自动兜底生图与「定格此幕 CG」** (`modules/media/`)
  - `AiStackImageAdapter`（Durable Resumable：已有 `upstream_job_id` 时只读轮询绝不重发 POST）+ `ComfyWorkflowAdapter` 自动兜底 + 全部失败 100% 解冻退还星尘

---

## 里程碑 M3：AI 5 步制卡、成书、消费级消息中心、后台管理与零阉割沙箱验收
- [x] **M3.1 AI 5 步制卡工坊与 12 素材一致性审核** (`modules/media/router.py`)
  - 5 步草稿、批量 12 素材包（6 立绘 + 3 背景 + 3 CG）、单张启用切换、创作者 100% 热度返还核销
- [x] **M3.2 星梦成书、社区互动与消费级聚合消息中心** (`modules/social/router.py`)
  - 分支冻结成书（3 样式）+ HTML 导出 + 社区发布、评论评分、点赞收藏、3 瓷砖聚合未读通知
- [x] **M3.3 后台管理系统（Admin Console）全套 API** (`modules/admin/router.py`)
  - LLM / 本地 LLM / 本地生图路由管理、角色卡审核、用户人工调账、冻结单释放、缓存命中率总览、强制 `admin_audit_logs`
- [x] **M3.4 零阉割渲染沙箱 (`sandbox/`) 与 Playwright 跨源真浏览器验收** (`sandbox/frame.html`, `sandbox/host-demo.html`)
  - 跨源双端口真浏览器验证通过：`opening_h=276px`, `turn_h=225px`, `xm:start_story` & `xm:send_message` & `triggerSlash` 100% 生效，`isolated=True`, `console_errors=0`

---

## 执行登记表

| 切片编号 | 状态 | 完成日期 | 门禁结果（ruff / pyright / pytest / playwright） | 备注 |
|---|---|---|---|---|
| Docs 基线 | DONE | 2026-12-25 | N/A | 4 份架构基线文档落盘 |
| M0–M3 全量后端 | DONE | 2026-12-25 | `alembic(002 PG16): 0` / `ruff: 0` / `pyright: 0` / `pytest(real PG16): 16 passed` | 56 路由 `openapi.json` 导出、Live Uvicorn + PG16 + Redis 7 `/ready` 双活冒烟通过、幂等种子数据就绪 |
| M3.4 零阉割沙箱 | DONE | 2026-12-25 | `Playwright E2E: PASS (console_errors=0, isolated=True)` | 跨源开局页与动态回复状态栏全交互验收通过 |
| Admin v1–v4 迭代 | DONE | 2026-12-25 | `alembic(003 PG16): 0` / `ruff: 0` / `pyright: 0` / `pytest(real PG16): 17 passed` / `Playwright ADMIN_V4_OK` | 后台 6 面板、APP 灰度发布与维护开关、数据运维体检上线 |
| M4–M6 全栈商业化闭环 | DONE | 2026-12-25 | `alembic(004 PG16): 0` / `ruff: 0` / `pyright: 0` / `pytest(real PG16): 18 passed` / `OpenAPI: 117 routes` / `Playwright M4_M6_FULLSTACK_OK` | 统一图片上传、真实 ARQ 队列与 ComfyUI 轮询、维护网关/限流/敏感词/账号注销、CardMod 真实挂载、BYOK+SSRF、原生 Anthropic/Gemini 适配器、标签/Banner/风控/订单 8 面板后台全部验收通过 |

---

## 里程碑 M4（P0 上线必补）：全栈真接线、存储/异步/安全基线与工程加固

> **目标**：打通 Web5 与后端的所有核心真链路，补齐上线前必须具备的对象存储、真实异步任务、合规安全与后台已有能力闭环，消除所有假接线与生产阻断项。

- [x] **M4.1 对象存储（S3/MinIO + 本地持久化兜底）与统一媒体上传服务** (`E-01`)
  - 提供 `POST /api/v1/uploads/image`（MIME/魔数/大小校验 + 本地 `/uploads/*` 持久化或 S3 转存）
  - 补齐用户头像、角色卡封面、AI 制卡原画上传，以及 ST PNG 导入时自动提取并持久化封面图
- [x] **M4.2 真实 ARQ 异步引擎与生图/记忆管线落地** (`E-02`, `E-08`)
  - `main.py` `lifespan` 初始化 ARQ Redis 连接池；`chat_stream` 结束后真正入队 `extract_turn_memory_job`（支持小模型抽取 L2 事实 / L3 伏笔 / L4 摘要）
  - `freeze-cg` 与 `generate-pack` 支持 `execute_inline=False` 异步入队与前端轮询 `/api/v1/image-jobs/{job_id}`
  - 修正 `AiStackImageAdapter` 按 `provider.timeout_sec` 退避轮询、补齐 `ComfyWorkflowAdapter` `/history` 轮询与图片转存、新增 ARQ `cron_jobs` 自动释放超时 `WalletHold`
- [x] **M4.3 安全、限流、防刷与合规最小闭环** (`E-03`, `E-04`, `E-05`, `E-06`, `E-09`, `E-10`)
  - 新增 `maintenance_mode` 全局拦截中间件（放行健康检查、`/app/check-update`、`/api/admin/v1/*` 与管理员）+ Web5 启动联动维护公告提示
  - 补齐改密（`POST /api/v1/auth/change-password`）、退出登录 UI（`POST /api/v1/auth/logout`）、设备会话列表与踢下线、**账号注销（`DELETE /api/v1/me`）**
  - 引入 Redis/内存双栈滑动窗口限流（登录防爆破、聊天 SSE 单用户并发锁 + 轻量预冻结防负余额、生图限频）
  - 接入基础敏感词库表与发布/评论/昵称/生图 Prompt 文本机审拦截；生产模式强制校验非默认密钥；移除 `admin-web` 默认密码硬编码
- [x] **M4.4 Web5 核心真接线修复（探索 / 聊天 / 剧场 / 存档 / 通知 / 导入 / MOD 生效）** (`F-01`~`F-22`, `B-01`, `B-08`~`B-11`, `B-16`)
  - 新增公开 `GET /api/v1/models` 与 Pro 折扣/权限强校验；Web5 动态渲染模型选择器
  - 修复 `room.js` `X.cardIdx -> X.i` 笔误、修复 `theater.js` `freezeStageCg` 改调 `XM_API.freezeCg`、修复 `app2.js` 创作工坊 `importCard` 改调 `XM_API.importStCard`、修复 `fork()` 回写新 `branch_id`
  - 全量接线：探索页（含 `tag` 过滤）、剧场舞台 `chat/stream` + `stage-action`、聊天室 `PATCH /turns`（编辑/书签）、右侧 Inspector 真记忆/世界书（补齐世界书 `PATCH/DELETE` 与 L4 摘要/删事实 API）、通知中心拉取、星轨图拉取与分支激活、存档删除/归档 API
  - 在 `stories/router.py` 真正将 `enabled_mod_ids` 对应的卡级 `CardMod`（preset / regex / preflight_check）接入 `compose_prompt` 与 `run_preflight`
  - （常规初始化）按需扩充 `seed.py` 精选演示卡与标签/Banner 种子数据以便联调验收
- [x] **M4.5 后台控制台（`admin-web/`）已有能力补齐与体验修复** (`A-01`~`A-06`, `E-10`)
  - 渲染 `analytics.top_cards` 热门卡片榜、`images.workflows` 生图工作流表格与 CRUD 弹窗、`ops.failed_image_jobs` 失败任务明细与一键重试
  - 补齐模型表单缺失字段（`purpose`/`is_pro_only`/`context_window`/`supports_reasoning`）与发版编辑缺失字段（白名单/最低强更/下载链接/SHA256）、状态中文化、平台筛选与筛选重置按钮
  - 全后台列表支持服务端分页（`page`/`limit`/`total`）与审计日志筛选；`admin-web` 接入 Refresh Token 自动续期

---

## 里程碑 M5（P1 商业闭环）：计费支付、商业运营后台与审核风控

> **目标**：补齐完整商业变现（充值/Pro/签到/创作者返还）及同时管控 Web + Android/iOS 的运营与风控能力。

- [x] **M5.1 商业计费、套餐订单与每日签到闭环** (`B-02`, `B-03`, `A-11`, `A-12`, `F-16`)
  - 新增 `billing_plans`、`payment_orders`、`subscription_records`、`user_checkins` 表及 Alembic 迁移
  - 实现下单/模拟与真实支付回调核销（预留 Web 微信/支付宝、iOS IAP、Google Play 通道）、订单查询、退款回收星尘
  - 实现每日签到 API（`POST /api/v1/me/checkin`，幂等防刷）与「我的 → 星尘账单与 Token 明细」真流水展示
  - 升级创作者热度返还门槛为 `SystemConfig` 可配置策略 + 防刷审核
- [x] **M5.2 商业运营位、标签字典与动态参数配置中心** (`A-07`, `A-08`, `A-14`, `B-14`, `B-17`)
  - 新增 `ops_banners`（分端 Web/Android/iOS Banner 轮播与上下线）与 `card_taxonomies`（分类/标签/剧场心情字典）及后台管理面板
  - 基于 `system_configs` 开放全站动态参数配置页（赠送星尘、CG/素材包单价、签到奖励、预检超时等）
- [x] **M5.3 内容风控、举报审核与后台权限细分** (`A-09`, `A-10`, `A-13`, `A-16`, `A-17`, `B-18`)
  - 新增 `content_reports`、`sensitive_words` 表与前端举报入口；后台新增「举报与内容审核」与「敏感词库」管理（评论隐藏/删除、成书下架、MOD 广场审核）
  - 细化 RBAC 角色（`super_admin` / `operator` / `moderator`）+ 后台管理员账号管理 + 单用户全景详情抽屉（流水/会话/生图/强踢下线）
- [x] **M5.4 AI 5 步制卡与创作工坊全链路云端化** (`F-04`, `F-05`, `B-13`, `B-15`)
  - 创作工坊 HTML 编辑器接线 `POST/PATCH/DELETE /api/v1/cards` 与 `GET /api/v1/me/cards`，预览统一复用跨源 `sandbox/frame.html`
  - AI 5 步制卡全量接线 `create/patch/generate-pack/toggle-asset/claim-rebate`，打通 `target_card_id` 绑定与真实 12 素材生成

---

## 里程碑 M6（P2 进阶扩展）：社区广场、BYOK、原生大模型直连与数据增长

> **目标**：完善社区留存生态、高阶玩家 BYOK 能力、多厂商原生协议优化与运营数据分析体系。

- [x] **M6.1 社区动态广场、评论增强与人气榜单** (`B-05`, `B-06`, `B-07`, `F-14`, `F-15`)
  - 新增 `community_posts`、`community_post_comments`、`user_follows` 表及全套 API；社区页接线真实动态流、星梦成书流、关注流与成书导出/删除
  - 增强 `CardComment`（`tag`、`stats_likes`、联查作者信息、重算 `Card.stats_rating_avg`）；补齐日/周/月人气榜与「我的收藏」接口
- [x] **M6.2 BYOK 自有 API、个人资料扩展与创作者剧情透视镜** (`B-04`, `B-12`, `F-11`, `F-17`)
  - 新增 `user_byok_configs` 表（Fernet 加密 + SSRF 内网地址校验），在 `stories/router.py` 支持 BYOK 0 星尘直连路由
  - 扩展 `User.bio` 与 `reading_prefs_json` 多端同步；聊天室为本卡创作者/管理员开放「剧情透视镜」（接 `GET .../inspector`）
- [x] **M6.3 多厂商原生 LLM 适配器与可观测性/趋势看板** (`E-07`, `E-11`, `E-12`, `A-15`)
  - 补齐 `AnthropicNativeAdapter`（Messages API + `cache_control`）、`GeminiNativeAdapter`（GenerateContent）真实原生协议
  - 后台新增 30 日时间序列趋势看板（`GET /api/admin/v1/analytics/timeseries`）；补齐结构化请求日志（`request_id` 透传）与 PG 逻辑备份脚本 (`infra/backup-pg.ps1`)
