# 星梦 Web（xingmengWeb）API、SSE 流式协议与零阉割沙箱通信规范 v1.0

> **契约原则**：所有后端接口均以 Pydantic v2 定义并自动导出 `/openapi.json`，前端与后台管理端通过该契约生成 TypeScript 类型。所有接口遵循统一 JSON 包装与明确错误码，SSE 流式对话接口遵循本文件第 3 节规范。

---

## 1. 全局通用约定

### 1.1 基础路径与鉴权
- 用户端与创作者端：`/api/v1/*`
- 后台管理系统端：`/api/admin/v1/*`（强制要求 `role IN ('operator', 'super_admin')`）
- 鉴权方式：`Authorization: Bearer <access_token>`（短效 JWT 30min + HttpOnly Cookie 或接口 Refresh Token 30d）
- 幂等头：凡涉及扣费、提交生图、创建分叉、创建会话的写接口，推荐支持 `Idempotency-Key: <uuid>`

### 1.2 统一错误响应格式
```json
{
  "error": {
    "code": "INSUFFICIENT_STARDUST",
    "message": "星尘余额不足，当前可用 4.20，需冻结 12.00",
    "request_id": "req_01j9x...",
    "details": { "available": 4.2, "required": 12.0 }
  }
}
```
核心错误码约定：`UNAUTHORIZED` / `FORBIDDEN` / `NOT_FOUND` / `CONFLICT_REVISION` / `INSUFFICIENT_STARDUST` / `MODEL_UNAVAILABLE` / `IMAGE_PROVIDER_EXHAUSTED` / `RATE_LIMITED` / `VALIDATION_ERROR`。

---

## 2. REST API 路由总览

### 2.1 账号与个人设置（`auth`）
- `POST /api/v1/auth/register` — 注册并自动初始化钱包（可配置新人赠送星尘）
- `POST /api/v1/auth/login` — 登录签发 Access + Refresh Token
- `POST /api/v1/auth/refresh` — 刷新会话
- `POST /api/v1/auth/logout` — 吊销当前 Refresh Session
- `GET /api/v1/me` — 当前用户信息、Pro 权益、钱包可用/冻结星尘、未读消息总数
- `PATCH /api/v1/me/preferences` — 更新主题偏好（`dark` / `light`）与昵称头像

### 2.2 角色卡、开局页与卡级 MOD（`cards`）
- `GET /api/v1/cards` — 探索页/剧场频道列表（支持 `card_mode=classic_rp|native_theater`, `genre`, `tag`, `q`, `sort=recommend|hot|new`）
- `GET /api/v1/cards/{card_id}` — 角色卡详情（返回完整未清洗的 `opening_html`、启用的 12 素材包 `assets`、预埋剧场清单、卡级默认 MOD 与是否内置 COT）
- `POST /api/v1/cards` / `PATCH /api/v1/cards/{card_id}` — 创作者创建/编辑角色卡（原样落库 `opening_html`，自动扫描 `has_inline_cot`）
- `POST /api/v1/cards/import/st` — 导入经典酒馆（SillyTavern PNG/JSON）角色卡与世界书
- `GET /api/v1/cards/{card_id}/worldbook` / `POST` / `PATCH` / `DELETE` — 世界书条目管理
- `GET /api/v1/cards/{card_id}/mods` / `POST` — 卡级预设、正则、Preflight 检查 MOD 管理
- `GET /api/v1/mods/official` — 获取官方预检模板（情感向 / 悬疑推理 / 群像）与广场 MOD

