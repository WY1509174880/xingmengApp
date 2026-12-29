# 星梦 Web（xingmengWeb）后端与全站技术架构基线 v1.0

> **文档定位**：本文件为 `C:\project\xingmengAPP\xingmengWeb` 从零重构的**唯一架构真相（Single Source of Truth）**。面向商业级桌面 Web、移动 H5 与未来新版 APP 的统一后端，彻底告别旧版 `0.6.8` 多网关叠加的历史包袱。

---

## 1. 架构目标与核心原则

1. **一套统一后端，多端共用**：同时服务 Web 桌面端、移动 H5、未来新版 APP 以及独立后台管理系统（Admin Console）。
2. **模块化单体 + 异步 Worker（Modular Monolith + ARQ Worker）**：前期单仓开发与部署，严格按业务域解耦；LLM 推理、记忆抽取、生图队列与 HTTP 主进程隔离，随时可水平扩展 Worker。
3. **彻底终结动态渲染返工（零阉割原则）**：后端对创作者自定义开局页 HTML 与 AI 回复富文本**一字节不清洗、不篡改，原样存储与透传**；用浏览器级跨源沙箱替代 HTML/CSS/JS 白名单清洗。
4. **成本与轮数解耦**：原生内置五层事件溯源记忆系统 + Prefix Cache 友好排序 + 历史 `<details>` 剥离，第 10 轮与第 200 轮单轮 Token 成本近似持平。
5. **明确排除项（严禁引入）**：
   - 不做多版本 Swipe（`← 1/3 →`），重写仅覆盖当前节点。
   - 不做幕后导演条 / OOC 玩家干预条（系统内部 Preflight 写作备忘对玩家不可见）。
   - 不在“我的”页做全局“我的档案模板”或全局“预设与正则”（全部下沉到角色卡/会话 MOD 维度）。
   - 不在游玩期做“每轮/每 N 轮自动生图”（仅制卡期预生成 12 素材包 + 游玩期玩家主动点击 `✦ 定格此幕 CG`）。

---

## 2. 技术栈定案与本机环境

| 层级 | 选型 | 选型理由 |
|---|---|---|
| **后端语言与框架** | **Python 3.12 + FastAPI + Pydantic v2 + Uvicorn** | AI SDK、Prompt 编排、ComfyUI/Qwen-Image2 JSON 调度、图像处理生态最强；自动生成 `openapi.json` 同步前端类型 |
| **数据访问与迁移** | **PostgreSQL 16 (`pgvector`) + SQLAlchemy 2.0 (Async / `asyncpg`) + Alembic** | 关系数据与向量记忆合一，全异步非阻塞，迁移历史可审计 |
| **缓存与异步队列** | **Redis 7 + ARQ** | 纯原生 `asyncio` 任务队列，与 FastAPI 共享模型与连接池，轻量可控 |
| **对象存储** | **MinIO（本地开发） / 阿里云 OSS 或 Cloudflare R2（生产）** | 统一 S3 协议存储角色卡封面、12 素材包、定格 CG、开局页大文件与成书导出 |
| **HTTP 异步客户端** | **`httpx.AsyncClient`** | 统一承载多厂商 LLM SSE 流式转发与本地生图桥接，严禁使用同步 `requests` |
| **前端与沙箱（预留）** | **TypeScript + Vite**（主站 + 独立渲染沙箱 + Admin 后台） | 通过 `openapi-typescript` 自动消费后端契约 |
| **质量门禁** | **`ruff` + `pyright` (strict) + `pytest-asyncio`** | 长任务开发自动化防漂移护栏；核心集成测试连真实 PG + Redis 运行 |

> **本机已核对环境**：Python `3.12.10`、Node.js `v26.12.1`、pnpm `8.6.2`、Docker `29.9.2`（开发期依赖由 `infra/docker-compose.yml` 一键拉起，包环境兼容 `python -m venv` 与 `uv`）。

---

## 3. 仓库目录规划（Monorepo）

