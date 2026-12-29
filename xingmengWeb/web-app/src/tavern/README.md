# 星梦 Web 的酒馆兼容包

## 连接方式

ChatView 为当前账号的活动存档分支创建 host，ReplyFrame 只把楼层编号、消息标识和版本、角色、文本、扩展数据、楼层状态、表格、当前模型名和生成状态交给脚本。旧卡仍可使用 cardBridge 及 stRuntimeShim。新增能力按下面的边界维护。

| 文件 | 主要职责 |
| --- | --- |
| host.ts | 读取真实分支历史、提交批量修改、静默推理和已配置的插件请求 |
| operations.js | 插件推理、文件导出和独立插件请求 |
| backend/app/modules/stories/st_operations.py | 原子编辑、分支隔离和静默模型结算 |
| history.js | getContext、事件、助手楼层读取、当前楼变量、浏览器内的扩展设置和元数据 |
| hostDom.js | 在沙箱内生成独立的 #chat、.mes、#send_textarea、#send_but 和扩展菜单，连接 jQuery 与原生事件 |
| routes.js | 将 fetch 与 jQuery.ajax 的常用相对路径交给对应的本地能力，保留普通外链 |
| tables.js | 读取表格和楼层变量，按作者字面表头匹配字段，向需要表格插件的页面提供只读视图 |
| backend/app/modules/stories/st_plugins.py | 经会话鉴权后按配置连接独立 JSON 服务 |

同步读取覆盖已加载的历史页，深度值 -1 表示最近一条。POST /api/chats/get 会按需读取当前分支完整历史。切换分支时旧宿主失效。修改当前页面不会重写云端正文。世界书修改、扩展设置和聊天元数据保留在账号、存档、分支隔离的本机浏览器存储中。历史回放不应自动生成或发送。

## 接入另一个服务器插件

酒馆浏览器扩展和服务器插件使用不同的运行环境。服务器插件仍需单独运行。星梦不会加载卡片附带的 Node.js 代码。建议仅开放与用户无关的无状态服务，或使用能独立处理租户隔离的适配器。所有有权访问自己存档的用户都能调用已开放路由，不能开放管理、密钥、文件操作或任意网络访问接口。

1. 让受信任的插件服务在后端所在机器的回环地址监听。已有酒馆服务若需要其自身登录、CSRF 或其他专有上下文，需要由独立适配器完成，星梦不转发登录凭据。
2. 在后端环境配置精确的方法、路径和端口。以下为演示值，默认配置为空，测试未改写环境文件。

```dotenv
ST_PLUGIN_ROUTES={"POST /api/plugins/example/roll":18761}
```

3. 重启后端。卡片在沙箱中仍通过原先的相对路径发送请求。

```js
const response = await fetch('/api/plugins/example/roll', {
  method: 'POST',
  headers: SillyTavern.getContext().getRequestHeaders(),
  body: JSON.stringify({dice: 2})
})
if (response.ok) console.log(await response.json())
```

4. 验收时检查服务只收到配置的路径和 JSON。每用户每分钟 60 次，HTTP 超时参数 8 秒，输入上限 256 KiB，回复上限 1 MiB。只接受 GET 和 POST，不跟随重定向。未开放路由返回不可用，插件不应把失败当成成功。

## 高级操作

- 通过 TavernHelper.setChatMessages 或 window.setChatMessages 编辑同一分支内已存在的楼层。message_id 从 0 开始，-1 表示末条。支持 message、data、extra、is_hidden、swipes、swipe_id、swipes_data 和 swipes_info。每批最多 200 条、总计 2 MB。服务器检查全部版本，再一次提交。共享历史在当前分支复制，其他分支保留原文。正文变更会使关联记忆失效。显式 data.stat_data 在回放该层变量后生效。
- 可编辑 SillyTavern.getContext().chat 再调用 saveChat()。原生 /api/chats/save 只接受先通过 /api/chats/get 读取的完整有序楼层，保留 message_id 和 role。变换顺序、增删楼层、跨存档写入不在范围内。不会修改角色卡模板。历史回放中无用户操作的本层 data/extra 初始化默认只更新本地，显式持久化可传 {persist:true}。普通 replacePage 仍只替换本地显示。
- generateQuietPrompt 默认取已加载的最近 36 条可见消息，generateRaw 默认不带历史，可传 ordered_prompts 或 messages。/api/backends/chat-completions/generate 支持非流式文本。静默接口按当前模型计费，计费使用单独 st_quiet 流水，仅返回结果给插件，不新增聊天消息。不会自动拼装酒馆的全部预设和世界书。普通 generate 保留原有剧情生成行为。
- 写入云端和静默推理都需玩家确认。后台脚本在卡片上显示待处理入口，玩家可忽略。模型请求失败、空结果不扣费，相同请求标识不可重复结算。普通用户选择新模型后，调用静默推理会像发送一样同步选择到当前存档。
- Xingmeng.exportChat('jsonl') 返回内容，SillyTavern.exportChat('jsonl') 下载文件。支持 jsonl、json 和 txt。/api/chats/export 返回 result。saveAs、download、带 download 属性的 Blob 或 data 链接、XLSX.writeFile 可通过宿主导出。单文件最多 32 MB，支持常见文档、表格、图片和 ZIP。未激活时需确认。涉及 XLSX 的页面按需使用本地 SheetJS 0.20.3，授权文件在 public/vendor。无需开放宿主文件系统。
- [可选 Node 插件服务](../../../st-plugin-service/README.md)负责服务器插件。只适配已配置的 JSON 端点。插件设置、世界书本地覆盖与隐藏状态的存量浏览器数据仍按原来范围隔离。不能直接运行任意酒馆后端，也不依赖卡名或卡 ID 分派。

