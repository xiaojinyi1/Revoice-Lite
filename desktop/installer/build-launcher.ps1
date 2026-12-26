param(
    [string]$OutputPath = (Join-Path $PSScriptRoot '..\..\dist\Revoice-Lite-Setup-0.3.0-x64.exe')
)

$ErrorActionPreference = 'Stop'
$compiler = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler)) {
    throw 'The .NET Framework 4.x C# compiler was not found.'
}

$output = [System.IO.Path]::GetFullPath($OutputPath)
$outputDirectory = Split-Path -Parent $output
$null = New-Item -ItemType Directory -Path $outputDirectory -Force
$icon = Join-Path $PSScriptRoot '..\src\assets\icon.ico'
$source = Join-Path $PSScriptRoot 'Launcher.cs'

& $compiler /nologo /target:winexe /optimize+ /codepage:65001 /win32icon:$icon /r:System.Windows.Forms.dll "/out:$output" $source
if ($LASTEXITCODE -ne 0) {
    throw "Launcher compilation failed with exit code $LASTEXITCODE."
}
Write-Output "Installer launcher built: $output"

# Publish checksums for the entry point, payload and every data slice together.
$files = @(Get-ChildItem -LiteralPath $outputDirectory -Recurse -File |
    Where-Object { $_.Name -ne 'SHA256SUMS.txt' } |
    Sort-Object FullName)
$lines = foreach ($file in $files) {
    $relative = $file.FullName.Substring($outputDirectory.Length + 1).Replace('\', '/')
    $digest = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    "$digest  $relative"
}
[System.IO.File]::WriteAllLines((Join-Path $outputDirectory 'SHA256SUMS.txt'), [string[]]$lines, [System.Text.UTF8Encoding]::new($false))
Write-Output "SHA256SUMS.txt updated ($($files.Count) files)."
