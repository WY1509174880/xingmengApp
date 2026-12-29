# One-click PostgreSQL 16 logical backup script for Xingmeng Web (M6.3)
param(
    [string]$OutDir = "$PSScriptRoot\backups"
)
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$ts = Get-Date -Format "yyyyMMdd_HHmmss"
$outFile = Join-Path $OutDir "xingmeng_web_$ts.sql"
Write-Host "Backing up PostgreSQL 16 (xingmeng-web-postgres) -> $outFile ..."
docker exec xingmeng-web-postgres pg_dump -U xingmeng -d xingmeng_web | Out-File -FilePath $outFile -Encoding utf8
Write-Host "Backup complete: $outFile"
