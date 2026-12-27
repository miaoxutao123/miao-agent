using System;
using System.IO;
using System.Diagnostics;
using System.Text.RegularExpressions;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class Miao {
    [STAThread]
    static int Main(string[] args) {
        var root = Path.GetDirectoryName(Application.ExecutablePath);
        bool check = args.Length == 1 && args[0] == "--check";
        try {
            if (args.Length != 0 && !check && !(args.Length == 1 && args[0] == "--offline"))
                throw new InvalidOperationException("其他命令行选项请使用 Miao.cmd。");
            var manifest = Path.Combine(root, "installation.json");
            bool managed = File.Exists(manifest);
            string folder = root;
            if (managed) {
                var info = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(manifest));
                var version = (string)info["active"];
                if ((string)info["schema"] != "miao.install.v1" ||
                    !Regex.IsMatch(version, @"\A[0-9]+\.[0-9]+\.[0-9]+(?:-(?:alpha|beta|rc)\.[0-9]+)?\z"))
                    throw new InvalidOperationException("安装记录异常，请从完整安装包修复。");
                folder = Path.Combine(root, "releases", version);
            }
            string py = Path.Combine(folder, @"runtime\python.exe");
            string entry = managed ? @"scripts\install_rc.py" : @"scripts\studio.py";
            foreach (var file in new[]{ entry, @"runtime\python.exe", @"scripts\studio.py",
                                          @"bin\miao-app.exe", @"bin\miao-tools.exe", @"bin\miao-gateway.exe",
                                          @"bin\WebView2Loader.dll" })
                if (!File.Exists(Path.Combine(folder,file)))
                    throw new InvalidOperationException("缺少应用文件。请完整解压 Windows 便携包或重新运行安装程序。");
            if (check) return 0;
            string command = "-I -B -X utf8 " + entry;
            if (managed) command += " --root \"" + root + "\" run --";
            if (args.Length == 1) command += " --offline";
            var start = new ProcessStartInfo(py, command) {
                WorkingDirectory=folder, UseShellExecute=false, CreateNoWindow=true,
                RedirectStandardInput=true, RedirectStandardError=true, RedirectStandardOutput=true
            };
            using (var child=Process.Start(start)) {
                child.StandardInput.Close();
                // Drain the launcher's output without creating a console or writing private logs.
                child.BeginOutputReadLine();
                child.BeginErrorReadLine();
                child.WaitForExit();
                if (child.ExitCode == 0) return 0;
                throw new InvalidOperationException("启动失败或工作区已在运行。请检查 WebView2、Visual C++ x64 运行库和当前窗口，或通过 Miao.cmd 查看详细信息。");
            }
        } catch(Exception ex) {
            if(!check) MessageBox.Show(ex is InvalidOperationException ? ex.Message : "无法启动 MiaoAgent，请核对安装目录和运行环境。",
                                        "MiaoAgent", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return 1;
        }
    }
}