```text
C:\project\xingmengAPP\xingmengWeb\
├─ docs/                          # 架构、Schema、API/SSE、Bridge 与开发进度唯一真相
│  ├─ 01-ARCHITECTURE.md
│  ├─ 02-DATABASE-SCHEMA.md
│  ├─ 03-API-AND-SSE-SPEC.md
│  └─ PROGRESS.md
├─ infra/                         # 基础设施编排与运维模板
│  ├─ docker-compose.yml          # PostgreSQL(pgvector) + Redis + MinIO
│  ├─ workflows/                  # 本地 Qwen-Image2 (ai-stack) & ComfyUI workflow JSON 模板
│  └─ env/.env.example
├─ backend/                       # Python 3.12 + FastAPI 核心后端
│  ├─ pyproject.toml              # 依赖、ruff、pyright、pytest 严格配置
│  ├─ alembic.ini
│  ├─ alembic/versions/           # 数据库迁移脚本
│  ├─ app/
│  │  ├─ main.py                  # FastAPI 入口、生命周期、中间件、异常统一封装
│  │  ├─ worker.py                # ARQ Worker 入口（记忆抽取 / 审计 / 生图 / 通知聚合）
│  │  ├─ config.py                # Pydantic Settings 强类型配置
│  │  ├─ db/                      # AsyncEngine、Session、Base、公共 Mixin
│  │  ├─ shared/                  # 错误码、分页、幂等工具、安全、S3 客户端、Token 估算
│  │  ├─ modules/
│  │  │  ├─ auth/                 # 账号注册登录、JWT+Refresh、Pro权益、RBAC 管理员鉴权
│  │  │  ├─ cards/                # 经典ST卡 + 原生剧场卡 + 自定义开局页 + 世界书 + MOD
│  │  │  ├─ stories/              # 会话、树状星轨分叉、回合 CRUD、节点重写、剧场/原文共用
│  │  │  ├─ ai/                   # LLM Provider 抽象（中转 + 5大原生 + 本地LLM）、Prompt 组装器
│  │  │  ├─ memory/               # L0-L4 五层记忆、一致性校验器、混合检索器、异步抽取/审计
│  │  │  ├─ preflight/            # 预检 Preflight（静态宪章 + M2 双阶段备忘 + M4 审校 + 共存策略）
│  │  │  ├─ media/                # Qwen-Image2 (ai-stack) + ComfyUI 自动兜底、AI 5步制卡12素材、定格CG
│  │  │  ├─ billing/              # 星尘不可变账本、Token精准结算、预冻结/退回、创作者热度返还
│  │  │  ├─ social/               # 星梦成书排版与发布、评论点赞、消费级聚合消息中心
│  │  │  └─ admin/                # 后台管理系统 API（模型算力路由、卡审、账本审计、队列监控）
│  └─ tests/
│     ├─ unit/                    # 纯逻辑单测（Prompt组装、状态解析、一致性规则、Bridge解析）
│     └─ integration/             # 真实 PG + Redis 集成测试（闭环建卡、分叉、扣费幂等、回溯作废）
├─ sandbox/                       # [前端阶段] 独立沙箱子域运行壳（零阉割 iframe + XingmengBridge）
├─ frontend/                      # [前端阶段] Web5 商业主站（桌面 + 移动 H5 响应式）
└─ admin-web/                     # [前端阶段] 独立后台管理系统前端
```

---

## 4. 核心子系统深度架构设计

### 4.1 零阉割动态渲染架构（彻底解决自定义开局页与 AI 富文本不稳定）

**历史教训**：旧版 `0.6.8` 使用 5 套 HTML/CSS/SVG Sanitizer 白名单剔除了 `<script>`、`<form>`、`<button>`、`<input>`、`<canvas>`、`<audio>` 和外链资源，导致创作者卡片永远残缺、反复修补。

**新架构铁律**：
1. **后端零清洗**：
   - `cards.opening_html`（创作者自定义开局页）与 `story_turns.raw_content`（AI 完整输出）**不做任何 HTML/CSS/JS 过滤或转义**，原样落库并通过 REST / SSE 原样下发。
   - **严格双轨分离**：
     - **展示轨（Display Track）**：永远返回 `raw_content`，确保创作者状态栏、仿微信对话框、交互按钮、脚本动画 100% 还原。
     - **模型轨（Prompt Track）**：后端解析器在入库时同步生成 `narrative_text`（剥离 `<details>` / 状态块标签），仅用于喂给下一轮 LLM 历史窗口。
2. **浏览器级跨源隔离替代代码阉割**：
   - 主站域：`https://xingmeng.app`（本地 `http://localhost:5173`）
   - 渲染沙箱域：`https://sandbox.xingmeng.app`（本地 `http://localhost:5174`，无主站 Cookie/Token）
   - 沙箱内允许完整的 `allow-scripts allow-forms allow-modals allow-popups` 及任意 `<style>` / `<script>` / `<canvas>` / `<audio>` / 外部图床 CDN；浏览器同源策略天然隔离主站凭证与主 DOM，**安全与创作者自由兼得**。
