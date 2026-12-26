param(
    [ValidateSet("online", "offline", "offline-direct", "online-direct")]
    [string]$Mode = "online",
    [string]$Repo = $env:REVOICE_GITHUB_REPO,
    [string]$Tag = "v0.3.0",
    [string]$OutputPath,
    [string]$PayloadDirectory,
    [string]$ManifestPath,
    [string]$AppendArchivePath,
    [string]$StagingDirectory,
    [string[]]$MirrorPrefixes = @("https://gh-proxy.com/"),
    [switch]$KeepBuildFiles
)

$ErrorActionPreference = "Stop"
$isFixtureManifest = [bool]$ManifestPath
$isOffline = $Mode -in @("offline", "offline-direct")
$isOnlineDirect = $Mode -eq "online-direct"
$isDirect = $Mode -in @("offline-direct", "online-direct")
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$iconPath = Join-Path $repoRoot "desktop\src\assets\icon.ico"
$sevenZip = Join-Path $env:ProgramFiles "7-Zip\7z.exe"
$csc = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path -LiteralPath $csc)) { throw "找不到 .NET Framework x64 C# 编译器：$csc" }
if (-not (Test-Path -LiteralPath $sevenZip)) { throw "找不到 7-Zip：$sevenZip" }
if (-not (Test-Path -LiteralPath $iconPath)) { throw "找不到安装程序图标：$iconPath" }
$workRoot = Join-Path $repoRoot ".tmp\installer-bootstrap-build\$Mode"
New-Item -ItemType Directory -Force -Path $workRoot | Out-Null

