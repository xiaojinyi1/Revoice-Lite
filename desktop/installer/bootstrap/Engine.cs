using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using Microsoft.Win32;

namespace RevoiceInstaller
{
    internal sealed class InstallerEngine
    {
        private const long InstalledEstimateBytes = 6900000000L;
        private readonly InstallerOptions options;
        private readonly string cacheDir;
        private readonly CancellationToken cancelToken;
        private readonly Action<ProgressInfo> progress;
        private readonly Stopwatch reportClock = Stopwatch.StartNew();
        private volatile bool installing;
        private int preferredRoute;

        public bool IsInstalling { get { return installing; } }

        public InstallerEngine(InstallerOptions options, string cacheDir, CancellationToken cancelToken, Action<ProgressInfo> progress)
        {
            this.options = options;
            this.cacheDir = cacheDir;
            this.cancelToken = cancelToken;
            this.progress = progress;
        }

        public InstallResult Run()
        {
            string rawInstaller = null;
            string installDir = ResolveInstallDir();
            Stopwatch elapsed = Stopwatch.StartNew();
            try
            {
                Directory.CreateDirectory(cacheDir);
                InstallerLog.Write("Mode=" + (BuildManifest.Offline ? "offline" : "online") + "; target=" + installDir + "; cache=" + cacheDir);
                CheckCancel();
                EnsureFreeSpace(installDir);
                if (BuildManifest.DirectTree)
                {
                    if (BuildManifest.Offline)
                    {
                        InstallTree(installDir, Assembly.GetExecutingAssembly().Location, true);
                    }
                    else
                    {
                        DownloadPayload();
                        string verifiedArchive = AssembleDownloadedArchive();
                        InstallTree(installDir, verifiedArchive, false);
                    }
                }
                else
                {
                    if (BuildManifest.Offline)
                    {
                        rawInstaller = ExtractEmbeddedPayload();
                    }
                    else
                    {
                        rawInstaller = DownloadPayload();
                    }
                    RunRawInstaller(rawInstaller, installDir);
                }
                string installedExe = Path.Combine(installDir, "RevoiceLite.exe");
                if (!File.Exists(installedExe))
                {
                    throw new InstallerException("安装程序已结束，但没有找到 RevoiceLite.exe。\r\n请检查安装目录，或查看日志后再试。");
                }
                CleanupCache();
                InstallerLog.Write("Installed successfully in " + elapsed.Elapsed.TotalSeconds.ToString("0.0") + "s: " + installedExe);
                Publish(new ProgressInfo
                {
                    Stage = InstallStage.Completed,
                    Fraction = 1.0,
                    Headline = "安装完成",
                    Detail = "Revoice Lite 0.3.0 已安装完成，完整本地 AI 资源已就绪。",
                    Stats = "安装位置：" + installedExe,
                    Hint = "现在可以启动应用，在独立桌面窗口中离线使用。"
                });
                return new InstallResult { Success = true, ExitCode = 0, InstalledExe = installedExe, CacheDir = cacheDir, LogPath = InstallerLog.PathName };
            }
            catch (OperationCanceledException)
            {
                InstallerLog.Write("Cancelled by user after " + elapsed.Elapsed.TotalSeconds.ToString("0.0") + "s");
                return new InstallResult { Cancelled = true, ExitCode = 5, Error = "已取消，已下载或已解压的部分会保留，以便继续。", CacheDir = cacheDir, LogPath = InstallerLog.PathName };
            }
            catch (Exception error)
            {
                InstallerLog.Write("FAILED after " + elapsed.Elapsed.TotalSeconds.ToString("0.0") + "s: " + error);
                string message = error is InstallerException ? error.Message : "安装过程中发生错误：" + error.Message;
                return new InstallResult { Success = false, ExitCode = 1, Error = message, CacheDir = cacheDir, LogPath = InstallerLog.PathName };
            }
        }

        private string ResolveInstallDir()
        {
            if (!String.IsNullOrWhiteSpace(options.InstallDir)) return Path.GetFullPath(options.InstallDir);
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            return Path.Combine(Path.Combine(Path.Combine(local, "Programs"), "Revoice Lite"));
        }

        private void CheckCancel()
        {
            if (cancelToken.IsCancellationRequested) throw new OperationCanceledException(cancelToken);
        }

        private void Publish(ProgressInfo info)
        {
            Action<ProgressInfo> callback = progress;
            if (callback != null)
            {
                try { callback(info); }
                catch (Exception error) { InstallerLog.Write("Progress callback warning: " + error.Message); }
            }
        }

        private void Report(InstallStage stage, bool indeterminate, double fraction, string headline, string detail, string stats, string hint, bool force)
        {
            if (!force && reportClock.ElapsedMilliseconds < 120) return;
            reportClock.Restart();
            Publish(new ProgressInfo
            {
                Stage = stage, Indeterminate = indeterminate, Fraction = fraction,
                Headline = headline, Detail = detail, Stats = stats, Hint = hint
            });
        }