### 2.3 会话、星轨分叉、剧场共用与对话（`stories`）
- `POST /api/v1/sessions` — 从角色卡创建新会话（接收自定义开局页 `opening_payload` 与首轮开场文本，自动初始化主线分支、初始 L1 状态与创作者预埋 L3 伏笔）
- `GET /api/v1/sessions` — 我的故事存档列表（按 `card_id` 可筛选）
- `GET /api/v1/sessions/{session_id}` — 会话详情（含当前 `view_mode`, `model_key`, `preflight_level`, 启用 MOD、最新上下文 Token 水位）
- `PATCH /api/v1/sessions/{session_id}` — 切换 `view_mode` (`theater` ↔ `reading`)、模型、Preflight 档位（`off|standard|strict`）、卡级 MOD 开关
- `GET /api/v1/sessions/{session_id}/turns?branch_id=...` — 拉取指定分支的完整回合流（返回 `raw_content` 供零阉割渲染 + `stage_state_json` + 收藏状态）
- **`POST /api/v1/sessions/{session_id}/chat/stream`** — **核心 SSE 流式对话**（见第 3 节）
- **`POST /api/v1/sessions/{session_id}/turns/{turn_id}/rewrite/stream`** — **节点重写（覆盖当前节点 + `revision+1` + 作废旧记忆派生，严禁 Swipe）**
- `PATCH /api/v1/sessions/{session_id}/turns/{turn_id}` — 编辑回合原文或切换 `is_bookmarked`（收藏片段）
- **`POST /api/v1/sessions/{session_id}/stage-action`** — 原生剧场交互动作（例如《末班车前》出示私密车票：同步更新 `memory_facts.knowers[]` 与 `stage_state_json`，可选直接触发下一轮对话）
- **`GET /api/v1/sessions/{session_id}/starmap`** — 星轨分叉图完整树形结构（节点、分支连线、每个节点的轮次与摘要片段）
- **`POST /api/v1/sessions/{session_id}/branches`** — 从任意 `fork_from_turn_id` 创建平行分叉存档
- `POST /api/v1/sessions/{session_id}/branches/{branch_id}/activate` — 切换当前激活分支

### 2.4 五层记忆检视与手动干预（`memory`）
- `GET /api/v1/sessions/{session_id}/memory?branch_id=...` — 右侧记忆面板聚合数据：
  - `l1_states`（在场角色当前着装/姿势/自定义槽位）
  - `l2_facts`（带 `knowers[]` 隔离标签：私密 / 仅某角色知情 / 公开）
  - `l3_threads`（按 `open / due / resolved` 分组）
  - `l4_summaries` & `relations`
- `PATCH /api/v1/sessions/{session_id}/memory/state/{snapshot_id}` — 玩家/创作者手动修正 L1 状态（标记 `source=user_edit`，锁定防覆盖）
- `POST /api/v1/sessions/{session_id}/memory/facts` / `PATCH /{fact_id}` — 手动新增或修正事实及 `knowers[]`
- `POST /api/v1/sessions/{session_id}/memory/threads` / `PATCH /{thread_id}` — 玩家手钉伏笔或标记 `resolved / abandoned`
- `GET /api/v1/sessions/{session_id}/turns/{turn_id}/inspector` — 创作者透视镜：查看本轮真实组装 Prompt 区块 Token 分布、Preflight 写作备忘与一致性校验告警

### 2.5 本地生图、定格 CG 与 AI 5 步制卡工坊（`media`）
- **`POST /api/v1/sessions/{session_id}/turns/{turn_id}/freeze-cg`** — 游玩期玩家主动点击 `✦ 定格此幕 CG`（先预冻结星尘，投递 ARQ 队列，返回 `job_id`）
- `GET /api/v1/image-jobs/{job_id}` — 查询生图任务排队位置、当前通道（`qwen_image_21` / `comfy_fallback`）、进度与结果图 URL
- `POST /api/v1/ai-studio/projects` / `PATCH /{project_id}` — AI 5 步制卡工坊草稿保存
- `POST /api/v1/ai-studio/projects/{project_id}/generate-anchor` — 第 2 步生成锚定原画
- `POST /api/v1/ai-studio/projects/{project_id}/generate-pack` — 第 3 步批量提交 12 张一致性素材包（6 立绘 + 3 背景 + 3 CG，走 `qwen_image_21` `edit` + ComfyUI 兜底，含 Pro 扣费预冻结）
- `PATCH /api/v1/cards/{card_id}/assets/{asset_id}` — 素材审核页切换启用/停用（右上角复选徽章）或触发单张重绘