3. **统一通信桥（`XingmengBridge`）与流式防闪烁**：
   - 沙箱壳自动注入轻量 `XingmengBridge`（见 `03-API-AND-SSE-SPEC.md` 第 4 节）：`ResizeObserver` 自动同步高度、深浅主题变量同步、标准化回传 `startStory` / `sendMessage` / `stageAction`（兼容酒馆/风月常见 `triggerSlash` 与 `postMessage`）。
   - **Two-Phase 流式挂载**：AI 流式吐字中遇到纯文本直接主 DOM 渲染；检测到未闭合 HTML 块（如 `<div` / `<details` / `<style`）先以轻量流式占位展示，闭合瞬间或 `turn_done` 时一次性挂载原生沙箱 iframe，消除重绘闪屏。

---

### 4.2 原生剧场与长篇阅读融合 + 星轨分叉树

- **双形态共用同一棵存档树**：
  - 每个 `story_turns` 节点同时包含：
    - `narrative_text`（长篇阅读正文）
    - `raw_content`（完整富文本）
    - `stage_state_json`（原生剧场演出状态：背景图键、立绘与表情槽、CG 覆盖层、**私密道具与揭示状态**、BGM 键）
  - 玩家在「全屏剧场舞台」与「展开原文（三栏长篇阅读）」之间无缝切换，共享同一 `session_id` / `branch_id`，**零同步延迟**。
- **信息不对称玩法与记忆引擎直连**：
  - 剧场中玩家持有未出示道具（如《末班车前》的车票夹）时，系统将该事实写入 L2 `memory_facts`，且 `knowers = ['player']`。
  - 玩家点击「出示道具」或在自由输入中主动提及后，触发状态更新：`knowers` 追加角色 ID（如 `['player', 'lin_wan']`），同时更新 `stage_state_json` 触发惊讶立绘/CG 演出与剧情转折。
- **星轨分叉与节点重写**：
  - 分支（`story_branches`）记录 `fork_from_turn_id` 与 `head_turn_id`。
  - **写时复制（Copy-on-Read / Event-Sourced）**：获取某分支当前记忆视图时，沿分支祖先链追溯到根；子分支只增量写入分叉后的新节点和状态，分叉瞬间 O(1) 耗时。
  - **节点重写**：仅覆盖当前 `turn_id`（递增 `revision` 版本号），立刻作废该轮派生的旧 L1/L2/L3 记忆并重新触发抽取，不做多版本 Swipe。

---

### 4.3 五层事件溯源记忆系统（`modules/memory`）

完整吸纳《星梦记忆系统设计稿》与 `0.6.8` 实战经验：

| 层级 | 名称 | 职责与硬规则 |
|---|---|---|
| **L0** | `TurnLog` (`story_turns`) | 原文日志，只追加（重写时更新当前行并递增 `revision`）；存储完整 `raw_content`、剥离状态块后的 `narrative_text`、`state_block_raw`、`stage_state_json`、`preflight_memo_json` |
| **L1** | `StateSnapshot` | 每轮每名在场角色一份完整槽位快照（着装/首饰/姿势/位置/随身物/一句话情绪/卡自定义数值）；记录 `source`（`parsed` / `inferred` / `user_edit`），**`user_edit` 最高优先级，后台不得覆盖** |
| **L2** | `FactLedger` | 原子化事实（≤40字），含 `knowers[]`（知情者隔离）、`quote_ref`（**写入前必须原文字符串回查匹配，防幻觉**）、`importance(1-5)`、`status(active\|superseded\|retracted)`、`embedding` |
| **L3** | `Thread`（伏笔账） | 生命周期 `open → hinted → due → resolved / abandoned`；来源覆盖抽取器、创作者预埋、玩家手钉；`open` 常驻一句话不被摘要吞掉，`due` 附柔性回收提示 |
| **L4** | `SummaryNode` + `RelationMatrix` | 场景摘要**直出原文，禁止摘要的摘要**；章节摘要由场景摘要 + 高权事实合成，带 `fact_refs` 回指针和覆盖校验；不写服饰状态防冲突；维护角色对 `(A, B)` 关系矩阵 |

