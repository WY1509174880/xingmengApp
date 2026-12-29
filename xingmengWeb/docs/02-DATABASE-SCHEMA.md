# 星梦 Web（xingmengWeb）数据库设计基线 v1.0

> **数据库引擎**：PostgreSQL 16+（启用扩展：`pgcrypto`、`pgvector`、`pg_trgm`）  
> **设计原则**：全新建库（彻底脱离 `0.6.8` 历史包袱）；所有主键统一采用 `UUID`（应用层或 `gen_random_uuid()`）；所有时间统一 `TIMESTAMPTZ`（UTC）；核心可变资产与记忆严格遵循事件溯源与版本戳防污染。

---

## 1. 领域实体总览（ER 关系）

```mermaid
erDiagram
    users ||--o{ user_sessions : owns
    users ||--|| wallets : has
    users ||--o{ cards : creates
    users ||--o{ story_sessions : plays
    users ||--o{ notifications : receives

    cards ||--o{ card_versions : versions
    cards ||--o{ card_assets : has_12_assets
    cards ||--o{ card_mods : binds_mods
    cards ||--o{ worldbook_entries : has_lore

    story_sessions ||--o{ story_branches : contains
    story_branches ||--o{ story_turns : tracks_head
    story_turns ||--o{ story_turns : parent_turn
    story_turns ||--o{ memory_state_snapshots : produces_L1
    story_turns ||--o{ memory_facts : sources_L2
    story_turns ||--o{ memory_threads : touches_L3
    story_branches ||--o{ memory_summaries : summarizes_L4
    story_branches ||--o{ memory_relations : tracks_relations

    wallets ||--o{ wallet_ledger : records
    wallets ||--o{ wallet_holds : freezes
    story_turns ||--o{ turn_usage_records : meters
    users ||--o{ image_jobs : submits
    story_branches ||--o{ story_books : publishes
```

---

## 2. 详细表结构设计（按 8 大业务域）

### 域 A：账号、鉴权与后台 RBAC

#### 1. `users`
| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| `id` | `UUID` | PK |
| `email` | `VARCHAR(255)` | UNIQUE, NULLABLE（兼容手机/用户名登录） |
| `phone` | `VARCHAR(32)` | UNIQUE, NULLABLE |
| `username` | `VARCHAR(64)` | UNIQUE, NOT NULL |
| `password_hash` | `TEXT` | Argon2id 哈希 |
| `nickname` | `VARCHAR(64)` | NOT NULL |
| `avatar_url` | `TEXT` | |
| `role` | `VARCHAR(32)` | `user` / `creator` / `operator` / `super_admin` |
| `pro_tier` | `VARCHAR(32)` | `free` / `pro` / `pro_max` |
| `pro_expires_at` | `TIMESTAMPTZ` | NULLABLE |
| `status` | `VARCHAR(16)` | `active` / `suspended` / `deleted` |
| `theme_pref` | `VARCHAR(16)` | `dark` / `light`，默认 `dark` |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | NOT NULL |

#### 2. `user_sessions`
| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| `id` | `UUID` | PK |
| `user_id` | `UUID` | FK → `users.id`, INDEX |
| `refresh_token_hash` | `VARCHAR(128)` | UNIQUE, NOT NULL |
| `device_type` | `VARCHAR(32)` | `web_desktop` / `web_mobile` / `android` / `ios` |
| `ip_address` | `INET` | |
| `expires_at` | `TIMESTAMPTZ` | NOT NULL |
| `revoked_at` | `TIMESTAMPTZ` | NULLABLE |
| `created_at` | `TIMESTAMPTZ` | NOT NULL |

#### 3. `admin_audit_logs`
| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| `id` | `UUID` | PK |
| `admin_user_id` | `UUID` | FK → `users.id` |
| `action` | `VARCHAR(64)` | 如 `wallet.adjust`, `card.takedown`, `provider.toggle` |
| `target_type` | `VARCHAR(32)` | `user` / `card` / `llm_model` / `image_provider` / `job` |
| `target_id` | `VARCHAR(128)` | |
| `before_json` / `after_json` | `JSONB` | 变更前后快照 |
| `reason` | `TEXT` | 强制审计理由 |
| `created_at` | `TIMESTAMPTZ` | NOT NULL, INDEX |

---

### 域 B：模型路由与本地生图算力配置