### 2.6 星尘账本、成书与消费级消息中心（`billing` & `social`）
- `GET /api/v1/wallet/ledger` — 星尘收支明细与单轮 Token 消耗详情（含缓存命中省下的额度）
- `POST /api/v1/books` / `GET /api/v1/books/{book_id}` / `GET /api/v1/books/{book_id}/export.html` — 星梦成书排版、静态 HTML 导出与一键发布到社区
- `GET /api/v1/cards/{card_id}/comments` / `POST` — 评论区与评分
- `POST /api/v1/reactions/toggle` — 点赞 / 收藏（角色卡、成书、评论）
- `GET /api/v1/notifications/summary` — 顶部铃铛红点与移动端 3 瓷砖未读计数（`like_fav` / `comment_reply` / `creator_system`）
- `GET /api/v1/notifications?category=...` / `POST /notifications/mark-read` — 消费级聚合通知列表（每条附右侧 `target_thumb_url`）

### 2.7 后台管理系统（`/api/admin/v1/*`）
- `GET/POST/PATCH /api/admin/v1/llm/providers` & `/llm/models` — 中转网关 / 5 大原生 / 本地 LLM 在线路由、倍率与并发配置 + `POST /{id}/health-check`
- `GET/POST/PATCH /api/admin/v1/images/providers` & `/images/workflows` — 本地 Qwen-Image2 / ComfyUI 节点优先级、熔断开关与 workflow JSON 热更
- `GET /api/admin/v1/cards/review-queue` & `POST /cards/{id}/review` — 角色卡审核上架、驳回、下架与推荐权重调节
- `GET /api/admin/v1/users` & `POST /users/{id}/wallet-adjust` & `PATCH /users/{id}/pro` — 用户管理、人工星尘调账（必填 `reason`）、Pro 权益发放
- `GET /api/admin/v1/jobs/queues` & `POST /jobs/{job_id}/retry` & `POST /holds/{hold_id}/release` — ARQ 队列监控、失败任务重试、卡死冻结释放
- `GET /api/admin/v1/metrics/overview` & `/audit-logs` — Token 缓存命中率、毛利统计与管理员操作审计查询

---

## 3. 核心对话 SSE 流式事件协议

接口：`POST /api/v1/sessions/{session_id}/chat/stream`  
响应头：`Content-Type: text/event-stream; charset=utf-8`，`Cache-Control: no-cache`，`X-Accel-Buffering: no`

请求体示例：
```json
{
  "branch_id": "uuid",
  "content": "你把车票夹翻开，推到了她手边。",
  "client_turn_id": "idem_uuid",
  "stage_action": { "type": "reveal_prop", "prop_key": "last_train_ticket" }
}
```

服务端按顺序推送以下标准 `event:` 帧：

| `event` | `data` JSON 结构 | 前端行为 |
|---|---|---|
| `turn_started` | `{"user_turn_id":"...","assistant_turn_id":"...","turn_index":12,"revision":1,"context_budget":{"used":18420,"limit":65536}}` | 立刻锁定新气泡与当前轮上下文进度条 |
| `preflight_status` | `{"phase":"running"\|"done"\|"skipped_timeout","mode":"M2","elapsed_ms":640}` | 轻量显示“正在整理记忆与场景…”（不向玩家暴露备忘正文） |
| `reasoning_delta` | `{"delta":"..."}` | 写入可折叠思考流区块（若模型或卡片启用） |
| `text_delta` | `{"delta":"..."}` | **原样逐片拼接**；纯文本主 DOM 流式渲染，检测到未闭合 HTML 块进入 Two-Phase 缓冲 |
| `stage_patch` | `{"bg":"rain_station","sprites":[{"char":"lin_wan","expr":"surprise"}],"cg_key":"cg_ticket_reveal","revealed_props":["last_train_ticket"]}` | 剧场模式即时切换立绘/背景/CG（原文模式同步落入节点元数据） |
| `usage_settled` | `{"model_key":"...","input_tokens":18420,"cached_input_tokens":14200,"output_tokens":780,"preflight_tokens":210,"stardust_cost":1.42,"balance_after":4398.58}` | 刷新顶部实时 Token 进度条、缓存省流详情与钱包余额 |
| `turn_done` | `{"turn_id":"...","revision":1,"raw_content":"...","narrative_text":"...","consistency_warnings":[],"memory_job_enqueued":true}` | 触发沙箱 iframe 最终完整挂载与高度稳定 |
| `error` | `{"code":"MODEL_UNAVAILABLE","message":"...","recoverable":true}` | 展示可读错误提示，不扣星尘 |

