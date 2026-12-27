using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;

internal sealed class Installer : Form {
    static readonly string Root = Path.Combine(Environment.GetFolderPath(
        Environment.SpecialFolder.LocalApplicationData), "Programs", "MiaoAgent");
    static readonly Color Ink = Color.FromArgb(26,46,44);
    static readonly Color Green = Color.FromArgb(26,101,82);
    readonly Label status;
    readonly Button start, cancel;
    readonly CheckBox desktop;
    readonly ProgressBar progress;
    bool busy, done;

    Label AddText(string text, int y, int height, float size, bool bold=false) {
        var label = new Label { Text=text, Left=34, Top=y, Width=484, Height=height,
            Font=new Font("Microsoft YaHei UI",size,bold?FontStyle.Bold:FontStyle.Regular),
            ForeColor=bold?Ink:Color.FromArgb(74,88,85), AutoEllipsis=true, UseMnemonic=false };
        Controls.Add(label);
        return label;
    }

    Button AddButton(string title, int x, int width, bool primary) {
        var button=new Button { Text=title, Left=x, Top=327, Width=width, Height=40,
            BackColor=primary?Green:BackColor, ForeColor=primary?Color.White:Ink,
            FlatStyle=FlatStyle.Flat, Cursor=Cursors.Hand };
        button.FlatAppearance.BorderSize=0;
        Controls.Add(button);
        return button;
    }

    Installer() {
        AutoScaleDimensions=new SizeF(96,96);
        AutoScaleMode=AutoScaleMode.Dpi;
        Font=new Font("Microsoft YaHei UI",10);
        Text="安装 MiaoAgent";
        Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition=FormStartPosition.CenterScreen;
        FormBorderStyle=FormBorderStyle.FixedDialog;
        MaximizeBox=false;
        ClientSize=new Size(552,392);
        BackColor=Color.FromArgb(251,250,246);
        var logo=new PictureBox{Image=Icon.ToBitmap(), SizeMode=PictureBoxSizeMode.Zoom,Left=34,Top=28,Height=36,Width=36};
        Controls.Add(logo);
        var line=AddText("MiaoAgent    /    " + BuildInfo.Version + "    /    Windows x64",34,26,10,true);
        line.Left=80; line.Width=436; line.ForeColor=Green;
        bool upgrade=File.Exists(Path.Combine(Root,"installation.json"));
        AddText(upgrade?"更新你的工作台":"安装到当前用户",85,45,18,true);
        AddText(upgrade?"请先关闭正在运行的工作台。更新会保留上一版本和工作区。":"安装后可从开始菜单启动，无需管理员权限。",140,32,10);
        AddText(Root,174,39,9);
        desktop=new CheckBox { Text="创建桌面快捷方式", Checked=true, Left=35,Top=211, Width=245, Height=31, ForeColor=Ink };
        Controls.Add(desktop);
        status=AddText("仅限非商业用途。使用前请阅读随附的 LICENSE。",253,49,9);
        progress=new ProgressBar { Left=35, Top=302, Height=5, Width=480, Visible=false, Style=ProgressBarStyle.Marquee };
        Controls.Add(progress);
        start=AddButton(upgrade?"更新":"安装",382,134,true);
        cancel=AddButton("取消",276,92,false);
        cancel.Click+=delegate{ Close(); };
        start.Click+=Begin;
        FormClosing+=delegate(object o,FormClosingEventArgs e){if(busy)e.Cancel=true;};
    }

    async void Begin(object sender, EventArgs evt) {
        if(done) {
            try { Process.Start(Path.Combine(Root,"Miao.exe")); Close(); }
            catch { status.Text="无法启动，请从安装目录运行 Miao.cmd 查看详情。"; }
            return;
        }
        busy=true; start.Enabled=cancel.Enabled=desktop.Enabled=false;
        progress.Visible=true;
        status.Text="正在校验发行包并安装，请稍候…";
        try {
            await Task.Run(()=>Install(Root));
            done=true;
            try {
                Link(Environment.SpecialFolder.Programs);
                if(desktop.Checked) Link(Environment.SpecialFolder.DesktopDirectory);
                status.Text="安装完成。首次打开后可在「模型与 API」中添加自己的模型。";
            } catch { status.Text="已安装。部分快捷方式创建失败，也可从安装目录打开 Miao.exe。"; }
            start.Text="打开 Miao";
            cancel.Text="完成";
        } catch (Exception ex) {
            status.Text=ex is InvalidOperationException?ex.Message:"安装未完成。请关闭工作台，确认磁盘空间和目录权限后重试。";
            start.Text="重试";
        } finally {
            progress.Visible=false;busy=false;start.Enabled=cancel.Enabled=true;desktop.Enabled=!done;
        }
    }

