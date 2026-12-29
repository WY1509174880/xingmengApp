$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$PidFile = Join-Path $Root ".dev-pids.json"
if (-not (Test-Path $PidFile)) {
  Write-Host "未找到 .dev-pids.json，无运行中的本地服务。"
  exit 0
}
$pids = Get-Content $PidFile -Raw | ConvertFrom-Json
foreach ($k in @("api", "worker", "frontend", "sandbox", "admin")) {
  $procId = $pids.$k
  if ($procId) {
    Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
  }
}
Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
Write-Host "已停止全部星梦本地开发服务 (8000 / 5173 / 5174 / 5175)。" -ForegroundColor Green