        private void EnsureFreeSpace(string installDir)
        {
            try
            {
                const long reserveBytes = 536870912L;
                if (BuildManifest.DirectTree)
                {
                    string installRoot = Path.GetPathRoot(Path.GetFullPath(installDir));
                    long installRequired = BuildManifest.TotalPayloadBytes + reserveBytes;
                    if (!BuildManifest.Offline && String.Equals(installRoot, Path.GetPathRoot(Path.GetFullPath(cacheDir)), StringComparison.OrdinalIgnoreCase))
                    {
                        long largestPart = 0;
                        foreach (PayloadFile file in BuildManifest.Files) largestPart = Math.Max(largestPart, file.Size);
                        installRequired = BuildManifest.TotalPayloadBytes + DownloadBytes() + largestPart + reserveBytes;
                    }
                    RequireSpace(installRoot, installRequired, "安装与在线缓存的磁盘");
                    if (!BuildManifest.Offline)
                    {
                        long cacheRequired = DownloadBytes() + 536870912L;
                        foreach (PayloadFile file in BuildManifest.Files) cacheRequired = Math.Max(cacheRequired, DownloadBytes() + file.Size + reserveBytes);
                        RequireSpace(Path.GetPathRoot(Path.GetFullPath(cacheDir)), cacheRequired, "安装缓存所在的磁盘");
                    }
                }
                else
                {
                    long required = BuildManifest.TotalPayloadBytes + InstalledEstimateBytes;
                    RequireSpace(Path.GetPathRoot(Path.GetFullPath(cacheDir)), required, "安装缓存所在的磁盘");
                }
            }
            catch (InstallerException) { throw; }
            catch (Exception error) { InstallerLog.Write("Free-space check warning: " + error.Message); }
        }

        private static void RequireSpace(string root, long required, string purpose)
        {
            DriveInfo drive = new DriveInfo(root);
            if (drive.IsReady && drive.AvailableFreeSpace < required)
            {
                throw new InstallerException(String.Format(
                    "磁盘可用空间不足。\r\n\r\n{0}需要至少 {1} 可用空间（下载缓存、完整资源与程序会短暂同时存在），当前只有 {2}。\r\n请清理磁盘空间后重试。",
                    purpose, FormatBytes(required), FormatBytes(drive.AvailableFreeSpace)));
            }
        }

        private static long DownloadBytes()
        {
            long total = 0;
            foreach (PayloadFile file in BuildManifest.Files) total += file.Size;
            return total;
        }

        private void CleanupCache()
        {
            if (options.KeepCache) return;
            try
            {
                bool isOurCache = cacheDir.IndexOf("RevoiceLite", StringComparison.OrdinalIgnoreCase) >= 0;
                if (isOurCache && Directory.Exists(cacheDir))
                {
                    Directory.Delete(cacheDir, true);
                    InstallerLog.Write("Removed installer cache: " + cacheDir);
                }
                else if (!isOurCache)
                {
                    InstallerLog.Write("Kept external test cache: " + cacheDir);
                }
            }
            catch (Exception error)
            {
                InstallerLog.Write("Cache cleanup warning: " + error.Message);
            }
        }

        private static HttpClient CreateClient()
        {
            try { ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072; }
            catch (Exception error) { InstallerLog.Write("TLS selection warning: " + error.Message); }
            HttpClientHandler handler = new HttpClientHandler();
            handler.AllowAutoRedirect = true;
            handler.UseCookies = false;
            handler.AutomaticDecompression = DecompressionMethods.None;
            HttpClient client = new HttpClient(handler);
            client.Timeout = Timeout.InfiniteTimeSpan;
            client.DefaultRequestHeaders.UserAgent.ParseAdd("RevoiceLite-Installer/" + BuildManifest.Version);
            return client;
        }