- **Prompt 组装顺序（Prefix Cache 优先，支持模式切换）**：
  1. **静态前缀区（高缓存命中）**：系统提示 + 角色卡核心设定 + 静态宪章 + 卡级预设 + 常驻世界书
  2. **慢变记忆区**：L4 章节与场景摘要 + L3 开放伏笔一句话 + 在场角色关系矩阵
  3. **块滚动纯正文窗口**：最近若干轮**剥离状态块后的纯正文**；每 K 轮（默认 8 轮）整块折叠并触发 L4 摘要，折叠前前缀纯追加，稳定吃满 Prefix Cache
  4. **快变动态区**：L2 混合召回事实（实体/地点倒排 + BM25 + `pgvector` + 必带高权项 - `cooldown` 复读降权）+ L1 最新状态快照 + 本轮一致校验纠正备注 + Preflight 写作备忘 + 玩家本轮输入
- **异步防分支污染机制**：
  - 每轮主对话结束，ARQ 投递异步任务（抽取 L2/L3/关系、边界摘要、每 K 轮审计）时，**强制绑定 `(branch_id, turn_id, turn_revision)`**。
  - 任务写入落库前，在事务中核对 `story_turns.revision == job.turn_revision` 且该节点仍在当前分支有效路径上；若玩家已回溯或重写，**直接丢弃结果**。

---

### 4.4 「预检 Preflight」思维链检查系统（`modules/preflight`）

1. **架构拆分**：
   - **静态宪章**：不依赖动态数据的规则（不替玩家说话、保持人称视角、格式契约、禁用句式），放静态前缀，0 增量成本。
   - **动态核对（M2 双阶段预检，推荐默认）**：先用纯规则按本轮实体/场景/伏笔状态筛选被触发的检查项；再调轻量小模型（或本地 LLM）读取 L1/L2(`knowers[]`)/L3，输出 ≤250 token 的**「写作备忘 JSON」**（只给约束，不代写台词）。
   - **M4 后置审校（严格模式）**：生成后规则校验 + 快速审校，仅在命中 `hard` 冲突（服饰/首饰无故跳变、知情越界、抢话）时触发一次重试。
2. **铁律降级**：
   - 预检超时（默认 `2.0s`，后台可调）或模型拒答/异常时，**静默跳过，直接回退为纯宪章进入主模型，绝不阻塞玩家对话**。
3. **与卡内自带 `<think>` COT 共存**：
   - 卡导入/创建时自动检测是否内置 COT 指令与隐藏正则；默认 **`coexist`（共存模式）**：保留卡内 COT，平台预检仅启用卡内看不到的 3 类（L1 记忆连续性、L2 `knowers[]` 知情边界、玩家控制权），防止双重计费。同时支持 `takeover`（接管）与 `enhance`（增强 M4）。
4. **MOD 化与极简交互**：
   - 挂在角色卡/会话 MOD 抽屉中，玩家仅见 3 档开关：**`关闭 / 标准预检 (M2) / 严格模式 (M2+M4)`**（可选配置严格模式为 Pro 权益）。
   - 首批内置 3 套官方卡类型模板：**情感向 / 悬疑推理 / 群像**，创作者可增删自定义检查项。

---

### 4.5 多厂商 LLM + 本地 LLM 统一路由层（`modules/ai`）

业务层只依赖统一的 `BaseLlmAdapter` 抽象接口与标准内部事件流：
- `reasoning_delta(text)` / `text_delta(text)` / `usage(input_tokens, cached_input_tokens, output_tokens, reasoning_tokens)` / `done` / `error`。

| `provider_type` | 状态 | 核心适配能力 |
|---|---|---|
| `openai_compat` | **M1 首发实现** | 统一 OpenAI 兼容中转网关，支持全模型快速上线与 `stream_options.include_usage` |
| `local_openai` | **M1 同步预留** | 直连本地 **vLLM / SGLang / Ollama / LM Studio**，支持独立并发信号量与长超时，适合跑免费记忆抽取/预检小模型 |
| `gemini_native` | 适配器插槽预留 | 原生 Context Caching、安全过滤档位、`thought` 块分离 |
| `anthropic_native` | 适配器插槽预留 | 原生 `cache_control: {"type": "ephemeral"}` 精准锚定 Prefix Cache |
| `deepseek_native` | 适配器插槽预留 | 原生 `reasoning_content` 与 `prompt_cache_hit_tokens` 精确结算 |
| `qwen_native` | 适配器插槽预留 | 阿里云 DashScope 原生接口与缓存计费 |
| `xai_native` | 适配器插槽预留 | xAI Grok 原生接口 |

