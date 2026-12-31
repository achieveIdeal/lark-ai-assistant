$ErrorActionPreference = "SilentlyContinue"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$logDir = Join-Path $root "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

function Test-LocalPort([int]$port) {
  $client = New-Object System.Net.Sockets.TcpClient
  try {
    $iar = $client.BeginConnect("127.0.0.1", $port, $null, $null)
    if ($iar.AsyncWaitHandle.WaitOne(500)) {
      $client.EndConnect($iar)
      return $true
    }
    return $false
  } catch {
    return $false
  } finally {
    $client.Close()
  }
}

# 1) 启动 dsh web（3080），未加 --no-open，会自行在浏览器打开 Harness 界面
if (-not (Test-LocalPort 3080)) {
  $dshBin = Join-Path $env:APPDATA "npm\node_modules\@deepseek-ai\dsh\lib\bin.js"
  $node = (Get-Command node.exe -ErrorAction SilentlyContinue).Source
  if (-not $node) { $node = "C:\Program Files\nodejs\node.exe" }
  if ((Test-Path $dshBin) -and (Test-Path $node)) {
    Start-Process -FilePath $node -ArgumentList "`"$dshBin`"", "web", "--port", "3080" `
      -WindowStyle Hidden -WorkingDirectory $root `
      -RedirectStandardOutput (Join-Path $logDir "dsh-web.log") `
      -RedirectStandardError (Join-Path $logDir "dsh-web.err.log")
  }
}

# 2) 启动 FastAPI 后端（8787）
if (-not (Test-LocalPort 8787)) {
  $py = "C:\Users\Odoo Dev\AppData\Local\Programs\Python\Python312\python.exe"
  if (-not (Test-Path $py)) { $py = "python.exe" }
  Start-Process -FilePath $py `
    -ArgumentList "-X", "utf8", "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8787" `
    -WorkingDirectory (Join-Path $root "backend") -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $logDir "backend.log") `
    -RedirectStandardError (Join-Path $logDir "backend.err.log")
}

# 3) 等待后端就绪后自动在浏览器打开项目页面
for ($i = 0; $i -lt 40; $i++) {
  if (Test-LocalPort 8787) { break }
  Start-Sleep -Milliseconds 500
}
Start-Sleep -Milliseconds 300
Start-Process "http://127.0.0.1:8787"