        private string DownloadPayload()
        {
            int totalFiles = BuildManifest.Files.Length;
            long total = DownloadBytes();
            long completed = 0;
            long sessionBytes = 0;
            Stopwatch session = Stopwatch.StartNew();
            Directory.CreateDirectory(cacheDir);
            using (HttpClient client = CreateClient())
            {
                for (int index = 0; index < totalFiles; index++)
                {
                    PayloadFile file = BuildManifest.Files[index];
                    CheckCancel();
                    string finalPath = Path.Combine(cacheDir, file.Name);
                    string partPath = finalPath + ".part";
                    if (File.Exists(finalPath))
                    {
                        Report(InstallStage.Verifying, true, 0, "正在校验已下载资源",
                            "SHA-256 · " + file.Name, "已存在的文件会被复用，并重新校验完整性。", "校验期间请勿关闭窗口。", true);
                        if (VerifyHash(finalPath, file))
                        {
                            completed += file.Size;
                            continue;
                        }
                        InstallerLog.Write("Cached file failed SHA-256; downloading again: " + file.Name);
                        File.Delete(finalPath);
                    }

                    long existing = File.Exists(partPath) ? new FileInfo(partPath).Length : 0;
                    if (existing > file.Size)
                    {
                        File.Delete(partPath);
                        existing = 0;
                    }
                    if (existing == file.Size && existing > 0)
                    {
                        Report(InstallStage.Verifying, true, 0, "正在校验已下载资源",
                            "SHA-256 · " + file.Name, "已下载完成，正在确认文件完整性。", "校验期间请勿关闭窗口。", true);
                        if (VerifyHash(partPath, file))
                        {
                            File.Delete(finalPath);
                            File.Move(partPath, finalPath);
                            completed += file.Size;
                            continue;
                        }
                        File.Delete(partPath);
                        existing = 0;
                    }

                    Exception lastError = null;
                    for (int attempt = 1; attempt <= 5; attempt++)
                    {
                        CheckCancel();
                        int route = (preferredRoute + attempt - 1) % file.Urls.Length;
                        try
                        {
                            DownloadAttempt(client, file, route, finalPath, partPath, completed, total, totalFiles, index, ref existing, ref sessionBytes, session);
                            preferredRoute = route;
                            lastError = null;
                            break;
                        }
                        catch (OperationCanceledException) { throw; }
                        catch (Exception error)
                        {
                            bool transient = IsTransient(error);
                            InstallerLog.Write("Download attempt " + attempt + " failed for " + file.Name + ": " + error.Message);
                            if (!transient || attempt == 5)
                            {
                                throw new InstallerException("下载 " + file.Name + " 失败：" + error.Message +
                                    "\r\n\r\n已下载的部分会保留，请检查网络后点击“重试”。", error);
                            }
                            lastError = error;
                            Report(InstallStage.Downloading, false, total == 0 ? 0 : Math.Min(1.0, (double)(completed + existing) / total),
                                "网络暂时不稳定，正在继续下载",
                                file.Name + " · 第 " + (attempt + 1) + " 次尝试",
                                FormatBytes(completed + existing) + " / " + FormatBytes(total) + "   ·   已完成的部分已保留",
                                "安装器会自动从断点续传，无需重新下载整个文件。", true);
                            if (cancelToken.WaitHandle.WaitOne(Math.Min(5000, 800 * attempt))) throw new OperationCanceledException(cancelToken);
                            existing = File.Exists(partPath) ? new FileInfo(partPath).Length : 0;
                            if (existing > file.Size)
                            {
                                File.Delete(partPath);
                                existing = 0;
                            }
                        }
                    }
                    if (lastError != null) throw new InstallerException("下载失败：" + lastError.Message, lastError);

                    long finished = File.Exists(partPath) ? new FileInfo(partPath).Length : -1;
                    if (finished != file.Size)
                    {
                        throw new InstallerException("下载 " + file.Name + " 未完成（应为 " + file.Size + " 字节，实际 " + finished + " 字节）。请重试。");
                    }
                    Report(InstallStage.Verifying, true, 0, "正在校验下载完整性",
                        "SHA-256 · " + file.Name, "已下载 " + FormatBytes(file.Size) + "，正在确认文件没有损坏或被替换。", "校验期间请勿关闭窗口。", true);
                    if (!VerifyHash(partPath, file))
                    {
                        File.Delete(partPath);
                        throw new InstallerException("文件 " + file.Name + " 校验失败：下载内容与发布清单的 SHA-256 不一致。\r\n请重试；若持续失败，请检查网络或下载代理。");
                    }
                    if (File.Exists(finalPath)) File.Delete(finalPath);
                    File.Move(partPath, finalPath);
                    completed += file.Size;
                    InstallerLog.Write("Downloaded and verified " + file.Name + " (" + file.Size + " bytes)");
                    Report(InstallStage.Downloading, false, Math.Min(1.0, (double)completed / total), "已完成资源 " + (index + 1) + " / " + totalFiles,
                        file.Name + " 已校验通过", FormatBytes(completed) + " / " + FormatBytes(total),
                        BuildManifest.DirectTree ? "分片已通过校验，接下来会还原完整桌面端。" : "接下来将启动本地安装程序。", true);
                }
            }
            CheckCancel();
            if (BuildManifest.DirectTree) return null;
            string raw = Path.Combine(cacheDir, BuildManifest.RawInstallerName);
            if (!File.Exists(raw)) throw new InstallerException("下载已完成，但缺少安装启动文件：" + raw);
            return raw;
        }