    static void Link(Environment.SpecialFolder folder) {
        dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic link=shell.CreateShortcut(Path.Combine(Environment.GetFolderPath(folder),"MiaoAgent.lnk"));
        link.TargetPath=Path.Combine(Root,"Miao.exe");
        link.IconLocation=link.TargetPath+",0";
        link.WorkingDirectory=Root;
        link.Description="MiaoAgent 桌面工作台";
        link.Save();
    }

    static void Install(string target) {
        string tmp=Path.Combine(Path.GetTempPath(),"MiaoSetup-"+Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(tmp);
        try {
            string archive=Path.Combine(tmp,"release.zip");
            using(var src=Assembly.GetExecutingAssembly().GetManifestResourceStream("Miao.Payload"))
            using(var output=new FileStream(archive,FileMode.CreateNew,FileAccess.Write)) { src.CopyTo(output); }
            using(var sha=SHA256.Create())
            using(var input=File.OpenRead(archive)) {
                var digest=BitConverter.ToString(sha.ComputeHash(input)).Replace("-","").ToLowerInvariant();
                if(digest!=BuildInfo.Digest)throw new InvalidOperationException("内置发行包校验失败，请从可信来源重新获取。");
            }
            // Only the embedded interpreter and manager are bootstrapped. The manager
            // checks the full archive again, acquires locks and performs side-by-side activation.
            using(var z=ZipFile.OpenRead(archive)) {
                Directory.CreateDirectory(Path.Combine(tmp,"runtime"));
                Directory.CreateDirectory(Path.Combine(tmp,"scripts"));
                foreach(var item in z.Entries) {
                    if(!item.FullName.StartsWith("miao-agent/",StringComparison.Ordinal))continue;
                    string leaf=item.FullName.Substring("miao-agent/".Length);
                    if(leaf=="scripts/install_rc.py" ||
                       (leaf.StartsWith("runtime/",StringComparison.Ordinal) && leaf=="runtime/"+item.Name && Path.GetFileName(item.Name)==item.Name)) {
                        var path=Path.GetFullPath(Path.Combine(tmp,leaf));
                        if(!path.StartsWith(tmp+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))
                            throw new InvalidDataException();
                        item.ExtractToFile(path,false);
                    }
                }
            }
            var psi=new ProcessStartInfo(Path.Combine(tmp,@"runtime\python.exe"),
                "-I -B -X utf8 scripts\\install_rc.py --root \""+target+"\" install release.zip --sha256 "+BuildInfo.Digest) {
                WorkingDirectory=tmp,UseShellExecute=false,CreateNoWindow=true,
                RedirectStandardOutput=true,RedirectStandardError=true
            };
            using(var child=Process.Start(psi)) {
                child.BeginOutputReadLine();
                string err=child.StandardError.ReadToEnd();
                child.WaitForExit();
                if(child.ExitCode!=0) {
                    if(err.Contains("application busy") || err.Contains("installer busy"))
                        throw new InvalidOperationException("工作台仍在运行。请先关闭所有 Miao 窗口、终端和后台任务。");
                    if(err.Contains("exists")||err.Contains("newer"))
                        throw new InvalidOperationException("该版本已存在或当前版本较新。请用 Miao-Install.cmd 查看版本。");
                    throw new InvalidOperationException("安装失败，请检查目录权限、可用空间和 Visual C++ x64 运行库。");
                }
            }
            if(!File.Exists(Path.Combine(target,"Miao.exe")))throw new InvalidDataException();
        } finally {
            try {Directory.Delete(tmp,true);} catch(IOException){} catch(UnauthorizedAccessException){}
        }
    }

    [STAThread]
    static int Main(string[] args) {
        // Test a new installation or upgrade without writing shortcuts or opening a window.
        if(args.Length==2 && args[0]=="--check-install") {
            try {Install(Path.GetFullPath(args[1]));return 0;}
            catch(Exception ex){Console.Error.WriteLine(ex.GetType().Name);return 1;}
        }
        if(args.Length!=0)return 2;
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new Installer());
        return 0;
    }
}
