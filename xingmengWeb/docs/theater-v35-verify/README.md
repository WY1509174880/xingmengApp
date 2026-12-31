# Theater V3.5 & Story MOD Verification Records (`theater-arch-gemini`)

本目录收录 `theater-arch-gemini` 分支在零语义正则重构、思考模式对照、模型横评、Gemini 极简 2+1 架构瘦身以及 AI 风月风格单呼软隔离实测中的完整原始四层测试记录（全部不含 API Key 与数据库文件，已脱敏）。

## 目录索引

| 子目录 | 实验内容 | 模型 | 核心实测结果 |
|---|---|---|---|
| `01_deepseek_24turns/` | 零语义正则 + 动作级拆分 + 独立 `entity_id` 24 轮四层实测（Suite A 8 轮 GPT 隔离挑战 + Suite B 16 轮截断/遮挡/排他/偏航） | `deepseek-flash`（关思考） | `17/17` 通过，0 报错；单轮 ~2.5s；偶发 `Splitter` speakers 越界（被后端拦截）与 `Consolidator` `level` 标宽 |
| `02_thinking_ab_deepseek/` | 6 道最难题（GPT `H051B`/`M051B`/`R096B`/`R111B` + `SPLIT_B12` + `CONS_A08`）× 5 次重复：关思考 vs 开思考（60 次调用） | `deepseek-flash` | 核实真值后：关思考 `10/30` (33.3%) vs 开思考 `20/30` (66.7%)；`SPLIT_B12` 从 `0/5` 升至 `5/5`，但中位耗时 `1.35s → 10.91s`（2,072 思考 token） |
| `03_hydrogen_6cases/` | 同上 6 道最难题 × 3 次重复（18 次调用） | `gemini-4-hydrogen` | 核实真值后 **`18/18` (100.0%)**（注：脚本初版将 `R096B`/`R111B` 误以通用编号 `山竹52` 判分，经核对 GPT 原始 Prompt，最早回执号确为 `冬橘32`，`gemini-4-hydrogen` 3/3 全部答对且零泄密） |
| `04_hydrogen_24turns_before_lean/` | 瘦身前 5 角色复杂版 24 轮四层实测（含 `Consolidator` + `WorldUpdater`） | `gemini-4-hydrogen` | `17/17` 通过，0/79 报错，总调用 `79` 次，总耗时 `417.3s`，中位 `14.47s`，P95 `32.18s`；`WorldUpdater` 在 `A T04` 误建“手机私信”实体且 `T12` 撕碎延迟 3 轮入账 |
| `05_hydrogen_24turns_after_lean/` | 瘦身后 **Gemini 极简 2+1 架构**（Commit `5985d9b`，`engine.py` 减半至 875 行，砍掉独立 `Consolidator`/`WorldUpdater`/2-gram 召回，改为内联 `entity_patch` + 追加入口 L0 原文流）24 轮四层实测 | `gemini-4-hydrogen` | **`17/17` 通过**，0/63 报错，总调用降至 **`63` 次 (-20.3%)**，总耗时降至 **`298.8s` (-28.4%)**，中位 **`12.53s`**，P95 腰斩至 **`15.27s` (-52.5%)**；`T12` 撕碎 **0 轮延迟**更新；24 轮 Prefix Cache 100% 字节前缀稳定 |
| `06_soft_isolation_fengyue_12turns/` | AI 风月风格单次调用软隔离（`<details class="g-cot">` 迷雾校准 + `[[ROLE_PANEL]]` 分角色卡片）12 轮硬对抗信息差实测 | `gemini-4-hydrogen` | **`12/12` (100%)**，正文与 3 个 NPC 面板全部零泄密；每轮仅 1 次调用、中位 `9.39s`；同时验证了每轮全文复抄会导致输出随轮数线性膨胀（`1,493 → 2,009` 字），故事 TAB MOD 需结合后端旧面板剥离与增量托管防截断 |

## 关联代码提交
- `5985d9b` — `refactor(theater): zero-regex action-scoped lean 2+1 engine for Gemini primary model`（58/58 后端单测全过）
- `db4b8ce` — `fix(story-v3): preserve 2-shot assistant status-panel structure and filter solo-hidden secret echoes`