        private void DownloadAttempt(HttpClient client, PayloadFile file, int route, string finalPath, string partPath, long completed,
            long total, int totalFiles, int index, ref long existing, ref long sessionBytes, Stopwatch session)
        {
            Stopwatch fileClock = Stopwatch.StartNew();
            TimeSpan responseTimeout = TimeSpan.FromSeconds(20);
            TimeSpan idleTimeout = TimeSpan.FromSeconds(40);
            string sourceUrl = file.Urls[route];
            using (HttpRequestMessage request = new HttpRequestMessage(HttpMethod.Get, sourceUrl))
            using (CancellationTokenSource operationTimeout = CancellationTokenSource.CreateLinkedTokenSource(cancelToken))
            {
                if (existing > 0) request.Headers.Range = new RangeHeaderValue(existing, null);
                InstallerLog.Write("GET " + sourceUrl + (existing > 0 ? " (resume at " + existing + ")" : " (from start)"));
                HttpResponseMessage response;
                try
                {
                    operationTimeout.CancelAfter(responseTimeout);
                    response = client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, operationTimeout.Token).GetAwaiter().GetResult();
                }
                catch (OperationCanceledException)
                {
                    if (cancelToken.IsCancellationRequested) throw new OperationCanceledException(cancelToken);
                    throw new TimeoutException("连接下载服务器超时（" + responseTimeout.TotalSeconds + " 秒内未收到响应）");
                }
                using (response)
                {
                    int status = (int)response.StatusCode;
                    FileMode mode;
                    if (existing > 0 && status == 206)
                    {
                        ContentRangeHeaderValue range = response.Content.Headers.ContentRange;
                        if (range == null || !range.From.HasValue || range.From.Value != existing)
                        {
                            throw new InstallerException("下载服务器返回了不匹配的断点范围，无法安全续传。", new IOException("Invalid Content-Range"));
                        }
                        mode = FileMode.Append;
                        InstallerLog.Write("Server accepted resume at " + existing + " (" + status + ")");
                    }
                    else if (status == 200 || (status == 206 && existing == 0))
                    {
                        if (existing > 0)
                        {
                            InstallerLog.Write("Server ignored range request; restarting file from zero.");
                            existing = 0;
                        }
                        mode = FileMode.Create;
                    }
                    else
                    {
                        bool transient = status == 408 || status == 425 || status == 429 || (status >= 500 && status <= 599);
                        string message = "服务器返回 HTTP " + status + " (" + response.ReasonPhrase + ")";
                        InstallerException httpError = new InstallerException(message);
                        if (transient) httpError.Data["transient"] = true;
                        throw httpError;
                    }
                    long contentLength = response.Content.Headers.ContentLength.HasValue ? response.Content.Headers.ContentLength.Value : -1;
                    long expectedBody = file.Size - existing;
                    if (contentLength >= 0 && contentLength != expectedBody)
                    {
                        InstallerException lengthError = new InstallerException("响应长度异常（应为 " + expectedBody + " 字节，服务器声明 " + contentLength + " 字节）。");
                        lengthError.Data["transient"] = true;
                        throw lengthError;
                    }

                    byte[] buffer = new byte[1024 * 1024];
                    using (Stream input = response.Content.ReadAsStreamAsync().GetAwaiter().GetResult())
                    using (FileStream output = new FileStream(partPath, mode, FileAccess.Write, FileShare.None, 1024 * 1024, FileOptions.SequentialScan))
                    {
                        while (true)
                        {
                            CheckCancel();
                            int read;
                            try
                            {
                                operationTimeout.CancelAfter(idleTimeout);
                                read = input.ReadAsync(buffer, 0, buffer.Length, operationTimeout.Token).GetAwaiter().GetResult();
                            }
                            catch (OperationCanceledException)
                            {
                                if (cancelToken.IsCancellationRequested) throw new OperationCanceledException(cancelToken);
                                throw new TimeoutException("等待下载数据超时（连续 " + idleTimeout.TotalSeconds + " 秒未收到数据）");
                            }
                            if (read <= 0) break;
                            output.Write(buffer, 0, read);
                            existing += read;
                            sessionBytes += read;
                            if (existing > file.Size) throw new IOException("服务器发送的数据超过了清单中的文件大小。");
                            long overall = completed + existing;
                            double fraction = total <= 0 ? 0 : Math.Min(1.0, (double)overall / total);
                            double seconds = session.Elapsed.TotalSeconds;
                            double speed = seconds > 0 ? sessionBytes / seconds : 0;
                            string stats = FormatBytes(overall) + " / " + FormatBytes(total) + "   ·   " + FormatSpeed(speed);
                            if (speed > 1)
                            {
                                double remainingSeconds = (total - overall) / speed;
                                stats += "   ·   预计剩余 " + FormatDuration(remainingSeconds);
                            }
                            string detail = "正在下载 " + file.Name + "（" + (index + 1) + " / " + totalFiles + "）";
                            if (existing > 0 && fileClock.Elapsed.TotalSeconds < 2 && mode == FileMode.Append)
                            {
                                detail += " · 断点续传";
                            }
                            Report(InstallStage.Downloading, false, fraction, "正在下载完整资源", detail, stats,
                                "下载进度会自动保存，中断或退出后可继续。", false);
                        }
                        output.Flush(true);
                    }
                }
            }
            if (existing != file.Size)
            {
                IOException incomplete = new IOException("连接提前结束，还差 " + (file.Size - existing) + " 字节。");
                throw incomplete;
            }
        }

        private static bool IsTransient(Exception error)
        {
            if (error is InstallerException)
            {
                object marker = error.Data["transient"];
                return marker is bool && (bool)marker;
            }
            return error is IOException || error is HttpRequestException || error is WebException || error is TimeoutException;
        }

