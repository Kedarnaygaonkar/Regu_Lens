# Local Windows launcher for the portable runtime in this checkout.
$ErrorActionPreference = 'Stop'
$project = $PSScriptRoot
$runtime = Join-Path $project '.runtime'
$python = Join-Path $project '.venv\Scripts\python.exe'
$env:PYTHONUTF8 = '1'
$env:STORAGE_BACKEND = 'mongodb'
$env:MONGODB_URI = 'mongodb://127.0.0.1:27187'
$env:MONGODB_DATABASE = 'ReguLens'
$env:LLM_PROVIDER = 'local_extractive'
$env:EMBEDDING_PROVIDER = 'local'
$env:EMBEDDING_DIMENSIONS = '384'
$env:UPLOAD_DIR = Join-Path $runtime 'uploads'
$env:TESSERACT_CMD = Join-Path $runtime 'ocr\tesseract.exe'
$env:CITATION_MIN_SCORE = '0.22'
$env:NEXT_TELEMETRY_DISABLED = '1'
$env:INTERNAL_API_URL = 'http://127.0.0.1:8000'

function Start-ReguLensService($Name, $Port, $Directory, $Exe, $Arguments) {
    $record = Join-Path $runtime "$Name.pid"
    $existing = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
    if ($existing) {
        if ((Test-Path -LiteralPath $record) -and $existing.OwningProcess -eq [int](Get-Content -LiteralPath $record)) {
            return
        }
        throw "Port $Port is occupied by another service."
    }
    $process = Start-Process -FilePath $Exe -WorkingDirectory $Directory -ArgumentList $Arguments -WindowStyle Hidden -PassThru -RedirectStandardOutput "$runtime\$Name.out" -RedirectStandardError "$runtime\$Name.err"
    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    while ($timer.Elapsed.TotalSeconds -lt 45) {
        Start-Sleep -Milliseconds 100
        if ($process.HasExited) { throw "$Name exited. Check $runtime\$Name.err" }
        # Avoid repeated CIM queries while the server is still importing modules.
        $ports = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
        if ($Port -notin $ports.Port) { continue }
        $listen = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        if ($listen) {
            # Python's Windows environment launcher can create a child interpreter.
            $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$($listen.OwningProcess)"
            if (($owner.ProcessId -ne $process.Id) -and ($owner.ParentProcessId -ne $process.Id)) {
                throw "Unexpected process on port $Port."
            }
            $owner.ProcessId | Set-Content -LiteralPath $record
            return
        }
    }
    throw "$Name did not start. Check $runtime\$Name.err"
}
Start-ReguLensService 'mongo' 27187 $runtime "$runtime\mongo\mongod.exe" '--dbpath db --bind_ip 127.0.0.1 --port 27187 --logpath mongo.log --logappend --wiredTigerCacheSizeGB 0.5'
Start-ReguLensService 'api' 8000 "$project\backend" $python '-m uvicorn app.main:app --host 127.0.0.1 --port 8000'
if ((Invoke-RestMethod 'http://127.0.0.1:8000/health').status -ne 'healthy') { throw 'Database unavailable' }
Start-ReguLensService 'ui' 3000 "$project\frontend" (Get-Command node.exe).Source 'node_modules/next/dist/bin/next start --hostname 127.0.0.1 --port 3000'
Write-Output 'ReguLens is ready at http://127.0.0.1:3000'
