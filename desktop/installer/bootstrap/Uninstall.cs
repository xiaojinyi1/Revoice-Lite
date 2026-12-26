using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

namespace RevoiceUninstaller
{
    internal static class Program
    {
        private const string UninstallKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\{B4F0B8C9-2F3A-4BE7-AF7E-65E8C6B1B2A1}_is1";

        [STAThread]
        private static int Main(string[] args)
        {
            if (args.Length >= 3 && args[0] == "--cleanup") return Cleanup(args[1], args[2]);
            string installDir = Path.GetDirectoryName(Path.GetFullPath(Assembly.GetExecutingAssembly().Location));
            bool silent = false;
            foreach (string raw in args)
            {
                string arg = raw ?? String.Empty;
                if (String.Equals(arg, "/S", StringComparison.OrdinalIgnoreCase) ||
                    String.Equals(arg, "/SILENT", StringComparison.OrdinalIgnoreCase) ||
                    String.Equals(arg, "--silent", StringComparison.OrdinalIgnoreCase)) silent = true;
                else if (arg.StartsWith("--install-dir=", StringComparison.OrdinalIgnoreCase))
                {
                    installDir = Path.GetFullPath(arg.Substring("--install-dir=".Length).Trim().Trim('"'));
                }
            }
            if (HasRunningApp())
            {
                if (!silent) MessageBox.Show("Revoice Lite 仍在运行。\r\n\r\n请先从系统托盘完全退出应用，再重试卸载。", "卸载 Revoice Lite", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return 2;
            }
            if (!silent)
            {
                DialogResult answer = MessageBox.Show(
                    "确定要卸载 Revoice Lite 吗？\r\n\r\n将移除桌面程序、本地 AI 模型与运行环境。\r\n你的项目、声音和生成的作品不会被删除。",
                    "卸载 Revoice Lite", MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2);
                if (answer != DialogResult.Yes) return 1;
            }
            try
            {
                string temporary = Path.Combine(Path.GetTempPath(), "RevoiceLite-uninstall-" + Guid.NewGuid().ToString("N") + ".exe");
                File.Copy(Assembly.GetExecutingAssembly().Location, temporary, true);
                ProcessStartInfo start = new ProcessStartInfo(temporary,
                    "--cleanup \"" + installDir.TrimEnd('\\', '/') + "\" " + Process.GetCurrentProcess().Id.ToString());
                start.UseShellExecute = false;
                start.CreateNoWindow = true;
                Process.Start(start);
                return 0;
            }
            catch (Exception error)
            {
                if (!silent) MessageBox.Show("无法启动卸载程序：" + error.Message, "卸载 Revoice Lite", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
        }

        private static bool HasRunningApp()
        {
            Process[] running = Process.GetProcessesByName("RevoiceLite");
            int count = running.Length;
            foreach (Process item in running) item.Dispose();
            return count > 0;
        }

        private static int Cleanup(string installDir, string parentPid)
        {
            try
            {
                int pid;
                if (Int32.TryParse(parentPid, out pid))
                {
                    try
                    {
                        using (Process parent = Process.GetProcessById(pid)) parent.WaitForExit(30000);
                    }
                    catch { }
                }
                string programs = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
                string desktop = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
                TryDelete(Path.Combine(programs, "Revoice Lite.lnk"));
                TryDelete(Path.Combine(desktop, "Revoice Lite.lnk"));
                try { Registry.CurrentUser.DeleteSubKeyTree(UninstallKey, false); } catch { }
                bool removed = false;
                for (int attempt = 0; attempt < 40; attempt++)
                {
                    try
                    {
                        if (Directory.Exists(installDir)) Directory.Delete(installDir, true);
                        removed = true;
                        break;
                    }
                    catch { Thread.Sleep(300); }
                }
                if (!removed)
                {
                    try
                    {
                        string note = Path.Combine(Path.GetTempPath(), "RevoiceLite-uninstall.log");
                        File.AppendAllText(note, DateTime.Now.ToString("s") + " Could not remove " + installDir + Environment.NewLine);
                    }
                    catch { }
                }
                string self = Assembly.GetExecutingAssembly().Location;
                ProcessStartInfo deleteSelf = new ProcessStartInfo("cmd.exe",
                    "/c ping -n 3 127.0.0.1 >nul & del /f /q \"" + self + "\"");
                deleteSelf.UseShellExecute = false;
                deleteSelf.CreateNoWindow = true;
                deleteSelf.WindowStyle = ProcessWindowStyle.Hidden;
                Process.Start(deleteSelf);
                return removed ? 0 : 3;
            }
            catch
            {
                return 1;
            }
        }

        private static void TryDelete(string path)
        {
            try { if (File.Exists(path)) File.Delete(path); } catch { }
        }
    }
}