        private bool VerifyHash(string filePath, PayloadFile file)
        {
            bool ok = VerifyFileHash(filePath, file.Sha256);
            if (!ok) InstallerLog.Write("SHA-256 mismatch for " + file.Name + "; expected " + file.Sha256);
            return ok;
        }

        private bool VerifyFileHash(string filePath, string expected)
        {
            CheckCancel();
            try
            {
                using (FileStream input = new FileStream(filePath, FileMode.Open, FileAccess.Read, FileShare.Read, 1024 * 1024, FileOptions.SequentialScan))
                using (SHA256 sha = SHA256.Create())
                {
                    byte[] hash = sha.ComputeHash(input);
                    StringBuilder hex = new StringBuilder(hash.Length * 2);
                    foreach (byte value in hash) hex.Append(value.ToString("x2"));
                    bool ok = String.Equals(hex.ToString(), expected, StringComparison.OrdinalIgnoreCase);
                    if (!ok) InstallerLog.Write("SHA-256 mismatch for " + filePath + ": expected " + expected + ", got " + hex);
                    return ok;
                }
            }
            catch (OperationCanceledException) { throw; }
            catch (Exception error)
            {
                InstallerLog.Write("Hash read error for " + filePath + ": " + error.Message);
                return false;
            }
        }

        private string AssembleDownloadedArchive()
        {
            string target = Path.Combine(cacheDir, BuildManifest.RawInstallerName);
            long expectedSize = DownloadBytes();
            if (expectedSize <= 0 || BuildManifest.Files.Length == 0)
            {
                throw new InstallerException("发布清单没有可还原的完整资源分片。");
            }
            CheckCancel();
            if (File.Exists(target))
            {
                bool reusable = new FileInfo(target).Length == expectedSize && VerifyFileHash(target, BuildManifest.ArchiveSha256);
                if (reusable)
                {
                    InstallerLog.Write("Reusing verified complete archive: " + target);
                    return target;
                }
                InstallerLog.Write("Discarding incomplete or invalid assembled archive: " + target);
                File.Delete(target);
            }

            string firstPart = Path.Combine(cacheDir, BuildManifest.Files[0].Name);
            if (!File.Exists(firstPart)) throw new InstallerException("还原完整资源时缺少分片：" + BuildManifest.Files[0].Name);
            Report(InstallStage.Verifying, false, 0, "正在还原完整桌面端",
                "正在把已验证的分片合并为完整安装程序",
                FormatBytes(0) + " / " + FormatBytes(expectedSize),
                "分片已分别通过 SHA-256，合并后会再次核对整包指纹。", true);
            File.Move(firstPart, target);
            long written = new FileInfo(target).Length;
            byte[] buffer = new byte[1024 * 1024];
            for (int index = 1; index < BuildManifest.Files.Length; index++)
            {
                CheckCancel();
                string part = Path.Combine(cacheDir, BuildManifest.Files[index].Name);
                if (!File.Exists(part))
                {
                    File.Delete(target);
                    throw new InstallerException("还原完整资源时缺少分片：" + BuildManifest.Files[index].Name);
                }
                using (FileStream source = new FileStream(part, FileMode.Open, FileAccess.Read, FileShare.None, 1024 * 1024, FileOptions.SequentialScan))
                using (FileStream output = new FileStream(target, FileMode.Append, FileAccess.Write, FileShare.None, 1024 * 1024, FileOptions.SequentialScan))
                {
                    while (true)
                    {
                        CheckCancel();
                        int read = source.Read(buffer, 0, buffer.Length);
                        if (read <= 0) break;
                        output.Write(buffer, 0, read);
                        written += read;
                        double fraction = expectedSize <= 0 ? 0 : Math.Min(1.0, (double)written / expectedSize);
                        Report(InstallStage.Verifying, false, fraction, "正在还原完整桌面端",
                            "正在合并已验证的分片（" + (index + 1) + " / " + BuildManifest.Files.Length + "）",
                            FormatBytes(written) + " / " + FormatBytes(expectedSize) + "   ·   " + String.Format("{0:0}%", fraction * 100),
                            "此步骤只在本机整理已下载的文件，不需要联网。", false);
                    }
                    output.Flush(true);
                }
                File.Delete(part);
            }
            long actualSize = new FileInfo(target).Length;
            if (actualSize != expectedSize)
            {
                File.Delete(target);
                throw new InstallerException("还原后的完整资源大小不正确（应为 " + expectedSize + " 字节，实际 " + actualSize + " 字节）。请重试。");
            }
            Report(InstallStage.Verifying, true, 0, "正在核对完整安装程序",
                "SHA-256 · " + BuildManifest.RawInstallerName,
                "已还原 " + FormatBytes(expectedSize) + "，正在确认整包与发布版本完全一致。",
                "校验期间请勿关闭窗口。", true);
            if (!VerifyFileHash(target, BuildManifest.ArchiveSha256))
            {
                try { File.Delete(target); } catch (Exception error) { InstallerLog.Write("Invalid archive cleanup warning: " + error.Message); }
                throw new InstallerException("完整安装程序校验失败：还原后的 SHA-256 与发布指纹不一致。\r\n请重试，安装器会重新下载缺失或损坏的资源。");
            }
            InstallerLog.Write("Assembled and verified complete archive: " + target + " (" + actualSize + " bytes)");
            return target;
        }