function ConvertTo-CSharpString([string]$Value) {
    return '"' + $Value.Replace('\', '\\').Replace('"', '\"').Replace("`r", '\r').Replace("`n", '\n') + '"'
}

function Remove-BuildDirectory([string]$Path) {
    $allowedPrefix = [IO.Path]::GetFullPath($workRoot) + [IO.Path]::DirectorySeparatorChar
    $full = [IO.Path]::GetFullPath($Path)
    if (-not $full.StartsWith($allowedPrefix, [StringComparison]::OrdinalIgnoreCase)) { throw "拒绝清理构建目录之外的路径：$full" }
    if ([IO.Directory]::Exists($full)) { [IO.Directory]::Delete($full, $true) }
}

function Get-PayloadEntries([string]$Directory) {
    $installer = Get-ChildItem -LiteralPath $Directory -File | Where-Object { $_.Name -match '^Revoice-Lite-Setup-.+-x64\.exe$' } | Select-Object -First 1
    if (-not $installer) { throw "载荷目录中没有 Revoice-Lite-Setup-*-x64.exe：$Directory" }
    $parts = @(Get-ChildItem -LiteralPath $Directory -File | Where-Object { $_.Name -match '^Revoice-Lite-Setup-.+-x64-\d+\.bin$' } | Sort-Object Name)
    if ($parts.Count -lt 1) { throw "载荷目录中没有安装分卷（*-x64-*.bin）：$Directory" }
    $ordered = @($installer) + $parts
    $entries = @()
    foreach ($file in $ordered) {
        Write-Host ("计算 SHA-256：" + $file.Name)
        $hash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        $entries += [pscustomobject]@{ name = $file.Name; size = [long]$file.Length; sha256 = $hash; url = "" }
    }
    return $entries
}

if ($ManifestPath) {
    $manifest = Get-Content -LiteralPath (Resolve-Path $ManifestPath).Path -Raw -Encoding UTF8 | ConvertFrom-Json
    $manifest | Add-Member -NotePropertyName "offline" -NotePropertyValue $isOffline -Force
    $manifest | Add-Member -NotePropertyName "directTree" -NotePropertyValue $isDirect -Force
}
else {
    if ($isOnlineDirect) { throw "online-direct 需要 -ManifestPath 指向包含分片、URL、解压大小及整包 SHA-256 的发布清单。" }
    if (-not $PayloadDirectory) { $PayloadDirectory = Join-Path $repoRoot "dist\payload" }
    if (-not $isDirect -and -not (Test-Path -LiteralPath $PayloadDirectory)) { throw "载荷目录不存在：$PayloadDirectory" }
    if ($Mode -eq "online") {
        if ([string]::IsNullOrWhiteSpace($Repo)) {
            throw "在线安装器需要 GitHub 仓库：请传入 -Repo 用户名/仓库名，或设置环境变量 REVOICE_GITHUB_REPO。"
        }
        $Repo = $Repo.Trim()
        if ($Repo -notmatch '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$') { throw "GitHub 仓库格式应为 用户名/仓库名：$Repo" }
        if ($Tag -notmatch '^[A-Za-z0-9_.+-]+$') { throw "发布标签格式无效：$Tag" }
    }
    if ($isDirect) {
        if (-not $StagingDirectory) { $StagingDirectory = Join-Path $repoRoot ".runtime\desktop-stage\RevoiceLite-win32-x64" }
        if (-not (Test-Path -LiteralPath (Join-Path $StagingDirectory "RevoiceLite.exe"))) { throw "找不到完整应用暂存目录：$StagingDirectory" }
        $expanded = [long]0
        foreach ($file in Get-ChildItem -LiteralPath $StagingDirectory -Recurse -File -Force) { $expanded += [long]$file.Length }
        $entries = @()
        $rawName = "RevoiceLite.exe"
    }
    else {
        $entries = @(Get-PayloadEntries $PayloadDirectory)
        $rawName = [string]$entries[0].name
        $expanded = [long]0
    }
    if ($Mode -eq "online") {
        foreach ($entry in $entries) {
            $entry.url = "https://github.com/$Repo/releases/download/$Tag/" + [Uri]::EscapeDataString([string]$entry.name)
        }
    }
    $total = [long]0
    if ($isDirect) { $total = $expanded }
    else { foreach ($entry in $entries) { $total += [long]$entry.size } }
    $manifest = [pscustomobject]@{
        schema = 1
        version = "0.3.0"
        offline = $isOffline
        directTree = $isDirect
        channel = $Mode
        repository = $Repo
        tag = $Tag
        rawInstallerName = $rawName
        totalPayloadBytes = $total
        generatedAt = (Get-Date).ToUniversalTime().ToString("o")
        files = $entries
    }
    if ($Mode -eq "online") {
        $manifestOut = Join-Path $repoRoot "dist\online-manifest.json"
        $manifest | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $manifestOut -Encoding UTF8
    }
}

$files = @($manifest.files)
if (-not $isDirect -and $files.Count -lt 1) { throw "发布清单中没有文件。" }
$rawInstallerName = [string]$manifest.rawInstallerName
$version = [string]$manifest.version
$totalPayload = [long]$manifest.totalPayloadBytes
if ($totalPayload -le 0) {
    $totalPayload = 0
    foreach ($entry in $files) { $totalPayload += [long]$entry.size }
}
if ($isDirect -and $manifest.PSObject.Properties.Name -contains "expandedBytes" -and [long]$manifest.expandedBytes -gt 0) {
    $totalPayload = [long]$manifest.expandedBytes
}
$archiveSha256 = ""
if ($manifest.PSObject.Properties.Name -contains "archiveSha256") { $archiveSha256 = [string]$manifest.archiveSha256 }
if ($isOnlineDirect -and $archiveSha256 -notmatch '^[a-fA-F0-9]{64}$') { throw "在线直装清单缺少有效的 archiveSha256（重组后完整离线安装包的 SHA-256）。" }

$sb = New-Object System.Text.StringBuilder
[void]$sb.AppendLine("// Generated by desktop/installer/build-installer.ps1. Do not edit by hand.")
[void]$sb.AppendLine("namespace RevoiceInstaller")
[void]$sb.AppendLine("{")
[void]$sb.AppendLine("    internal sealed class PayloadFile")
[void]$sb.AppendLine("    {")
[void]$sb.AppendLine("        public readonly string Name;")
[void]$sb.AppendLine("        public readonly long Size;")
[void]$sb.AppendLine("        public readonly string Sha256;")
    [void]$sb.AppendLine("        public readonly string[] Urls;")
    [void]$sb.AppendLine("        public PayloadFile(string name, long size, string sha256, string[] urls) { Name = name; Size = size; Sha256 = sha256; Urls = urls; }")
[void]$sb.AppendLine("    }")
[void]$sb.AppendLine("    internal static class BuildManifest")
[void]$sb.AppendLine("    {")
[void]$sb.AppendLine("        public const string Version = " + (ConvertTo-CSharpString $version) + ";")
[void]$sb.AppendLine("        public const bool Offline = " + $(if ($isOffline) { "true" } else { "false" }) + ";")
[void]$sb.AppendLine("        public const bool DirectTree = " + $(if ($isDirect) { "true" } else { "false" }) + ";")
[void]$sb.AppendLine("        public const string RawInstallerName = " + (ConvertTo-CSharpString $rawInstallerName) + ";")
[void]$sb.AppendLine("        public const long TotalPayloadBytes = " + $totalPayload + "L;")
[void]$sb.AppendLine("        public const string ArchiveSha256 = " + (ConvertTo-CSharpString $archiveSha256.ToLowerInvariant()) + ";")
[void]$sb.AppendLine("        public static readonly PayloadFile[] Files = new PayloadFile[]")
[void]$sb.AppendLine("        {")
foreach ($entry in $files) {
    if (-not $entry.sha256 -or ([string]$entry.sha256) -notmatch '^[a-fA-F0-9]{64}$') { throw "清单中的 SHA-256 无效：$($entry.name)" }
    if ([long]$entry.size -le 0) { throw "清单中的文件大小无效：$($entry.name)" }
    if (-not $isOffline -and ([string]$entry.url -notmatch '^https://') -and -not ($isFixtureManifest -and ([string]$entry.url -match '^http://127\.0\.0\.1:\d+/'))) { throw "在线清单缺少 HTTPS 地址：$($entry.name)" }
    $candidateUrls = @([string]$entry.url)
    if (-not $isOffline) {
        foreach ($mirror in $MirrorPrefixes) {
            $base = ([string]$mirror).Trim()
            if (-not $base) { continue }
            if ($base -notmatch '^https://') { throw "下载镜像必须使用 HTTPS：$base" }
            if (-not $base.EndsWith('/')) { $base += '/' }
            $candidateUrls += $base + [string]$entry.url
        }
    }
    $candidateUrls = @($candidateUrls | Where-Object { $_ } | Select-Object -Unique)
    $urlArray = ($candidateUrls | ForEach-Object { ConvertTo-CSharpString ([string]$_) }) -join ", "
    [void]$sb.AppendLine("            new PayloadFile(" + (ConvertTo-CSharpString ([string]$entry.name)) + ", " + [long]$entry.size + "L, " + (ConvertTo-CSharpString ([string]$entry.sha256).ToLowerInvariant()) + ", new string[] { " + $urlArray + " }),")
}
[void]$sb.AppendLine("        };")
[void]$sb.AppendLine("    }")
[void]$sb.AppendLine("}")
$manifestCs = Join-Path $workRoot "Manifest.g.cs"
[IO.File]::WriteAllText($manifestCs, $sb.ToString(), (New-Object System.Text.UTF8Encoding($false)))

$stubPath = Join-Path $workRoot ("bootstrap-" + $Mode + ".exe")
if (Test-Path -LiteralPath $stubPath) { Remove-Item -LiteralPath $stubPath -Force }
$sources = @(
    (Join-Path $PSScriptRoot "bootstrap\Program.cs"),
    (Join-Path $PSScriptRoot "bootstrap\Engine.cs"),
    (Join-Path $PSScriptRoot "bootstrap\UI.cs"),
    $manifestCs
)
$compilerArgs = @("/nologo", "/target:winexe", "/optimize+", "/codepage:65001", "/utf8output", "/win32icon:$iconPath", "/out:$stubPath")
foreach ($reference in @("System.dll", "System.Core.dll", "System.Drawing.dll", "System.Windows.Forms.dll", "System.Net.Http.dll", "System.Security.dll", "Microsoft.CSharp.dll")) {
    $compilerArgs += "/reference:$reference"
}
if ($isOffline -or $isDirect) {
    $sevenDll = Join-Path (Split-Path $sevenZip) "7z.dll"
    if (-not (Test-Path -LiteralPath $sevenDll)) { throw "找不到 7z.dll：$sevenDll" }
    $compilerArgs += "/resource:$sevenZip,RevoiceTools.7z.exe"
    $compilerArgs += "/resource:$sevenDll,RevoiceTools.7z.dll"
}

if ($isDirect) {
    $uninstaller = Join-Path $workRoot "uninstaller.exe"
    if (Test-Path -LiteralPath $uninstaller) { Remove-Item -LiteralPath $uninstaller -Force }
    Write-Host "编译独立卸载程序..."
    & $csc /nologo /target:winexe /optimize+ /codepage:65001 /utf8output "/win32icon:$iconPath" "/reference:System.dll" "/reference:System.Windows.Forms.dll" "/out:$uninstaller" (Join-Path $PSScriptRoot "bootstrap\Uninstall.cs")
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $uninstaller)) { throw "卸载程序编译失败。" }
    $compilerArgs += "/resource:$uninstaller,Revoice.Uninstaller.exe"
}
$compilerArgs += $sources
Write-Host "编译 $Mode 引导安装程序..."
& $csc @compilerArgs
if ($LASTEXITCODE -ne 0) { throw "引导安装程序编译失败（csc exit $LASTEXITCODE）。" }
if (-not (Test-Path -LiteralPath $stubPath)) { throw "编译器没有生成引导程序。" }