#### 4. `llm_providers`
| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| `id` | `UUID` | PK |
| `code` | `VARCHAR(64)` | UNIQUE（如 `relay-main`, `local-vllm`, `gemini-direct`） |
| `name` | `VARCHAR(100)` | NOT NULL |
| `provider_type` | `VARCHAR(32)` | `openai_compat` / `local_openai` / `gemini_native` / `anthropic_native` / `deepseek_native` / `qwen_native` / `xai_native` |
| `base_url` | `TEXT` | NOT NULL |
| `api_key_encrypted` | `TEXT` | 对称加密存储（本地 LLM 可为空） |
| `max_concurrency` | `INT` | 默认 20（本地 LLM 可限 2~4 防 OOM） |
| `timeout_sec` | `INT` | 默认 120 |
| `is_enabled` | `BOOLEAN` | 默认 `true` |
| `extra_headers_json` | `JSONB` | 默认 `{}` |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | |

#### 5. `llm_models`
| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| `id` | `UUID` | PK |
| `provider_id` | `UUID` | FK → `llm_providers.id` |
| `model_key` | `VARCHAR(100)` | UNIQUE（对外展示键，如 `gemini-3.8-flash-1`, `deepseek-v3`） |
| `upstream_model` | `VARCHAR(128)` | 上游实际 model ID |
| `display_name` | `VARCHAR(100)` | NOT NULL |
| `purpose` | `VARCHAR(32)` | `chat` / `memory_extract` / `preflight` / `embedding` |
| `context_window` | `INT` | 如 `65536` / `131072` |
| `supports_reasoning` | `BOOLEAN` | 是否支持思考流 |
| `supports_prefix_cache` | `BOOLEAN` | 是否支持前缀缓存计费 |
| `price_input_per_1k` | `NUMERIC(10,4)` | 星尘 / 1k 输入 Token |
| `price_cached_input_per_1k` | `NUMERIC(10,4)` | 星尘 / 1k 缓存命中输入 Token |
| `price_output_per_1k` | `NUMERIC(10,4)` | 星尘 / 1k 输出 Token |
| `is_pro_only` | `BOOLEAN` | 默认 `false` |
| `sort_order` | `INT` | 默认 0 |
| `is_enabled` | `BOOLEAN` | 默认 `true` |

#### 6. `image_providers` & `image_workflows`
- **`image_providers`**：`id`, `code` (UNIQUE), `protocol` (`ai-stack-jobs-v1` / `comfy-workflow-png` / `openai-compatible-png`), `endpoint`, `api_token_encrypted`, `priority`（数字越小优先级越高，支持主通道 Qwen-Image2 → ComfyUI 自动降级）, `max_concurrency`（默认 1~2 保护本地 GPU）, `timeout_sec`, `is_enabled`, `health_status` (`healthy` / `degraded` / `circuit_open`), `last_health_at`。
- **`image_workflows`**：`id`, `provider_id`, `workflow_key`（如 `qwen_generate`, `qwen_edit_1`, `qwen_edit_3`, `comfy_cg_fallback`）, `upstream_model`（如 `qwen_image_21`, `krea2_turbo`）, `operation`（`generate` / `edit` / `img2img` / `identity`）, `reference_count` (`0..3`), `size` (`1024x1024` / `1536x1024` / `1024x1536`), `spec_json`（完整 workflow 或槽位映射配置）, `is_enabled`。

---

### 域 C：角色卡、自定义开局页、12 素材包与卡级 MOD

