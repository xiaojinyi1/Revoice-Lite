<#
.SYNOPSIS
Start Revoice Lite with the real local engines (faster-whisper + Qwen3-TTS).

.DESCRIPTION
Uses the persistent runtime in %LOCALAPPDATA%\RevoiceLite\venv and the two
models under the project's data\models directory.
Without -DataDir the project's default data directory is used.
With -Check, run the environment doctor only and exit.
Run with: powershell -ExecutionPolicy Bypass -File scripts\start-real.ps1 -Open
#>
param(
    [ValidateRange(1, 65535)]
    [int]$Port = 8765,
    [string]$BindHost = '127.0.0.1',
    [string]$DataDir = '',
    [switch]$Open,
    [switch]$Check
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$runtime = Join-Path $env:LOCALAPPDATA 'RevoiceLite\venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $runtime)) {
    Write-Error "Local real-engine runtime not found: $runtime. See docs\local-engines.md."
    exit 1
}

$whisperModel = Join-Path $root 'data\models\faster-whisper-small'
$qwenModel = Join-Path $root 'data\models\Qwen3-TTS-12Hz-0.6B-Base'
foreach ($required in @(
    @{ Path = (Join-Path $whisperModel 'model.bin'); Label = 'Whisper model' },
    @{ Path = (Join-Path $qwenModel 'model.safetensors'); Label = 'Qwen3-TTS model' }
)) {
    if (-not (Test-Path -LiteralPath $required.Path)) {
        Write-Error "$($required.Label) not found: $($required.Path). See docs\local-engines.md."
        exit 1
    }
}

if ($DataDir) {
    $env:REVOICE_DATA_DIR = if ([IO.Path]::IsPathRooted($DataDir)) { $DataDir } else { Join-Path $root $DataDir }
} else {
    Remove-Item Env:REVOICE_DATA_DIR -ErrorAction SilentlyContinue
}

# Real local inference on CUDA; no model or media is sent to an external API.
$env:REVOICE_ENGINE_MODE = 'real'
$env:REVOICE_WORKER_MODE = 'inline'
$env:REVOICE_WHISPER_MODEL = $whisperModel
$env:REVOICE_WHISPER_DEVICE = 'cuda'
$env:REVOICE_WHISPER_COMPUTE_TYPE = 'float16'
$env:REVOICE_QWEN_TTS_MODEL = $qwenModel
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONPATH = Join-Path $root 'src'

if ($Check) {
    Push-Location -LiteralPath $root
    try {
        & $runtime -m revoice_lite doctor
        exit $LASTEXITCODE
    } finally {
        Pop-Location
    }
}

$listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($listener) {
    Write-Error "Port $Port is already in use by PID $($listener.OwningProcess). Stop it or choose another -Port."
    exit 1
}

$url = "http://{0}:{1}" -f $BindHost, $Port
Write-Host "Revoice Lite - local real engines"
Write-Host "  ASR: faster-whisper small / CUDA float16"
Write-Host "  TTS: Qwen3-TTS 12Hz 0.6B Base / CUDA bfloat16"
Write-Host "  Open: $url   (Ctrl+C to stop)"
Write-Host "  First tasks load the models; GPU tasks run one at a time."

$arguments = @('-m', 'revoice_lite', 'serve', '--host', $BindHost, '--port', "$Port")
if ($Open) { $arguments += '--open' }
Push-Location -LiteralPath $root
try {
    & $runtime @arguments
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
