using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

// The public installer entry point. Inno Setup's loader extracts its bootstrap
// into %TEMP% before any setup code runs. Some managed Windows sessions deny
// that directory, so start the real installer with a private scratch directory
// next to this launcher (or in LocalAppData when the distribution folder is
// read-only). No application or installer files are downloaded by this stub.
internal static class Launcher
{
    private const string PayloadName = "Revoice-Lite-Setup-0.3.0-x64.exe";
    private const string Caption = "Revoice Lite 安装程序";

    [STAThread]
    private static int Main()
    {
        string root = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
        string payload = Path.Combine(Path.Combine(root, "payload"), PayloadName);
        if (!File.Exists(payload))
        {
            ShowError("找不到安装文件：\r\n\r\n" + payload +
                "\r\n\r\n请将整个安装包放在一起，不要只移动入口程序。");
            return 2;
        }

        string scratch = null;
        try
        {
            scratch = PrepareScratch(root);
        }
        catch (Exception error)
        {
            ShowError("无法准备安装器的临时目录，请检查磁盘空间和当前用户的写入权限。\r\n\r\n" + error.Message);
            return 3;
        }

        int exitCode = 1;
        try
        {
            ProcessStartInfo start = new ProcessStartInfo(payload, JoinArguments(Environment.GetCommandLineArgs(), 1));
            start.UseShellExecute = false;
            start.WorkingDirectory = root;
            start.EnvironmentVariables["TEMP"] = scratch;
            start.EnvironmentVariables["TMP"] = scratch;
            using (Process process = Process.Start(start))
            {
                if (process == null)
                {
                    throw new InvalidOperationException("The setup process could not be started.");
                }
                process.WaitForExit();
                exitCode = process.ExitCode;
            }
        }
        catch (Exception error)
        {
            ShowError("无法启动 Revoice Lite 安装程序。\r\n\r\n" + error.Message);
            exitCode = 4;
        }
        finally
        {
            TryDeleteScratch(scratch, root);
        }
        return exitCode;
    }

    private static string PrepareScratch(string root)
    {
        string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string[] candidates = new string[]
        {
            Path.Combine(root, ".revoice-install-temp"),
            Path.Combine(Path.Combine(local, "RevoiceLite"), "installer-temp")
        };
        Exception lastError = null;
        foreach (string candidate in candidates)
        {
            try
            {
                Directory.CreateDirectory(candidate);
                string probe = Path.Combine(candidate, "write-test-" + Guid.NewGuid().ToString("N") + ".tmp");
                File.WriteAllText(probe, "ok");
                File.Delete(probe);
                return candidate;
            }
            catch (Exception error)
            {
                lastError = error;
            }
        }
        throw lastError ?? new IOException("No writable scratch directory is available.");
    }

    private static void TryDeleteScratch(string directory, string root)
    {
        if (String.IsNullOrEmpty(directory) || !Directory.Exists(directory))
        {
            return;
        }
        try
        {
            // Only remove our private directory. Never recurse into the distribution root.
            string expected = Path.Combine(root, ".revoice-install-temp");
            bool isPrivateNeighbour = String.Equals(Path.GetFullPath(directory), Path.GetFullPath(expected), StringComparison.OrdinalIgnoreCase);
            if (isPrivateNeighbour || directory.StartsWith(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "RevoiceLite"), StringComparison.OrdinalIgnoreCase))
            {
                Directory.Delete(directory, true);
            }
        }
        catch
        {
            // A leftover scratch folder must not turn a successful installation into an error.
        }
    }

    private static string JoinArguments(string[] parts, int first)
    {
        StringBuilder result = new StringBuilder();
        for (int index = first; index < parts.Length; index++)
        {
            if (result.Length > 0)
            {
                result.Append(' ');
            }
            result.Append(QuoteArgument(parts[index]));
        }
        return result.ToString();
    }

    // Quote one argument using the CommandLineToArgvW / MSVC runtime rules.
    private static string QuoteArgument(string argument)
    {
        if (argument.Length > 0 && argument.IndexOfAny(new char[] { ' ', '\t', '\n', '\v', '"' }) < 0)
        {
            return argument;
        }
        StringBuilder quoted = new StringBuilder();
        quoted.Append('"');
        int backslashes = 0;
        foreach (char character in argument)
        {
            if (character == '\\')
            {
                backslashes++;
            }
            else if (character == '"')
            {
                quoted.Append('\\', backslashes * 2 + 1);
                quoted.Append('"');
                backslashes = 0;
            }
            else
            {
                quoted.Append('\\', backslashes);
                quoted.Append(character);
                backslashes = 0;
            }
        }
        quoted.Append('\\', backslashes * 2);
        quoted.Append('"');
        return quoted.ToString();
    }

    private static void ShowError(string message)
    {
        MessageBox.Show(message, Caption, MessageBoxButtons.OK, MessageBoxIcon.Error);
    }
}