if (-not $OutputPath) {
    $suffix = if ($isOffline) { "Offline" } else { "Online" }
    $OutputPath = Join-Path $repoRoot "dist\Revoice-Lite-$version-x64-$suffix.exe"
}
$outputFull = [IO.Path]::GetFullPath($OutputPath)
New-Item -ItemType Directory -Force -Path (Split-Path $outputFull -Parent) | Out-Null

if ($isOffline) {
    $archiveToAppend = $AppendArchivePath
    $archiveStage = $null
    if (-not $archiveToAppend) {
        if ($isDirect) { throw "单文件离线直装需要 -AppendArchivePath 指向预先压缩的完整应用 .7z 归档。" }
        if (-not $PayloadDirectory) { $PayloadDirectory = Join-Path $repoRoot "dist\payload" }
        $archiveStage = Join-Path $workRoot "archive-stage"
        Remove-BuildDirectory $archiveStage
        $payloadStage = Join-Path $archiveStage "payload"
        New-Item -ItemType Directory -Force -Path $payloadStage | Out-Null
        foreach ($entry in $files) {
            $source = Join-Path $PayloadDirectory ([string]$entry.name)
            if (-not (Test-Path -LiteralPath $source)) { throw "找不到内置载荷源文件：$source" }
            New-Item -ItemType HardLink -Path (Join-Path $payloadStage ([string]$entry.name)) -Target (Resolve-Path $source).Path | Out-Null
        }
        $archiveToAppend = Join-Path $workRoot "payload-store.7z"
        if (Test-Path -LiteralPath $archiveToAppend) { Remove-Item -LiteralPath $archiveToAppend -Force }
        Write-Host "生成单文件内置归档（Copy / 不重复压缩，约 5 GB，请稍候）..."
        Push-Location $archiveStage
        try {
            & $sevenZip a -t7z -mx=0 -ms=off -mmt=on -bd -bso0 -bsp0 $archiveToAppend payload
            if ($LASTEXITCODE -ne 0) { throw "7-Zip 创建归档失败（exit $LASTEXITCODE）。" }
        }
        finally { Pop-Location }
    }
    $archiveFull = (Resolve-Path -LiteralPath $archiveToAppend).Path
    if ($isDirect -and ((Get-Item -LiteralPath $stubPath).Length + (Get-Item -LiteralPath $archiveFull).Length) -ge 4294967296L) {
        throw "内置归档与引导程序超过 Windows 可加载的 4 GiB 上限，请提高压缩率后再构建。"
    }
    Write-Host "合成单文件离线安装程序（直接追加归档，不复制整包到内存）..."
    if (Test-Path -LiteralPath $outputFull) { Remove-Item -LiteralPath $outputFull -Force }
    $outStream = [IO.File]::Open($outputFull, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try {
        foreach ($partPath in @($stubPath, $archiveFull)) {
            $in = [IO.File]::OpenRead($partPath)
            try { $in.CopyTo($outStream, 4194304) } finally { $in.Dispose() }
        }
    }
    finally { $outStream.Dispose() }
    if (-not $KeepBuildFiles -and $archiveStage) {
        Remove-BuildDirectory $archiveStage
        Remove-Item -LiteralPath $archiveToAppend -Force -ErrorAction SilentlyContinue
    }
}
else {
    if (Test-Path -LiteralPath $outputFull) { Remove-Item -LiteralPath $outputFull -Force }
    Copy-Item -LiteralPath $stubPath -Destination $outputFull
    if ($AppendArchivePath) {
        $archiveFull = (Resolve-Path -LiteralPath $AppendArchivePath).Path
        $outStream = [IO.File]::Open($outputFull, [IO.FileMode]::Append, [IO.FileAccess]::Write, [IO.FileShare]::None)
        try { $in = [IO.File]::OpenRead($archiveFull); try { $in.CopyTo($outStream, 4194304) } finally { $in.Dispose() } } finally { $outStream.Dispose() }
    }
}

$result = Get-Item -LiteralPath $outputFull
Write-Host ("BUILT " + $result.FullName + " (" + $result.Length + " bytes)")