#### 7. `cards`
| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| `id` | `UUID` | PK |
| `author_id` | `UUID` | FK → `users.id`, INDEX |
| `slug` | `VARCHAR(100)` | UNIQUE |
| `title` | `VARCHAR(120)` | NOT NULL |
| `subtitle` | `VARCHAR(200)` | |
| `summary` | `TEXT` | 简介 |
| `card_mode` | `VARCHAR(24)` | `classic_rp`（经典 ST/长篇阅读卡） / `native_theater`（原生剧场卡，默认进剧场且可切原文） |
| `card_genre` | `VARCHAR(32)` | `romance` / `mystery` / `ensemble` / `trpg` / `slice_of_life` / `political` / `sim`（驱动 Preflight 模板） |
| `cover_url` | `TEXT` | 封面图 |
| `tags` | `TEXT[]` | GIN 索引 |
| `system_prompt` | `TEXT` | 角色核心设定、人设锚点、格式契约 |
| `first_message` | `TEXT` | 默认首轮开场白（无自定义开局页时生效） |
| `opening_html` | `TEXT` | **原样存储的创作者自定义开局页 HTML/CSS/JS，绝不清洗** |
| `opening_schema_json` | `JSONB` | 可选结构化开局字段元数据 |
| `has_inline_cot` | `BOOLEAN` | 导入/保存时自动检测是否内置 `<think>` COT |
| `default_preflight_mode` | `VARCHAR(16)` | `off` / `standard` / `strict` |
| `default_cot_strategy` | `VARCHAR(16)` | `coexist`（默认共存）/ `takeover` / `enhance` |
| `state_slots_schema_json` | `JSONB` | 创作者扩展 L1 状态槽位定义（如“接受程度”） |
| `planted_threads_json` | `JSONB` | 创作者预埋伏笔清单（开局自动写入 L3） |
| `theater_manifest_json` | `JSONB` | 原生剧场初始场景、私密道具定义、触发器（《末班车前》模型） |
| `visibility` | `VARCHAR(16)` | `draft` / `pending_review` / `public` / `unlisted` / `rejected` |
| `recommend_weight` | `INT` | 后台推荐位排序权重 |
| `stats_likes` / `stats_plays` / `stats_rating_avg` | `INT / NUMERIC` | 统计冗余字段 |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | |

#### 8. `card_assets`（原生剧场与 AI 5 步制卡 12 素材包）
| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| `id` | `UUID` | PK |
| `card_id` | `UUID` | FK → `cards.id`, INDEX |
| `asset_type` | `VARCHAR(24)` | `anchor`（原画锚点） / `sprite`（6张立绘） / `background`（3张背景） / `cg`（3张CG） / `bgm` |
| `asset_key` | `VARCHAR(64)` | 如 `happy`, `surprise`, `rain_station`, `cg_ticket_reveal` |
| `label` | `VARCHAR(80)` | 展示名 |
| `image_url` / `thumb_url` | `TEXT` | 对象存储 URL |
| `source_job_id` | `UUID` | FK → `image_jobs.id`, NULLABLE |
| `is_enabled` | `BOOLEAN` | 创作者审核页右上角复选徽章控制 |
| `sort_order` | `INT` | |

#### 9. `worldbook_entries` & `card_mods`
- **`worldbook_entries`**：`id`, `card_id`, `title`, `category` (`character` / `location` / `lore` / `rule`), `keywords` (`TEXT[]`), `content`, `is_constant`（常驻进静态前缀吃缓存 vs 关键词触发）, `priority`, `is_enabled`。
- **`card_mods`**：卡级独立 MOD（绝不放全局“我的”页）：`id`, `card_id`（可空表示官方广场模板）, `mod_type` (`preset` / `regex` / `preflight_check`), `name`, `author_id`, `config_json`（正则规则含 `scope: display|prompt`；预检 MOD 含 `checks[]` 结构与 `est_tokens`）, `is_official`, `is_default_enabled`。

---

### 域 D：树状会话、星轨分叉与剧场/原文共用存档

#### 10. `story_sessions`
| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| `id` | `UUID` | PK |
| `user_id` | `UUID` | FK → `users.id`, INDEX |
| `card_id` | `UUID` | FK → `cards.id`, INDEX |
| `title` | `VARCHAR(120)` | 会话标题 |
| `active_branch_id` | `UUID` | 当前激活分支 |
| `view_mode` | `VARCHAR(16)` | `theater` / `reading`（剧场与原文无缝切换记忆） |
| `model_key` | `VARCHAR(100)` | 当前选用模型 |
| `preflight_level` | `VARCHAR(16)` | `off` / `standard` / `strict` |
| `cot_strategy` | `VARCHAR(16)` | `coexist` / `takeover` / `enhance` |
| `cache_strategy` | `VARCHAR(16)` | `cost_first`（省钱优先，L2 放窗口后） / `recall_first`（召回优先） |
| `opening_payload_json` | `JSONB` | 自定义开局页提交的结构化设定 |
| `enabled_mod_ids` | `UUID[]` | 本会话启用的卡级 MOD 列表 |
| `total_stardust_spent` | `NUMERIC(12,4)` | 累计星尘消耗 |
| `last_active_at` | `TIMESTAMPTZ` | INDEX |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | |

#### 11. `story_branches`（星轨分叉图节点）
| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| `id` | `UUID` | PK |
| `session_id` | `UUID` | FK → `story_sessions.id`, INDEX |
| `name` | `VARCHAR(80)` | 如 `主线` / `出示车票分叉` |
| `parent_branch_id` | `UUID` | FK → `story_branches.id`, NULLABLE |
| `fork_from_turn_id` | `UUID` | FK → `story_turns.id`, NULLABLE（从哪一轮分叉） |
| `head_turn_id` | `UUID` | 当前分支最新回合指针 |
| `turn_count` | `INT` | 本分支有效轮数 |
| `is_archived` | `BOOLEAN` | 默认 `false` |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | |

#### 12. `story_turns`（L0 原文日志 + 树状节点 + 剧场状态）
| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| `id` | `UUID` | PK |
| `session_id` | `UUID` | FK → `story_sessions.id`, INDEX |
| `branch_id` | `UUID` | FK → `story_branches.id`, INDEX |
| `parent_turn_id` | `UUID` | FK → `story_turns.id`, NULLABLE, INDEX |
| `turn_index` | `INT` | 在当前路径中的轮次序号（从 1 开始） |
| `role` | `VARCHAR(16)` | `user` / `assistant` / `system_opening` |
| `revision` | `INT` | **核心防污染版本戳**：初始 1，每次节点重写 +1 |
| `raw_content` | `TEXT` | **100% 原始完整内容（零清洗，供前端沙箱渲染）** |
| `narrative_text` | `TEXT` | **剥离 `<details>` 状态块后的纯正文（供后续 Prompt 窗口与成书）** |
| `state_block_raw` | `TEXT` | 提取出的卡自带状态块原文 |
| `reasoning_content` | `TEXT` | 思考流原文（若有） |
| `stage_state_json` | `JSONB` | 剧场当轮演出状态：`{bg, sprites[], cg_url, revealed_props[], mood}` |
| `preflight_memo_json` | `JSONB` | 本轮 Preflight 写作备忘（供透视镜看，绝不进下轮上下文） |
| `consistency_warnings_json` | `JSONB` | 规则一致性校验器发现的告警 |
| `is_bookmarked` | `BOOLEAN` | 是否被玩家收藏片段（星梦成书素材） |
| `token_count` | `INT` | `narrative_text` 估算 Token 数 |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | |

> **关键索引**：`(branch_id, turn_index)`、`(session_id, parent_turn_id)`。

---

### 域 E：五层事件溯源记忆表（L1–L4）

> **统一分支与重写安全约束**：所有记忆派生表都记录 `branch_id`、`source_turn_id` 与 `source_turn_revision`。读取分支当前记忆时，沿分支祖先链过滤 `valid_turns` 且校验 `revision` 匹配；节点重写或回溯时，旧派生物自动失效，异步 Worker 写入前校验版本戳。

#### 13. `memory_state_snapshots`（L1：当前状态快照）
| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| `id` | `UUID` | PK |
| `session_id` / `branch_id` | `UUID` | INDEX |
| `turn_id` | `UUID` | FK → `story_turns.id`, INDEX |
| `turn_revision` | `INT` | NOT NULL |
| `character_name` | `VARCHAR(80)` | 在场角色名 |
| `slots_json` | `JSONB` | `{clothing:{}, accessories:{}, body:{}, carried:[], emotion:"", custom:{}}`（每槽含 `value, since_turn, source, reason_event_id`） |
| `source` | `VARCHAR(16)` | `parsed` / `inferred` / `user_edit`（`user_edit` 禁止被异步覆盖） |
| `is_active` | `BOOLEAN` | 重写旧版置 `false` |
| `created_at` | `TIMESTAMPTZ` | |

