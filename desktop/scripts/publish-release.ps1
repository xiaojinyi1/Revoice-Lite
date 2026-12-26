param(
    [string]$Repository = $env:REVOICE_GITHUB_REPO,
    [string]$Tag = "v0.3.0",
    [string]$ReleaseDirectory,
    [string]$NotesFile,
    [string]$Token = $(if ($env:GH_TOKEN) { $env:GH_TOKEN } else { $env:GITHUB_TOKEN }),
    [switch]$CreateRepository,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$scriptDir = $PSScriptRoot
$repoRoot = (Resolve-Path (Join-Path $scriptDir "..\..")).Path
if ([string]::IsNullOrWhiteSpace($Repository) -or $Repository -notmatch '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$') {
    throw "请指定 GitHub 仓库：-Repository 用户名/仓库名（或设置 REVOICE_GITHUB_REPO）。"
}
if ($Tag -notmatch '^[A-Za-z0-9_.+-]+$') { throw "发布标签格式无效：$Tag" }
if (-not $ReleaseDirectory) { $ReleaseDirectory = Join-Path $repoRoot "dist\github-release-$Tag" }
$releaseDir = (Resolve-Path -LiteralPath $ReleaseDirectory).Path
if (-not $NotesFile) { $NotesFile = Join-Path $repoRoot "desktop\release\RELEASE_NOTES.md" }
$manifestPath = Join-Path $releaseDir "release-manifest.json"
if (-not (Test-Path -LiteralPath $manifestPath)) { throw "发布目录缺少 release-manifest.json：$releaseDir" }
$manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ($manifest.repository -ne $Repository) { throw "安装器清单绑定的仓库是 $($manifest.repository)，与 -Repository $Repository 不一致。请使用相同仓库重新运行 prepare-online-release.ps1。" }
if ($manifest.tag -ne $Tag) { throw "安装器清单绑定的标签是 $($manifest.tag)，与 -Tag $Tag 不一致。请使用相同标签重新构建。" }

$checksumPath = Join-Path $releaseDir "SHA256SUMS.txt"
if (-not (Test-Path -LiteralPath $checksumPath)) { throw "发布目录缺少 SHA256SUMS.txt：$releaseDir" }
$desired = @()
foreach ($line in Get-Content -LiteralPath $checksumPath -Encoding UTF8) {
    if ($line -notmatch '^([a-fA-F0-9]{64})  (.+)$') { continue }
    $expectedHash = $Matches[1].ToLowerInvariant()
    $name = $Matches[2]
    $path = Join-Path $releaseDir $name
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "校验清单中的文件不存在：$name" }
    $file = Get-Item -LiteralPath $path
    if ($file.Length -gt 2147483648L) { throw "资产 $name 超过 GitHub Releases 单个文件 2 GiB 的上限，请使用 prepare-online-release.ps1 的分片。" }
    Write-Host ("校验 $name ...")
    $actualHash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualHash -ne $expectedHash) { throw "资产 $name 的 SHA-256 与校验清单不一致，已停止发布。" }
    $desired += [pscustomobject]@{ Name = $name; FullName = $file.FullName; Size = [long]$file.Length; Sha256 = $expectedHash }
}
if ($desired.Count -lt 1) { throw "发布目录中没有可上传的资产。" }
if (-not ($desired | Where-Object { $_.Name -eq "SHA256SUMS.txt" })) {
    $checksumFile = Get-Item -LiteralPath $checksumPath
    $checksumHash = (Get-FileHash -LiteralPath $checksumFile.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    $desired += [pscustomobject]@{ Name = "SHA256SUMS.txt"; FullName = $checksumFile.FullName; Size = [long]$checksumFile.Length; Sha256 = $checksumHash }
}

Write-Host ""
Write-Host "准备发布到 GitHub Releases："
Write-Host ("  仓库：https://github.com/" + $Repository)
Write-Host ("  标签：" + $Tag)
foreach ($item in $desired) { Write-Host ("  - " + $item.Name + "（" + $item.Size + " 字节）") }
Write-Host ""
if ($DryRun) {
    Write-Host "DryRun 完成：所有本地校验通过，未访问网络、未上传任何文件。"
    return
}
if ([string]::IsNullOrWhiteSpace($Token)) {
    throw "缺少 GitHub 访问令牌。请设置 GH_TOKEN 环境变量，或运行 gh auth login 后使用 gh。`n所需权限：经典令牌 public_repo（私有仓库用 repo）；细粒度令牌需要目标仓库的 Contents / Issues 等工作流所需权限，至少允许创建 Release 并上传资产。"
}

[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$apiBase = "https://api.github.com"
$apiHeaders = @{
    Authorization = "Bearer $Token"
    Accept = "application/vnd.github+json"
    "X-GitHub-Api-Version" = "2022-11-28"
    "User-Agent" = "RevoiceLite-Release-Publisher"
}

function Invoke-GitHubApi {
    param([string]$Method, [string]$Uri, $Body, [switch]$AllowMissing)
    $params = @{ Method = $Method; Uri = $Uri; Headers = $apiHeaders; ErrorAction = "Stop"; UseBasicParsing = $true }
    if ($null -ne $Body) {
        $params["ContentType"] = "application/json; charset=utf-8"
        $params["Body"] = [Text.Encoding]::UTF8.GetBytes(($Body | ConvertTo-Json -Depth 8))
    }
    try {
        return Invoke-RestMethod @params
    }
    catch {
        $status = 0
        $detail = $_.Exception.Message
        if ($_.Exception.Response) {
            $status = [int]$_.Exception.Response.StatusCode
            try {
                $reader = New-Object IO.StreamReader($_.Exception.Response.GetResponseStream())
                $raw = $reader.ReadToEnd()
                $reader.Dispose()
                $parsed = $raw | ConvertFrom-Json
                if ($parsed.message) { $detail = [string]$parsed.message }
                if ($parsed.errors) { $detail += " " + ($parsed.errors | ConvertTo-Json -Depth 5 -Compress) }
            }
            catch { }
        }
        if ($AllowMissing -and $status -eq 404) { return $null }
        throw "GitHub API $Method 失败（HTTP $status）：$detail"
    }
}

Invoke-GitHubApi -Method "GET" -Uri "$apiBase/user" | Out-Null
$repoInfo = Invoke-GitHubApi -Method "GET" -Uri "$apiBase/repos/$Repository" -AllowMissing
if (-not $repoInfo) {
    if (-not $CreateRepository) {
        throw "仓库 $Repository 不存在或当前令牌无权访问。`n请先在 GitHub 创建一个公开仓库（建议初始化 README），然后重试；或使用 -CreateRepository 在已认证的个人账户下自动创建。"
    }
    $me = Invoke-GitHubApi -Method "GET" -Uri "$apiBase/user"
    $owner, $repoName = $Repository.Split("/", 2)
    if ($me.login -ine $owner) { throw "-CreateRepository 只能在当前令牌对应账户 $($me.login) 下创建仓库；请把仓库写成 $($me.login)/$repoName 并在发布后重新构建安装器。" }
    $repoInfo = Invoke-GitHubApi -Method "POST" -Uri "$apiBase/user/repos" -Body @{
        name = $repoName
        description = "Revoice Lite - 本地 AI 配音桌面端下载与发布"
        homepage = "https://github.com/$Repository"
        private = $false
        has_issues = $true
        has_wiki = $false
        auto_init = $true
    }
    Start-Sleep -Seconds 2
}
if ($repoInfo.private) { Write-Host "注意：这是私有仓库，只有被邀请的成员能看到和下载。" }

$release = Invoke-GitHubApi -Method "GET" -Uri "$apiBase/repos/$Repository/releases/tags/$Tag" -AllowMissing
if (-not $release) {
    # A draft is not yet addressable by tag through the endpoint above.
    $openDrafts = @(Invoke-GitHubApi -Method "GET" -Uri "$apiBase/repos/$Repository/releases?per_page=100" | ForEach-Object { $_ } | Where-Object { $_.tag_name -eq $Tag -and $_.draft })
    $release = $openDrafts | Sort-Object created_at -Descending | Select-Object -First 1
    if ($release) {
        Write-Host ("继续上传到已有草稿 Release：" + $release.html_url)
    }
}
if (-not $release) {
    $notes = "Revoice Lite $Tag Windows x64 发布包。下载 Online.exe 即可在线获取完整资源，文件均经过 SHA-256 校验。"
    if (Test-Path -LiteralPath $NotesFile) { $notes = [IO.File]::ReadAllText($NotesFile, [Text.Encoding]::UTF8) }
    # Keep the release private until every asset is uploaded and its size verified.
    $release = Invoke-GitHubApi -Method "POST" -Uri "$apiBase/repos/$Repository/releases" -Body @{
        tag_name = $Tag
        name = "Revoice Lite $Tag"
        body = $notes
        draft = $true
        prerelease = $false
    }
    Write-Host ("已创建草稿 Release，全部资产校验通过后公开：" + $release.html_url)
}
else {
    $publishedNotes = "Revoice Lite $Tag Windows x64 发布包。下载 Online.exe 即可在线获取完整资源，文件均经过 SHA-256 校验。"
    if (Test-Path -LiteralPath $NotesFile) { $publishedNotes = [IO.File]::ReadAllText($NotesFile, [Text.Encoding]::UTF8) }
    if ($release.body -ne $publishedNotes) {
        $release = Invoke-GitHubApi -Method "PATCH" -Uri "$apiBase/repos/$Repository/releases/$($release.id)" -Body @{ body = $publishedNotes }
        Write-Host "已更新 Release 说明。"
    }
}

$curlExe = Join-Path $env:SystemRoot "System32\curl.exe"
if (-not (Test-Path -LiteralPath $curlExe)) { throw "找不到 curl.exe，无法流式上传大文件。" }
function Write-CurlAuthConfig {
    $path = Join-Path ([IO.Path]::GetTempPath()) ("revoice-curl-auth-" + [Guid]::NewGuid().ToString("N") + ".cfg")
    $escapedToken = $Token.Replace("\", "\\").Replace('"', '\"')
    [IO.File]::WriteAllText($path, "header = `"Authorization: Bearer $escapedToken`"`r`n", (New-Object Text.UTF8Encoding($false)))
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    & "$env:SystemRoot\System32\icacls.exe" $path /inheritance:r /grant:r "*${sid}:(R,W)" | Out-Null
    if ($LASTEXITCODE -ne 0) { Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue; throw "无法保护临时认证配置的访问权限。" }
    return $path
}
$existingAssets = @(Invoke-GitHubApi -Method "GET" -Uri "$apiBase/repos/$Repository/releases/$($release.id)/assets?per_page=100" | ForEach-Object { $_ })
foreach ($item in $desired) {
    $same = @($existingAssets | Where-Object { $_.name -eq $item.Name })
    $reuse = $false
    foreach ($asset in $same) {
        if ($reuse) {
            Invoke-GitHubApi -Method "DELETE" -Uri "$apiBase/repos/$Repository/releases/assets/$($asset.id)" | Out-Null
        }
        elseif ([long]$asset.size -eq $item.Size -and [string]$asset.digest -eq "sha256:$($item.Sha256)") {
            Write-Host ("已存在且大小与 SHA-256 一致，跳过上传：" + $item.Name)
            $reuse = $true
        }
        else {
            Write-Host ("内容已变化或尚无远端摘要，替换资产：" + $item.Name)
            Invoke-GitHubApi -Method "DELETE" -Uri "$apiBase/repos/$Repository/releases/assets/$($asset.id)" | Out-Null
        }
    }
    if ($reuse) { continue }
    Write-Host ("上传 " + $item.Name + "（" + [Math]::Round($item.Size / 1MB, 1) + " MiB）...")
    $uploadUri = "https://uploads.github.com/repos/$Repository/releases/$($release.id)/assets?name=" + [Uri]::EscapeDataString($item.Name)
    $responseFile = Join-Path ([IO.Path]::GetTempPath()) ("revoice-upload-" + [Guid]::NewGuid().ToString("N") + ".json")
    $curlAuthConfig = Write-CurlAuthConfig
    try {
        $curlArgs = @(
            "--config", $curlAuthConfig,
            "--ssl-no-revoke",
            "--silent", "--show-error", "--output", $responseFile, "--write-out", "%{http_code}",
            "--request", "POST",
            "--header", "Accept: application/vnd.github+json",
            "--header", "X-GitHub-Api-Version: 2022-11-28",
            "--header", "Content-Type: application/octet-stream",
            "--upload-file", $item.FullName,
            $uploadUri
        )
        $statusText = & $curlExe @curlArgs
        $curlExit = $LASTEXITCODE
        $responseBody = if (Test-Path -LiteralPath $responseFile) { Get-Content -LiteralPath $responseFile -Raw -Encoding UTF8 } else { "" }
        if ($curlExit -ne 0 -or [int]$statusText -ne 201) {
            $message = $responseBody
            try { $parsed = $responseBody | ConvertFrom-Json; if ($parsed.message) { $message = [string]$parsed.message } } catch { }
            throw "上传 $($item.Name) 失败（curl=$curlExit，HTTP $statusText）：$message"
        }
        $asset = $responseBody | ConvertFrom-Json
        Write-Host ("已上传：" + $asset.browser_download_url)
    }
    finally {
        if ($curlAuthConfig -and (Test-Path -LiteralPath $curlAuthConfig)) { Remove-Item -LiteralPath $curlAuthConfig -Force -ErrorAction SilentlyContinue }
        if (Test-Path -LiteralPath $responseFile) { Remove-Item -LiteralPath $responseFile -Force -ErrorAction SilentlyContinue }
    }
}

$uploaded = @(Invoke-GitHubApi -Method "GET" -Uri "$apiBase/repos/$Repository/releases/$($release.id)/assets?per_page=100" | ForEach-Object { $_ })
foreach ($item in $desired) {
    $verified = $false
    foreach ($candidate in $uploaded) {
        $sameDigest = (-not $candidate.digest) -or ([string]$candidate.digest -eq "sha256:$($item.Sha256)")
        if ([string]$candidate.name -eq $item.Name -and [long]$candidate.size -eq [long]$item.Size -and [string]$candidate.state -eq "uploaded" -and $sameDigest) {
            $verified = $true
            break
        }
    }
    if (-not $verified) { throw "发布后核对失败：$($item.Name) 不存在、尚未上传完成或大小不一致。" }
}
if ($release.draft) {
    $release = Invoke-GitHubApi -Method "PATCH" -Uri "$apiBase/repos/$Repository/releases/$($release.id)" -Body @{
        draft = $false
        prerelease = $false
        make_latest = "true"
    }
    Write-Host "全部资产已校验，Release 已公开。"
}
Write-Host ""
Write-Host ("发布完成：" + $release.html_url)
Write-Host "把 Revoice-Lite-0.3.0-x64-Online.exe 或上面的 Release 页面链接发给用户即可。"
