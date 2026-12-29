# 星梦可选酒馆插件服务

这是单独部署的 Node.js 进程。批量修改、静默推理和下载由 Web 兼容包与星梦后端完成，关掉本进程只影响需要插件的请求。当前提供工作区文件列表与骰子路由，计算使用 @dice-roller/rpg-dice-roller。它没有读取业务数据库的需求。

## 启动

在本目录使用 Node.js 22 或更新版本。首次安装和测试用以下命令。

```powershell
npm ci --ignore-scripts
npm test
npm start
```

在另外一个终端运行以下命令确认插件与端口，随后在**同一个终端**启动星梦后端。已在运行的后端需要重启才能读取新配置。环境变量仅影响当前进程及其子进程。如果已有路由，合并 JSON 后再启动。

```powershell
Invoke-RestMethod http://127.0.0.1:18761/health
$env:ST_PLUGIN_ROUTES='{"GET /api/plugins/resources/list":18761,"GET /api/plugins/dice/status":18761,"POST /api/plugins/dice/roll":18761}'
$env:ST_WORKSPACE_PLUGINS='["resources"]'
Set-Location ../backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

可将同名配置放到后端受控配置文件中持久化。本地验证没有改写 .env。Web 端通过当前存档的鉴权接口访问插件，浏览器不能直接连接本端口。使用容器部署时，回环地址必须对后端可见。未配置路由时返回 404，已配置但服务退出时返回 502。

## 接入新的端点

1. 将审阅过的 ESM 或 CommonJS 模块放在 plugins 下。模块需导出 info.id 与 async init(router)，可选 exit()。服务按酒馆约定挂载在 /api/plugins/{id}。示例见 plugins/dice.mjs。
2. 在 plugins.json 添加相对路径 module 与精确 routes。重启服务，在 /health 核对清单，并在后端单独配置允许的 HTTP 方法和完整路径。只支持固定路径的 GET/POST JSON。重启后端，再验证未登记的路径返回 404。
3. 卡片可调用 await Xingmeng.rollDice('4d6kh3') 或 await Xingmeng.callPlugin('dice/roll',{notation:'1d20+3'})。同样支持 fetch('/api/plugins/dice/status') 和 jQuery.ajax。计算返回 total、notation 和 output。
4. 停用时先去掉后端对应路由并重启，再从清单删除不使用的模块并重启插件服务。多个插件共用此进程。需要不同权限的插件请另开进程。

模块具有 Node 进程权限。仅安装管理员信任的模块，请使用独立低权限账户并避免注入主站密钥。卡片上传不会安装服务器插件。依赖酒馆完整账户体系、其他中间件或 WebSocket 的插件仍需核对所需接口。当前桥接不透传主站凭证或插件自定义目的地址，不能把有跨用户状态的插件直接开放给所有用户。

## 文件工作区

保持 st-plugin-service 与 backend 同级。插件若要使用工作区，需在 plugins.json 声明 workspace 为 true，并在后端 ST_WORKSPACE_PLUGINS 登记相同 ID。两个进程须能访问同一 backend/.st-private/workspaces 目录。这个目录须与公开上传目录隔离。端口仅供受信任的本地后端使用，请勿向公网代理转发。

插件在请求内可使用 req.user.directories、req.user.profile.handle，或从 ../src/users.js 引入 getUserDirectories 和 getAllUserHandles。每次仅提供当前账号、存档与分支对应的工作区。示例见 plugins/resources.mjs。src/util.js 和 src/constants.js 只实现部分辅助函数与常量。chats、characters、worlds 目录不自动同步业务数据库。请通过星梦已有接口读写剧情。工作区为路径约定，无法约束可信 Node 模块自行使用操作系统权限。

[酒馆服务插件协议](https://docs.sillytavern.app/for-contributors/server-plugins/)