#### 14. `memory_facts`（L2：原子事实账本 + 知情隔离 + 向量）
| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| `id` | `UUID` | PK |
| `session_id` / `branch_id` | `UUID` | INDEX |
| `source_turn_id` | `UUID` | FK → `story_turns.id`, NULLABLE（开局/手填可为空） |
| `source_turn_revision` | `INT` | NOT NULL |
| `fact_type` | `VARCHAR(24)` | `event` / `setting` / `relation` / `promise` / `secret` / `preference` / `item` / `location` / `emotion_shift` |
| `text` | `VARCHAR(120)` | 原子化事实（建议 ≤40 中文字） |
| `entities` | `TEXT[]` | GIN 索引（一期倒排检索主力） |
| `location` | `VARCHAR(80)` | INDEX |
| `story_time` | `VARCHAR(80)` | 故事内时间点 |
| `knowers` | `TEXT[]` | **GIN 索引：知情者列表**（`['player']` / `['player','lin_wan']` / `['public']`） |
| `quote_ref_json` | `JSONB` | `{turn_id, start, end, quote}`（写入前强制原文回查防幻觉） |
| `importance` | `SMALLINT` | `1..5`（`>=4` 在场必带） |
| `status` | `VARCHAR(16)` | `active` / `superseded` / `retracted` |
| `supersedes_fact_id` | `UUID` | FK → `memory_facts.id`, NULLABLE |
| `last_injected_turn` | `INT` | 用于计算 `cooldown` 防复读降权 |
| `source` | `VARCHAR(16)` | `extracted` / `audited` / `card_preset` / `theater_prop` / `user_edit` |
| `embedding` | `VECTOR(1536)` | `pgvector` HNSW 索引（M2 向量增强召回） |
| `created_at` | `TIMESTAMPTZ` | |

#### 15. `memory_threads`（L3：伏笔账）
| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| `id` | `UUID` | PK |
| `session_id` / `branch_id` | `UUID` | INDEX |
| `source_turn_id` | `UUID` | NULLABLE（创作者预埋为空） |
| `source_turn_revision` | `INT` | |
| `kind` | `VARCHAR(24)` | `promise` / `secret` / `mystery` / `key_item` / `open_question` / `countdown` |
| `one_liner` | `VARCHAR(160)` | 常驻上下文的一句话描述 |
| `quote_ref_json` | `JSONB` | 触发时展开的原文引用 |
| `trigger_json` | `JSONB` | `{entities:[], locations:[], items:[], keywords:[]}` |
| `importance` | `SMALLINT` | `1..5` |
| `status` | `VARCHAR(16)` | `open` / `hinted` / `due` / `resolved` / `abandoned` |
| `planted_turn_index` | `INT` | 埋下轮次 |
| `last_touched_turn_index` | `INT` | 最近触及轮次（计算是否转 `due`） |
| `source` | `VARCHAR(16)` | `extracted` / `card_planted` / `user_pinned` |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | |

#### 16. `memory_summaries`（L4：场景/章节摘要） & `memory_relations`（关系矩阵）
- **`memory_summaries`**：`id`, `session_id`, `branch_id`, `level` (`scene` / `chapter` / `arc`), `start_turn_index`, `end_turn_index`, `summary_text`（固定模板纯事实，禁写服饰状态）, `fact_refs` (`UUID[]`), `thread_refs` (`UUID[]`), `is_active`, `created_at`。
- **`memory_relations`**：`id`, `session_id`, `branch_id`, `source_turn_id`, `source_turn_revision`, `entity_a`, `entity_b`, `stage`, `addressing`（称呼）, `attitude_one_liner`, `fact_refs` (`UUID[]`), `is_active`, `updated_at`。

---

### 域 F：异步生图与 AI 5 步制卡工坊

#### 17. `ai_card_projects`（AI 5 步制卡草稿与进度）
| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| `id` | `UUID` | PK |
| `author_id` | `UUID` | FK → `users.id`, INDEX |
| `target_card_id` | `UUID` | 发布后关联 `cards.id` |
| `current_step` | `SMALLINT` | `1..5`（1 灵感 → 2 人设剧场设定 → 3 12素材审核 → 4 试玩调优 → 5 发布） |
| `draft_json` | `JSONB` | 5 步表单与原画 Prompt |
| `anchor_image_url` | `TEXT` | 角色锚定原画 |
| `pack_tier` | `VARCHAR(24)` | `standard_12` / `pro_12` |
| `rebate_status` | `VARCHAR(24)` | `ineligible` / `tracking` / `rebated`（100% 星尘热度返还状态） |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | |

#### 18. `image_jobs`（支持 `ai-stack-jobs-v1` 断点恢复与 ComfyUI 降级）
| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| `id` | `UUID` | PK |
| `user_id` | `UUID` | FK → `users.id`, INDEX |
| `job_kind` | `VARCHAR(24)` | `studio_anchor` / `studio_batch_asset` / `stage_freeze_cg` |
| `provider_id` | `UUID` | 当前执行通道（失败降级时更新并记 `fallback_history_json`） |
| `workflow_id` | `UUID` | FK → `image_workflows.id` |
| `upstream_job_id` | `VARCHAR(128)` | **核心**：`ai-stack-jobs-v1` 或 ComfyUI `prompt_id`，用于只读轮询恢复，严禁重复 POST |
| `session_id` / `turn_id` | `UUID` | 定格 CG 归属回合（NULLABLE） |
| `project_id` / `asset_slot` | `UUID / VARCHAR` | 制卡工坊归属槽位（NULLABLE） |
| `prompt_text` / `negative_prompt` | `TEXT` | |
| `reference_urls` | `TEXT[]` | 参考图列表（最多 3 张） |
| `status` | `VARCHAR(24)` | `queued` / `submitted` / `running` / `succeeded` / `failed` / `cancelled` |
| `result_image_url` / `thumb_url` | `TEXT` | |
| `hold_id` | `UUID` | 关联 `wallet_holds.id`（成功实扣 / 失败自动退回） |
| `error_code` / `error_message` | `VARCHAR / TEXT` | |
| `fallback_history_json` | `JSONB` | 记录主通道失败转 ComfyUI 兜底轨迹 |
| `created_at` / `finished_at` | `TIMESTAMPTZ` | |

---

### 域 G：星尘双轨账本与 Token 计量

#### 19. `wallets`、`wallet_holds`、`wallet_ledger`、`turn_usage_records`
- **`wallets`**：`user_id` (PK, FK → `users.id`), `available_stardust` (`NUMERIC(14,4)`), `frozen_stardust` (`NUMERIC(14,4)`), `version`（乐观锁）, `updated_at`。
- **`wallet_holds`**：`id`, `user_id`, `idempotency_key` (UNIQUE), `amount`, `reason` (`freeze_cg` / `studio_pack`), `status` (`held` / `captured` / `released`), `expires_at`, `created_at`。
- **`wallet_ledger`**（不可变追加流水）：`id`, `user_id`, `idempotency_key` (UNIQUE), `entry_type` (`recharge` / `pro_grant` / `chat_deduct` / `cg_deduct` / `studio_deduct` / `creator_rebate` / `admin_adjust`), `delta_stardust`（正增负扣）, `balance_after`, `ref_type`, `ref_id`, `meta_json`, `created_at`。
- **`turn_usage_records`**：`id`, `user_id`, `session_id`, `turn_id`, `model_key`, `provider_type`, `input_tokens`, `cached_input_tokens`, `output_tokens`, `reasoning_tokens`, `preflight_input_tokens`, `preflight_output_tokens`, `stardust_cost`, `latency_ms`, `created_at`。

---

### 域 H：星梦成书、社区互动与消费级消息中心

#### 20. `story_books`（星梦成书出版物）
- `id`, `author_id`, `session_id`, `branch_id`, `title`, `subtitle`, `theme_style` (`starlight` / `paper` / `theater_poster`), `cover_url`, `chapters_json`（冻结排版正文与定格 CG，不随后续改档损坏）, `visibility` (`private` / `community`), `stats_likes`, `stats_views`, `created_at`。

#### 21. `card_comments`、`card_reactions`、`notifications`
- **`card_comments`**：`id`, `card_id`, `user_id`, `parent_comment_id`, `rating` (`1..5`, NULLABLE), `content`, `status` (`visible` / `hidden`), `created_at`。
- **`card_reactions`**：`user_id`, `target_type` (`card` / `book` / `comment`), `target_id`, `reaction` (`like` / `favorite`), `created_at`（联合唯一索引）。
- **`notifications`**（适配桌面 Popover + 全屏双栏 + 移动 APP 三瓷砖）：
  - `id`, `recipient_id` (INDEX), `category` (`like_fav` / `comment_reply` / `creator_system`), `actor_id` (NULLABLE), `target_type` (`card` / `book` / `comment` / `job` / `system`), `target_id`, `target_thumb_url`（右侧 46×46 作品缩略图）, `title`, `body_preview`, `agg_count`（同类聚合计数）, `is_read`, `created_at`。
  - 联合索引：`(recipient_id, category, is_read, created_at DESC)`。
