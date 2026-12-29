<#
.SYNOPSIS
  Xingmeng Web 一键全栈开发启动脚本 (Windows PowerShell 5.1)
  自动拉起 Docker PG16/Redis7 -> 数据库迁移与种子 -> 后端(8000) / Web5主站(5173) / 零阉割沙箱(5174) / 后台控制台(5175)
#>
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$InfraDir = Join-Path $Root "infra"
$BackendDir = Join-Path $Root "backend"
$FrontendDir = Join-Path $Root "web-app\dist"
if (-not (Test-Path $FrontendDir)) { $FrontendDir = Join-Path $Root "frontend" }
$SandboxDir = Join-Path $Root "sandbox"
$AdminDir = Join-Path $Root "admin-web\dist"
if (-not (Test-Path $AdminDir)) { $AdminDir = Join-Path $Root "admin-web" }
$Py = Join-Path $BackendDir ".venv\Scripts\python.exe"
$Alembic = Join-Path $BackendDir ".venv\Scripts\alembic.exe"
$PidFile = Join-Path $Root ".dev-pids.json"

Write-Host "[1/4] 检查并拉起 Docker PostgreSQL 16 (pgvector) + Redis 7 ..." -ForegroundColor Cyan
Push-Location $InfraDir
docker compose up -d
Pop-Location

Write-Host "[2/4] 执行 Alembic 数据库迁移与幂等种子初始化 ..." -ForegroundColor Cyan
Push-Location $BackendDir
& $Alembic upgrade head
& $Py -m app.seed
Pop-Location

if (Test-Path $PidFile) {
  Write-Host "[提示] 检测到旧的 .dev-pids.json，先清理残留本地进程 ..." -ForegroundColor Yellow
  & (Join-Path $Root "stop-dev.ps1") | Out-Null
}

Write-Host "[3/4] 启动 5 个本地服务进程 (API / ARQ记忆Worker / Web主站 / 零阉割沙箱 / 后台控制台) ..." -ForegroundColor Cyan
$Arq = Join-Path $BackendDir ".venv\Scripts\arq.exe"
$pApi = Start-Process -FilePath $Py -ArgumentList "-m","uvicorn","app.main:app","--host","127.0.0.1","--port","8000" -WorkingDirectory $BackendDir -PassThru -WindowStyle Hidden
$pWorker = Start-Process -FilePath $Arq -ArgumentList "app.worker.WorkerSettings" -WorkingDirectory $BackendDir -PassThru -WindowStyle Hidden
$pFront = Start-Process -FilePath $Py -ArgumentList "-m","http.server","5173","--bind","127.0.0.1" -WorkingDirectory $FrontendDir -PassThru -WindowStyle Hidden
$pSandbox = Start-Process -FilePath $Py -ArgumentList "-m","http.server","5174","--bind","127.0.0.1" -WorkingDirectory $SandboxDir -PassThru -WindowStyle Hidden
$pAdmin = Start-Process -FilePath $Py -ArgumentList "-m","http.server","5175","--bind","127.0.0.1" -WorkingDirectory $AdminDir -PassThru -WindowStyle Hidden

@{
  api = $pApi.Id
  worker = $pWorker.Id
  frontend = $pFront.Id
  sandbox = $pSandbox.Id
  admin = $pAdmin.Id
} | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8

Write-Host "[4/4] 等待后端健康检查就绪 ..." -ForegroundColor Cyan
$ready = $false
for ($i = 0; $i -lt 25; $i++) {
  try {
    $res = Invoke-RestMethod -Uri "http://127.0.0.1:8000/ready" -TimeoutSec 2
    if ($res.status -eq "ready") { $ready = $true; break }
  } catch { Start-Sleep -Milliseconds 400 }
}

if (-not $ready) {
  Write-Host "[警告] 后端 /ready 尚未就绪，请检查日志。" -ForegroundColor Red
  exit 1
}

Write-Host ""
Write-Host "================ 星梦全栈开发环境已就绪 ================" -ForegroundColor Green
Write-Host "  Web5 商业主站   : http://127.0.0.1:5173/"
Write-Host "  独立后台控制台  : http://127.0.0.1:5175/  (admin / XingmengAdmin#2026)"
Write-Host "  零阉割渲染沙箱  : http://127.0.0.1:5174/frame.html"
Write-Host "  FastAPI Swagger : http://127.0.0.1:8000/docs"
Write-Host "  停止全部服务    : .\stop-dev.ps1"
Write-Host "========================================================" -ForegroundColor Green