在 xingmengWeb 目录执行以下命令。Node 测试要求已安装独立插件服务依赖。后端请指定独立测试库。

```powershell
node --test web-app/tests/*.test.mjs st-plugin-service/tests/*.test.mjs
Set-Location backend
$env:TEST_DATABASE_URL='sqlite+aiosqlite:///:memory:'
.\.venv\Scripts\python.exe -m pytest -q tests/test_st_private.py tests/test_st_native.py tests/test_st_operations.py tests/test_st_state.py tests/test_st_display.py tests/test_m1_m2_story_memory_preflight.py tests/test_m1_auth_cards_st_import.py
```

插件面板依赖点击、拖动或手势时，应同时检查插件按钮、面板打开和实际下载文件。检查导出必须解析文件，避免把脚本自行弹出的成功通知当成验收依据。名为 scripts 的作者模块及远程 CDN 依赖可能独立失败。未覆盖通用 XHR、任意服务器插件、酒馆原生文件目录和浏览器扩展。旧版导入时已遗失的帮助脚本需要保留原存档并新建私有草稿对照。

## 消息、依赖与工作区

- 作者规则按 placement 区分玩家消息（1）与 AI 回复（2）。玩家侧只在命中富文本展示规则时使用独立帧，编辑与发给模型的原文保持不变。验收应检查两侧消息、按钮发送次数、保存后重开与下一轮变量变化。
- 沙箱通过 modules.js 映射支持的酒馆前端模块。dependencies.ts 仅替换已识别的常用资源版本和组合，保留未知地址与完整性校验。指定的 MVU 和 schema 模块优先尝试原模块，失败时可检查 Xingmeng.dependencyFallbacks。外部地图、媒体和其他第三方服务可能仍需联网。
- resources.js 经当前存档接口访问私有文件、快捷回复、设置和向量。backend/.st-private 必须持久化并限制访问。账号、存档、分支分区。私有上传单文件上限 8 MiB。可信插件如需同一文件工作区，按[插件部署说明](../../../st-plugin-service/README.md)配置。普通文件与检索无需 Node 服务。
- 向量使用本机 [BGE small zh v1.5](https://huggingface.co/Xenova/bge-small-zh-v1.5) 与 SQLite，512 维，单次编码最多 512 tokens。source/model 用于区分集合，计算统一使用本地模型。支持 insert、list、query、query-multi、delete、purge、purge-all。单机精确检索，生产前需规划私有目录的备份、清理和多实例一致性。

在 backend 目录的 Python 虚拟环境执行以下命令，下载并校验固定版本的模型。随后启动后端。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-st-vectors.txt
.\.venv\Scripts\python.exe prepare_st_vectors.py
```

[文件接口](https://github.com/SillyTavern/SillyTavern/blob/release/src/endpoints/files.js) · [向量接口](https://github.com/SillyTavern/SillyTavern/blob/release/src/endpoints/vectors.js)

## 上游接口依据

[酒馆前端扩展](https://docs.sillytavern.app/for-contributors/writing-extensions/) · [酒馆服务器插件](https://docs.sillytavern.app/for-contributors/server-plugins/) · [楼层接口声明](https://github.com/N0VI028/JS-Slash-Runner/blob/main/%40types/function/chat_message.d.ts) · [聊天服务](https://github.com/SillyTavern/SillyTavern/blob/release/src/endpoints/chats.js) · [世界书服务](https://github.com/SillyTavern/SillyTavern/blob/release/src/endpoints/worldinfo.js)