        private void InstallTree(string installDir, string archivePath, bool embedded)
        {
            string fullTarget = Path.GetFullPath(installDir).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            string volumeRoot = Path.GetPathRoot(fullTarget).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            if (String.Equals(fullTarget, volumeRoot, StringComparison.OrdinalIgnoreCase))
            {
                throw new InstallerException("不能把磁盘根目录作为安装位置，请选择一个专用文件夹。");
            }
            Process[] running = Process.GetProcessesByName("RevoiceLite");
            try
            {
                if (running.Length > 0)
                {
                    throw new InstallerException("Revoice Lite 正在运行。\r\n请先从系统托盘完全退出应用，再运行安装程序。");
                }
            }
            finally
            {
                foreach (Process item in running) item.Dispose();
            }

            string toolsDir = Path.Combine(cacheDir, "tools");
            Directory.CreateDirectory(toolsDir);
            string toolExe = Path.Combine(toolsDir, "7z.exe");
            string toolDll = Path.Combine(toolsDir, "7z.dll");
            ExtractResource("RevoiceTools.7z.exe", toolExe);
            ExtractResource("RevoiceTools.7z.dll", toolDll);

            Directory.CreateDirectory(fullTarget);
            StringBuilder stderr = new StringBuilder();
            ProcessStartInfo start = new ProcessStartInfo(toolExe,
                "x -t7z -y -bsp0 -bso0 -bse1 -o\"" + fullTarget + "\" \"" + archivePath + "\"");
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.WorkingDirectory = toolsDir;
            start.RedirectStandardOutput = true;
            start.RedirectStandardError = true;
            InstallerLog.Write("Expanding " + (embedded ? "embedded" : "verified downloaded") + " application tree to " + fullTarget);
            Report(InstallStage.Installing, false, 0, "正在写入完整桌面端",
                "程序、本地模型与运行环境正在展开", "0%   ·   全程离线，无需联网", "写入完成前请保持窗口开启。", true);
            using (Process process = Process.Start(start))
            {
                if (process == null) throw new InstallerException("无法启动内置解压组件。");
                process.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e) { };
                process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e) { if (e.Data != null) stderr.AppendLine(e.Data); };
                process.BeginOutputReadLine();
                process.BeginErrorReadLine();
                while (!process.WaitForExit(250))
                {
                    if (cancelToken.IsCancellationRequested)
                    {
                        try { process.Kill(); } catch { }
                        throw new OperationCanceledException(cancelToken);
                    }
                    long done = DirectoryBytes(fullTarget);
                    double fraction = BuildManifest.TotalPayloadBytes <= 0 ? 0 : Math.Min(0.99, (double)done / BuildManifest.TotalPayloadBytes);
                    Report(InstallStage.Installing, false, fraction, "正在写入完整桌面端",
                        "完整资源 · " + FormatBytes(done) + " / " + FormatBytes(BuildManifest.TotalPayloadBytes),
                        String.Format("{0:0}%   ·   正在校验并展开本地 AI 运行环境", fraction * 100),
                        "这一步不需要联网，也不需要管理员权限。", false);
                }
                process.WaitForExit();
                if (process.ExitCode != 0)
                {
                    throw new InstallerException("完整资源解压失败（解压组件返回 " + process.ExitCode + "）。\r\n" + stderr.ToString().Trim());
                }
            }
            CheckCancel();
            string installedExe = Path.Combine(fullTarget, "RevoiceLite.exe");
            if (!File.Exists(installedExe)) throw new InstallerException("解压已完成，但没有找到 RevoiceLite.exe。请检查磁盘空间后重试。");
            InstallerLog.Write((embedded ? "Embedded" : "Verified downloaded") + " application tree extracted successfully");
            if (!options.SkipIntegration) RegisterInstallation(fullTarget, installedExe);
        }

        private void RegisterInstallation(string installDir, string installedExe)
        {
            if (!String.Equals(Environment.OSVersion.Platform, PlatformID.Win32NT)) return;
            string uninstaller = Path.Combine(installDir, "unins000.exe");
            ExtractResource("Revoice.Uninstaller.exe", uninstaller);
            try
            {
                string programs = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
                string desktop = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
                CreateShortcut(programs, "Revoice Lite.lnk", installedExe, installDir);
                CreateShortcut(desktop, "Revoice Lite.lnk", installedExe, installDir);
                using (RegistryKey key = Registry.CurrentUser.CreateSubKey(
                    @"Software\Microsoft\Windows\CurrentVersion\Uninstall\{B4F0B8C9-2F3A-4BE7-AF7E-65E8C6B1B2A1}_is1"))
                {
                    key.SetValue("DisplayName", "Revoice Lite " + BuildManifest.Version, RegistryValueKind.String);
                    key.SetValue("DisplayVersion", BuildManifest.Version, RegistryValueKind.String);
                    key.SetValue("Publisher", "Revoice Lite", RegistryValueKind.String);
                    key.SetValue("InstallLocation", installDir, RegistryValueKind.String);
                    key.SetValue("DisplayIcon", installedExe + ",0", RegistryValueKind.String);
                    key.SetValue("UninstallString", "\"" + uninstaller + "\"", RegistryValueKind.String);
                    key.SetValue("QuietUninstallString", "\"" + uninstaller + "\" /SILENT", RegistryValueKind.String);
                    key.SetValue("NoModify", 1, RegistryValueKind.DWord);
                    key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
                    long kilobytes = DirectoryBytes(installDir) / 1024L;
                    key.SetValue("EstimatedSize", (int)Math.Min(Int32.MaxValue, kilobytes), RegistryValueKind.DWord);
                }
                InstallerLog.Write("Registered shortcuts and uninstaller");
            }
            catch (Exception error)
            {
                if (error is InstallerException) throw;
                throw new InstallerException("程序文件已写入，但创建快捷方式失败：" + error.Message);
            }
        }

        private static void CreateShortcut(string folder, string fileName, string targetExe, string workingDirectory)
        {
            Directory.CreateDirectory(folder);
            Type shellType = Type.GetTypeFromProgID("WScript.Shell");
            if (shellType == null) throw new InstallerException("系统缺少创建快捷方式所需的 Windows Script Host。");
            object shell = null;
            object link = null;
            try
            {
                shell = Activator.CreateInstance(shellType);
                dynamic writableShell = shell;
                link = writableShell.CreateShortcut(Path.Combine(folder, fileName));
                dynamic writableLink = link;
                writableLink.TargetPath = targetExe;
                writableLink.Arguments = "--no-sandbox";
                writableLink.WorkingDirectory = workingDirectory;
                writableLink.IconLocation = targetExe + ",0";
                writableLink.Description = "Revoice Lite 本地视频配音工作台";
                writableLink.WindowStyle = 1;
                writableLink.Save();
            }
            finally
            {
                if (link != null && Marshal.IsComObject(link)) Marshal.FinalReleaseComObject(link);
                if (shell != null && Marshal.IsComObject(shell)) Marshal.FinalReleaseComObject(shell);
            }
        }

        private string ExtractEmbeddedPayload()
        {
            string self = Assembly.GetExecutingAssembly().Location;
            string toolsDir = Path.Combine(cacheDir, "tools");
            string payloadDir = Path.Combine(cacheDir, "payload");
            Directory.CreateDirectory(toolsDir);
            string toolExe = Path.Combine(toolsDir, "7z.exe");
            string toolDll = Path.Combine(toolsDir, "7z.dll");
            Report(InstallStage.Preparing, true, 0, "正在准备解压内置资源", "检查安装缓存与磁盘空间",
                "所有模型和运行环境都已在安装程序内，无需联网。", "接下来会先解压资源，再自动安装完整桌面端。", true);
            ExtractResource("RevoiceTools.7z.exe", toolExe);
            ExtractResource("RevoiceTools.7z.dll", toolDll);
            if (Directory.Exists(payloadDir))
            {
                try { Directory.Delete(payloadDir, true); }
                catch (Exception error) { InstallerLog.Write("Old payload cleanup warning: " + error.Message); }
            }
            StringBuilder stderr = new StringBuilder();
            ProcessStartInfo start = new ProcessStartInfo(toolExe,
                "x -t7z -y -bsp0 -bso0 -bse1 -o\"" + cacheDir + "\" \"" + self + "\"");
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.WorkingDirectory = cacheDir;
            start.RedirectStandardOutput = true;
            start.RedirectStandardError = true;
            InstallerLog.Write("Extracting appended archive from " + self);
            using (Process process = Process.Start(start))
            {
                if (process == null) throw new InstallerException("无法启动内置解压组件。");
                process.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e) { };
                process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e) { if (e.Data != null) stderr.AppendLine(e.Data); };
                process.BeginOutputReadLine();
                process.BeginErrorReadLine();
                while (!process.WaitForExit(200))
                {
                    if (cancelToken.IsCancellationRequested)
                    {
                        try { process.Kill(); } catch { }
                        throw new OperationCanceledException(cancelToken);
                    }
                    long done = DirectoryBytes(payloadDir);
                    double fraction = BuildManifest.TotalPayloadBytes <= 0 ? 0 : Math.Min(0.99, (double)done / BuildManifest.TotalPayloadBytes);
                    Report(InstallStage.Extracting, false, fraction, "正在解压内置安装资源",
                        "内置完整资源 · " + FormatBytes(done) + " / " + FormatBytes(BuildManifest.TotalPayloadBytes),
                        String.Format("{0:0}%   ·   只需解压一次，之后无需联网", fraction * 100),
                        "这一步不会修改系统设置，完成后将自动开始安装。", false);
                }
                process.WaitForExit();
                if (process.ExitCode != 0)
                {
                    throw new InstallerException("内置资源解压失败（解压组件返回 " + process.ExitCode + "）。\r\n" + stderr.ToString().Trim());
                }
            }
            CheckCancel();
            string raw = Path.Combine(payloadDir, BuildManifest.RawInstallerName);
            foreach (PayloadFile file in BuildManifest.Files)
            {
                string extracted = Path.Combine(payloadDir, file.Name);
                if (!File.Exists(extracted)) throw new InstallerException("解压后缺少资源文件：" + file.Name);
                long length = new FileInfo(extracted).Length;
                if (length != file.Size) throw new InstallerException("解压后的资源大小不正确：" + file.Name + "（" + length + " / " + file.Size + "）");
            }
            if (!File.Exists(raw)) throw new InstallerException("解压后缺少安装启动程序：" + raw);
            InstallerLog.Write("Extracted offline payload successfully");
            return raw;
        }

        private static void ExtractResource(string name, string destination)
        {
            using (Stream input = Assembly.GetExecutingAssembly().GetManifestResourceStream(name))
            {
                if (input == null) throw new InstallerException("安装程序缺少内置组件：" + name);
                using (FileStream output = new FileStream(destination, FileMode.Create, FileAccess.Write, FileShare.None))
                {
                    input.CopyTo(output);
                }
            }
        }

        private static long DirectoryBytes(string root)
        {
            if (!Directory.Exists(root)) return 0;
            long total = 0;
            try
            {
                foreach (string path in Directory.GetFiles(root, "*", SearchOption.AllDirectories))
                {
                    try { total += new FileInfo(path).Length; }
                    catch { }
                }
            }
            catch { }
            return total;
        }

        private void RunRawInstaller(string rawInstaller, string installDir)
        {
            if (!File.Exists(rawInstaller)) throw new InstallerException("找不到安装启动程序：" + rawInstaller);
            installing = true;
            string scratch = Path.Combine(cacheDir, "temp");
            Directory.CreateDirectory(scratch);
            string installerLog = Path.Combine(cacheDir, "inno-install.log");
            string arguments = "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- /CLOSEAPPLICATIONS /LOG=\"" + installerLog + "\" /DIR=\"" + installDir + "\"";
            Report(InstallStage.Installing, true, 0, "正在安装 Revoice Lite",
                "正在写入桌面程序、本地 AI 模型与运行环境",
                "安装期间请保持窗口开启，通常需要 1–3 分钟。",
                "完成前不会启动其他程序，也不会请求管理员权限。", true);
            InstallerLog.Write("Launching raw setup: " + rawInstaller + " " + arguments);
            ProcessStartInfo start = new ProcessStartInfo(rawInstaller, arguments);
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.WorkingDirectory = Path.GetDirectoryName(rawInstaller);
            start.EnvironmentVariables["TEMP"] = scratch;
            start.EnvironmentVariables["TMP"] = scratch;
            using (Process process = Process.Start(start))
            {
                if (process == null) throw new InstallerException("无法启动 Revoice Lite 安装程序。");
                process.WaitForExit();
                InstallerLog.Write("Raw setup exited with code " + process.ExitCode + "; log=" + installerLog);
                if (process.ExitCode != 0)
                {
                    throw new InstallerException("Revoice Lite 安装程序返回错误代码 " + process.ExitCode +
                        "。\r\n常见原因：目标程序正在运行、安装目录不可写或磁盘空间不足。\r\n安装日志：" + installerLog);
                }
            }
        }

        internal static string FormatBytes(double bytes)
        {
            string[] units = new string[] { "B", "KB", "MB", "GB", "TB" };
            int unit = 0;
            double value = bytes;
            while (value >= 1024 && unit < units.Length - 1)
            {
                value /= 1024;
                unit++;
            }
            return unit == 0 ? value.ToString("0") + " " + units[unit] : value.ToString("0.00") + " " + units[unit];
        }

        internal static string FormatSpeed(double bytesPerSecond)
        {
            if (bytesPerSecond <= 0) return "正在测量速度";
            if (bytesPerSecond < 1024 * 1024) return (bytesPerSecond / 1024).ToString("0") + " KB/s";
            return (bytesPerSecond / (1024 * 1024)).ToString("0.0") + " MB/s";
        }

        internal static string FormatDuration(double seconds)
        {
            if (Double.IsNaN(seconds) || Double.IsInfinity(seconds) || seconds < 0) return "计算中";
            int total = (int)Math.Ceiling(seconds);
            if (total < 60) return total + " 秒";
            if (total < 3600) return (total / 60) + " 分 " + (total % 60).ToString("00") + " 秒";
            return (total / 3600) + " 小时 " + ((total % 3600) / 60) + " 分";
        }
    }
}