---

### 4.6 本地 Qwen-Image2 + ComfyUI 自动兜底生图架构（`modules/media`）

严格兼容现有本地算力部署协议（已在 `0.6.8` 中核对验证）：

1. **三层协议与自动降级链路**：
   - **主通道：`ai-stack-jobs-v1`（本地 Qwen-Image2 桥接服务）**
     - 端点：`/rp/v1/jobs`，Header：`X-API-Token`
     - 支持模型：`qwen_image_21`、`qwen_image_21_fast`、`krea2_raw`、`krea2_turbo`
     - 支持操作：`generate`（0 参考图）、`edit`（`qwen_image_21`，1~3 张参考图——**AI 5 步制卡 12 素材一致性生成核心通道**）、`img2img`（1 参考图）、`identity`（1 参考图）
     - **Durable Resumable 协议铁律**：绝不对未知结果的 `POST` 盲目重试；提交后立刻落库 `upstream_job_id`，Worker 重启或超时后仅执行**只读轮询恢复**，防止 GPU 重复出图与双倍扣费。
   - **自动兜底通道：`comfy-workflow-png`（本地 ComfyUI）**
     - 端点：`/prompt`，仅加载运维/后台受信任的 workflow JSON 模板，显式映射槽位：`positive` (`CLIPTextEncode`)、`negative`、`seed` (`KSampler`)、`reference`/`references` (`LoadImage`, 最多 3 张)、`loraControl` (`LoraLoader`/`LoraLoaderModelOnly`)、`output` (`SaveImage`)。
     - 当主通道熔断、离线或连续失败时，ARQ Worker 自动按 `image_providers.priority` 切换至 ComfyUI 兜底。
   - **云端扩展通道：`openai-compatible-png`**（按需在后台启用作为二级兜底）。
2. **两大业务场景**：
   - **AI 5 步制卡工坊**：一次提交 12 张素材包任务（6 立绘 + 3 背景 + 3 CG），基于锚定原画走 `edit` 保持画风/角色一致；完成后支持创作者逐张启用/停用与原画放大对照。
   - **游玩期 `✦ 定格此幕 CG`**：仅在玩家主动点击触发，走星尘预冻结 → ARQ 单 GPU 限流排队 → 成功后绑定至对应 `story_turns.stage_state_json` 并落入图集；失败自动全额解冻退回。

---

### 4.7 星尘双轨账本与商业化（`modules/billing`）

- **不可变流水账本（Double-Entry / Append-Only Ledger）**：严禁直接 `UPDATE wallets SET balance = balance - x` 而不记流水；所有扣费、充值、返还必须携带全局唯一 `idempotency_key`。
- **对话按真实用量结算**：SSE 结束后依据真实 `input_tokens` / `cached_input_tokens`（缓存命中享低倍率）/ `output_tokens` / `preflight_tokens` 结算，并通过 `usage_settled` 事件实时回推前端上下文进度条与消耗明细。
- **异步任务预冻结（Hold → Capture / Release）**：定格 CG（如 12 星尘）、AI 5 步制卡 Pro 资产包先写 `wallet_holds` 冻结余额，成功实扣、失败或取消自动解冻。
- **创作者 100% 热度返还**：制卡成本达标（热度/互动里程碑）后由定时任务核销返还星尘，记录可审计流水。

---

### 4.8 后台管理系统（`modules/admin`）

采用独立管理员角色表与 `/api/admin/v1/*` 鉴权隔离，操作全部写入不可变 `admin_audit_logs`：
- **模型与算力调度台**：在线增删改中转/原生/本地 LLM 模型与星尘倍率；管理本地 Qwen-Image2 / ComfyUI 节点健康状态、工作流 JSON、并发上限与一键熔断。
- **内容与角色卡运营**：经典卡/原生剧场卡审核上架、推荐位排序、标签管理、社区成书与评论审核。
- **用户与财务审计**：用户查询、Pro 会员发放、人工星尘调账（必填原因写审计日志）、单日 Token 缓存命中率与毛利报表。
- **异步队列监控**：实时查看 ARQ 队列积压、记忆提取/生图失败列表，支持一键重试或手动释放卡死冻结单。