---

## 4. 零阉割动态渲染沙箱通信协议（`XingmengBridge v1`）

> **目标**：彻底取代旧版 HTML/CSS/JS 清洗器，让创作者自定义开局页（含表单、切换 Tab、脚本计算、外链立绘）与 AI 回复内嵌富文本状态栏 **100% 原生运行且稳定不崩**。

### 4.1 渲染宿主约定
- **独立沙箱域名**：生产 `https://sandbox.xingmeng.app/frame.html`（开发 `http://localhost:5174/frame.html`），与主站严格跨源，**绝不携带主站 Cookie / Auth Token**。
- **`<iframe>` 属性**：`sandbox="allow-scripts allow-forms allow-modals allow-popups allow-downloads"`（不同源下天然隔离主站 DOM 与存储）。
- **单向初始化握手**：
  1. 沙箱加载完成后向 `window.parent` 发送：`{ "xm": 1, "channel": "<32位随机hex>", "type": "xm:ready" }`
  2. 主站校验 `channel` 后下发完整未清洗 HTML：`{ "xm": 1, "channel": "...", "type": "xm:mount", "mode": "opening" | "turn", "theme": "dark" | "light", "html": "<raw_html>", "vars": {...} }`
  3. 沙箱注入 `XingmengBridge` 头部脚本，然后原样渲染创作者 HTML（含全部 `<style>` / `<script>` / `<form>` / `<canvas>` / `<audio>` / 外部资源）。

### 4.2 沙箱 → 主站标准事件（Bridge API）
沙箱内自动挂载全局对象 `window.Xingmeng`（同时挂载酒馆/风月兼容别名 `window.triggerSlash` 与原生 `form` 提交兜底拦截）：

| 沙箱调用方法 | `postMessage` 帧类型 | 主站处理行为 |
|---|---|---|
| *(自动 `ResizeObserver`)* | `xm:resize` `{ height, scrollHeight }` | 平滑更新 iframe 高度（防抖 16ms + 最小高度保护），彻底消除双滚动条与截断 |
| `Xingmeng.startStory(payload)` | `xm:start_story` `{ opening_text, structured_fields, meta }` | 调用 `POST /api/v1/sessions` 创建新存档并直接进入主聊天/剧场首轮 |
| `Xingmeng.sendMessage(text, opts)` | `xm:send_message` `{ text, stage_action? }` | 直接触发 `POST /api/v1/sessions/{id}/chat/stream` 发送玩家动作/选项 |
| `Xingmeng.triggerStageAction(action)` | `xm:stage_action` `{ type, prop_key }` | 触发剧场道具揭示或场景切换 |
| `Xingmeng.openImage(url, caption)` | `xm:preview_image` `{ url, caption }` | 调用主站高清灯箱放大预览创作者内嵌立绘/平铺图 |
| `Xingmeng.copyText(text)` | `xm:copy` `{ text }` | 代为复制文本并弹出主站 Toast |

### 4.3 主站 → 沙箱同步事件
- `xm:theme_change` `{ "theme": "dark" | "light" }`：切换主站深浅色时同步写入沙箱 `:root[data-xm-theme]`（创作者可选响应，不强制覆盖创作者自定义配色）。
- `xm:vars_update` `{ "vars": {...} }`：状态变量变化时增量推送给常驻互动组件。
