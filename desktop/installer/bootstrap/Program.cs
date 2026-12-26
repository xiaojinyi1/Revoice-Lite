using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace RevoiceInstaller
{
    internal enum InstallStage
    {
        Preparing,
        Downloading,
        Verifying,
        Extracting,
        Installing,
        Failed,
        Completed
    }

    internal sealed class ProgressInfo
    {
        public InstallStage Stage;
        public bool Indeterminate;
        public double Fraction;
        public string Headline;
        public string Detail;
        public string Stats;
        public string Hint;
    }

    internal sealed class InstallerOptions
    {
        public bool Silent;
        public bool NoLaunch;
        public bool KeepCache;
        public bool SkipIntegration;
        public string CacheDir;
        public string InstallDir;
        public string LogPath;

        public static InstallerOptions Parse(string[] args)
        {
            InstallerOptions options = new InstallerOptions();
            if (args == null) return options;
            foreach (string raw in args)
            {
                string arg = raw ?? String.Empty;
                if (String.Equals(arg, "--silent", StringComparison.OrdinalIgnoreCase) ||
                    String.Equals(arg, "/S", StringComparison.OrdinalIgnoreCase) ||
                    String.Equals(arg, "/silent", StringComparison.OrdinalIgnoreCase))
                {
                    options.Silent = true;
                }
                else if (String.Equals(arg, "--no-launch", StringComparison.OrdinalIgnoreCase))
                {
                    options.NoLaunch = true;
                }
                else if (String.Equals(arg, "--keep-cache", StringComparison.OrdinalIgnoreCase))
                {
                    options.KeepCache = true;
                }
                else if (String.Equals(arg, "--skip-integration", StringComparison.OrdinalIgnoreCase))
                {
                    options.SkipIntegration = true;
                }
                else if (arg.StartsWith("--cache-dir=", StringComparison.OrdinalIgnoreCase))
                {
                    options.CacheDir = arg.Substring("--cache-dir=".Length).Trim().Trim('"');
                }
                else if (arg.StartsWith("--install-dir=", StringComparison.OrdinalIgnoreCase))
                {
                    options.InstallDir = arg.Substring("--install-dir=".Length).Trim().Trim('"');
                }
                else if (arg.StartsWith("--log=", StringComparison.OrdinalIgnoreCase))
                {
                    options.LogPath = arg.Substring("--log=".Length).Trim().Trim('"');
                }
            }
            return options;
        }

        public string ResolveCacheDir()
        {
            if (!String.IsNullOrWhiteSpace(CacheDir)) return Path.GetFullPath(CacheDir);
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            return Path.Combine(Path.Combine(Path.Combine(Path.Combine(local, "RevoiceLite"), "installer-cache"), BuildManifest.Version),
                BuildManifest.Offline ? "offline" : "online");
        }

        public string ResolveLogPath(string cacheDir)
        {
            if (!String.IsNullOrWhiteSpace(LogPath)) return Path.GetFullPath(LogPath);
            try
            {
                string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                return Path.Combine(Path.Combine(Path.Combine(local, "RevoiceLite"), "logs"),
                    (Silent ? "silent-" : "installer-") + (BuildManifest.Offline ? "offline" : "online") + ".log");
            }
            catch
            {
                return Path.Combine(cacheDir, "installer.log");
            }
        }
    }

    internal sealed class InstallerException : Exception
    {
        public InstallerException(string message) : base(message) { }
        public InstallerException(string message, Exception inner) : base(message, inner) { }
    }

    internal static class InstallerLog
    {
        private static readonly object Sync = new object();
        private static string path;

        public static string PathName { get { return path; } }

        public static void Init(string file)
        {
            try
            {
                path = file;
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                lock (Sync)
                {
                    File.AppendAllText(path, Environment.NewLine + "===== " + DateTimeOffset.Now.ToString("yyyy-MM-dd HH:mm:ss zzz") + " =====" + Environment.NewLine, Encoding.UTF8);
                }
            }
            catch
            {
                path = null;
            }
        }

        public static void Write(string message)
        {
            if (path == null) return;
            try
            {
                lock (Sync)
                {
                    File.AppendAllText(path, DateTime.Now.ToString("HH:mm:ss") + "  " + message + Environment.NewLine, Encoding.UTF8);
                }
            }
            catch
            {
                // Logging is diagnostic only and must never break installation.
            }
        }
    }

    internal sealed class InstallResult
    {
        public bool Success;
        public bool Cancelled;
        public int ExitCode;
        public string Error;
        public string InstalledExe;
        public string CacheDir;
        public string LogPath;
    }

    internal static class Program
    {
        [STAThread]
        private static int Main(string[] args)
        {
            InstallerOptions options = InstallerOptions.Parse(args);
            string cacheDir;
            try
            {
                cacheDir = options.ResolveCacheDir();
            }
            catch (Exception error)
            {
                if (options.Silent) return 10;
                MessageBox.Show("无法确定安装缓存目录：\r\n\r\n" + error.Message, "Revoice Lite 安装程序", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 10;
            }
            InstallerLog.Init(options.ResolveLogPath(cacheDir));
            InstallerLog.Write("Revoice Lite bootstrap " + BuildManifest.Version + " (" + (BuildManifest.Offline ? "offline" : "online") + ")");
            InstallerLog.Write("Executable: " + Assembly.GetExecutingAssembly().Location);
            InstallerLog.Write("Cache: " + cacheDir);

            if (options.Silent)
            {
                using (CancellationTokenSource cancellation = new CancellationTokenSource())
                {
                    InstallerEngine engine = new InstallerEngine(options, cacheDir, cancellation.Token, null);
                    InstallResult result = engine.Run();
                    InstallerLog.Write("Result: exit=" + result.ExitCode + " success=" + result.Success + " cancelled=" + result.Cancelled +
                        (String.IsNullOrEmpty(result.Error) ? String.Empty : " error=" + result.Error));
                    return result.ExitCode;
                }
            }

            try
            {
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                Application.Run(new InstallerForm(options, cacheDir));
                return 0;
            }
            catch (Exception error)
            {
                InstallerLog.Write("UI failure: " + error);
                MessageBox.Show("安装程序遇到意外错误：\r\n\r\n" + error.Message + "\r\n\r\n日志：" + (InstallerLog.PathName ?? cacheDir),
                    "Revoice Lite 安装程序", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 11;
            }
        }
    }
}
