param(
    [Parameter(Mandatory = $true)]
    [string]$Repository,
    [string]$Tag = "v0.3.0",
    [string]$Version = "0.3.0",
    [string]$OfflineInstaller,
    [string]$OutputDirectory,
    [long]$ChunkBytes = 1600000000,
    [long]$ExpandedBytes = 7027472599,
    [string[]]$MirrorPrefixes = @("https://gh-proxy.com/"),
    [switch]$SkipBootstrap
)

$ErrorActionPreference = "Stop"
$scriptDir = $PSScriptRoot
$repoRoot = (Resolve-Path (Join-Path $scriptDir "..\..")).Path
if ([string]::IsNullOrWhiteSpace($Repository) -or $Repository -notmatch '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$') {
    throw "请指定 GitHub 仓库：-Repository 用户名/仓库名（或设置 REVOICE_GITHUB_REPO）。"
}
if ($Tag -notmatch '^[A-Za-z0-9_.+-]+$') { throw "发布标签格式无效：$Tag" }
if ($ChunkBytes -lt 1048576 -or $ChunkBytes -gt 2147483648L) { throw "ChunkBytes 必须在 1 MiB 到 2 GiB（2147483648）之间，GitHub Releases 单个资产最大 2 GiB。" }
if (-not $OfflineInstaller) { $OfflineInstaller = Join-Path $repoRoot "dist\Revoice-Lite-$Version-x64-Offline.exe" }
$offlineFull = (Resolve-Path -LiteralPath $OfflineInstaller).Path
if (-not $OutputDirectory) { $OutputDirectory = Join-Path $repoRoot "dist\github-release-$Tag" }
$releaseDir = [IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Force -Path $releaseDir | Out-Null

$offline = Get-Item -LiteralPath $offlineFull
$rawName = $offline.Name
if ($rawName -notmatch '^Revoice-Lite-.+-x64-Offline\.exe$') { throw "离线安装程序文件名不符合约定：$rawName" }
Write-Host ("源离线安装包：" + $offline.FullName + "（" + $offline.Length + " 字节）")
Write-Host "计算源离线安装包 SHA-256..."
$archiveHash = (Get-FileHash -LiteralPath $offline.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
$chunkCount = [long][Math]::Ceiling([double]$offline.Length / [double]$ChunkBytes)
if ($chunkCount -lt 1 -or $chunkCount -gt 99) { throw "分片数量异常：$chunkCount" }

$entries = @()
$buffer = New-Object byte[] (4 * 1024 * 1024)
$input = [IO.File]::OpenRead($offline.FullName)
try {
    for ($index = 1; $index -le $chunkCount; $index++) {
        $name = "Revoice-Lite-$Version-x64-Offline-{0:000}.bin" -f $index
        $target = Join-Path $releaseDir $name
        $temporary = $target + ".writing"
        if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force }
        $remaining = [Math]::Min([long]$ChunkBytes, [long]$offline.Length - $input.Position)
        $written = [long]0
        $sha = [Security.Cryptography.SHA256]::Create()
        $hash = $null
        $output = [IO.File]::Open($temporary, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
        try {
            while ($remaining -gt 0) {
                $want = [int][Math]::Min([long]$buffer.Length, $remaining)
                $read = $input.Read($buffer, 0, $want)
                if ($read -le 0) { throw "读取源离线安装程序时提前结束。" }
                $output.Write($buffer, 0, $read)
                [void]$sha.TransformBlock($buffer, 0, $read, $null, 0)
                $remaining -= $read
                $written += $read
            }
            $output.Flush($true)
            [void]$sha.TransformFinalBlock([byte[]]@(), 0, 0)
            $hash = ([BitConverter]::ToString($sha.Hash) -replace '-', '').ToLowerInvariant()
        }
        finally {
            $output.Dispose()
            $sha.Dispose()
        }
        if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Force }
        Move-Item -LiteralPath $temporary -Destination $target
        $entries += [pscustomobject]@{
            name = $name
            size = [long]$written
            sha256 = $hash
            url = "https://github.com/$Repository/releases/download/$Tag/$name"
        }
        Write-Host ("分片 $index / $chunkCount：" + $name + "（" + $written + " 字节）SHA-256 " + $hash)
    }
    if ($input.Position -ne $offline.Length) { throw "分片后源文件位置与总大小不一致。" }
}
finally {
    $input.Dispose()
}

$manifest = [ordered]@{
    schema = 1
    version = $Version
    channel = "online-direct"
    repository = $Repository
    tag = $Tag
    rawInstallerName = $rawName
    archiveSha256 = $archiveHash
    totalPayloadBytes = [long]$offline.Length
    expandedBytes = [long]$ExpandedBytes
    generatedAt = (Get-Date).ToUniversalTime().ToString("o")
    files = @($entries)
}
$manifestPath = Join-Path $releaseDir "release-manifest.json"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json -Depth 8), $utf8NoBom)
if (-not $SkipBootstrap) {
    $builder = Join-Path $scriptDir "..\installer\build-installer.ps1"
    $onlinePath = Join-Path $releaseDir "Revoice-Lite-$Version-x64-Online.exe"
    & $builder -Mode "online-direct" -ManifestPath $manifestPath -OutputPath $onlinePath -MirrorPrefixes $MirrorPrefixes
    if ($LASTEXITCODE -ne 0) { throw "在线安装器编译失败。" }
}

$lines = New-Object System.Collections.Generic.List[string]
foreach ($entry in $entries) { $lines.Add($entry.sha256 + "  " + $entry.name) }
$online = Get-ChildItem -LiteralPath $releaseDir -File | Where-Object { $_.Name -match '^Revoice-Lite-.+-x64-Online\.exe$' } | Select-Object -First 1
if ($online) {
    $onlineHash = (Get-FileHash -LiteralPath $online.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    $lines.Insert(0, ($onlineHash + "  " + $online.Name))
}
$manifestHash = (Get-FileHash -LiteralPath $manifestPath -Algorithm SHA256).Hash.ToLowerInvariant()
$lines.Add($manifestHash + "  release-manifest.json")
[IO.File]::WriteAllLines((Join-Path $releaseDir "SHA256SUMS.txt"), $lines.ToArray(), $utf8NoBom)

Write-Host ""
Write-Host ("发布资产目录：" + $releaseDir)
Write-Host ("离线整包 SHA-256：" + $archiveHash)
if ($online) { Write-Host ("在线安装器：" + $online.FullName + "（" + $online.Length + " 字节）") }
Write-Host "下一步：用 desktop/scripts/publish-release.ps1 上传该目录到 GitHub Releases。"
