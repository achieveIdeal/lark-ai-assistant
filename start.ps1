$ErrorActionPreference = "Continue"
# 启动项目：dsh web（若未运行）、后端服务（若未运行），并自动打开浏览器页面
& (Join-Path $PSScriptRoot "autostart.ps1")
Write-Host "Lark Assistant started at http://127.0.0.1:8787"
