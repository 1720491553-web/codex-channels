// Copyright (c) 2026 1720491553-web. See the bundled project licenses.
using System;
using System.IO;
using System.IO.Compression;
using System.Drawing;
using System.Diagnostics;
using System.Reflection;
using System.Text;
using System.Windows.Forms;
using Microsoft.Win32;

class Setup : Form {
    const string Product = "PRODUCT_NAME";
    const string ProductId = "PRODUCT_ID";
    const string Version = "PRODUCT_VERSION";
    string target = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Programs","CodexSuite",ProductId);
    Button action = new Button();
    CheckBox consent = new CheckBox();
    Label status = new Label();
    bool uninstall, completed;
    Setup(bool removing) {
        uninstall=removing; Text=Product+(removing?" 卸载":" 安装"); ClientSize=new Size(620,520);
        FormBorderStyle=FormBorderStyle.FixedDialog; MaximizeBox=false; StartPosition=FormStartPosition.CenterScreen;
        Font=new Font("Microsoft YaHei UI",9);
        var title=new Label {Text=Product+"  "+Version,Location=new Point(24,20),Size=new Size(570,36),Font=new Font(Font.FontFamily,17,FontStyle.Bold)};
        var legal=new TextBox {Multiline=true,ReadOnly=true,ScrollBars=ScrollBars.Vertical,Location=new Point(24,70),Size=new Size(570,310)};
        using(var s=Assembly.GetExecutingAssembly().GetManifestResourceStream("licenses.txt"))
            if(s!=null)using(var r=new StreamReader(s,Encoding.UTF8))legal.Text=r.ReadToEnd().Replace("\n",Environment.NewLine);
        consent.Text=removing?"保留渠道、凭据、配对设备和会话数据":"我已阅读随附的许可与声明";
        consent.Checked=removing; consent.Enabled=!removing; consent.Location=new Point(24,392); consent.Size=new Size(570,28);
        status.Text=removing?"只移除本产品的程序文件和快捷方式。":"安装到："+target;
        status.Location=new Point(24,430);status.Size=new Size(570,38);
        action.Text=removing?"卸载":"安装";action.Location=new Point(484,476);action.Size=new Size(110,30);
        action.Click+=(o,e)=>{if(completed)Close();else Run();};
        BackColor=Color.FromArgb(248,249,252);
        title.ForeColor=Color.FromArgb(32,36,58);
        action.BackColor=Color.FromArgb(85,75,217);action.ForeColor=Color.White;action.FlatStyle=FlatStyle.Flat;
        if(!removing) {
            bool found=File.Exists(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Programs","OpenAI","Codex","bin","codex.exe"));
            foreach(string folder in (Environment.GetEnvironmentVariable("PATH")??"").Split(';'))
                if(folder.Length>0 && File.Exists(Path.Combine(folder,"codex.exe")))found=true;
            status.Text+=(found?"\n已检测到 Codex CLI":"\n未找到 Codex CLI，可先使用离线模拟。");
        }
        Controls.AddRange(new Control[]{title,legal,consent,status,action});
    }
    void Run() {
        if(!consent.Checked){MessageBox.Show("请先阅读并确认随附许可。",Product);return;}
        action.Enabled=false;
        try {
            if(uninstall)Remove();else Install();
            status.Text=uninstall?"卸载完成，用户数据已保留。":"安装完成。";
            completed=true;action.Text="关闭";action.Enabled=true;
        } catch(Exception ex) {MessageBox.Show("操作失败："+ex.Message,Product,MessageBoxButtons.OK,MessageBoxIcon.Error);action.Enabled=true;}
    }
    void Install() {
        Directory.CreateDirectory(target);
        using(var s=Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
        using(var zip=new ZipArchive(s,ZipArchiveMode.Read)) {
            foreach(var entry in zip.Entries) {
                var full=Path.GetFullPath(Path.Combine(target,entry.FullName));
                if(!full.StartsWith(Path.GetFullPath(target)+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))throw new Exception("安装包路径无效");
                if(entry.FullName.EndsWith("/")){Directory.CreateDirectory(full);continue;}
                Directory.CreateDirectory(Path.GetDirectoryName(full));
                using(var input=entry.Open())using(var output=new FileStream(full,FileMode.Create,FileAccess.Write,FileShare.None))input.CopyTo(output);
            }
        }
        File.Copy(Application.ExecutablePath,Path.Combine(target,"卸载.exe"),true);
        var programs=Environment.GetFolderPath(Environment.SpecialFolder.Programs);
        var shell=Type.GetTypeFromProgID("WScript.Shell");dynamic obj=Activator.CreateInstance(shell);
        dynamic link=obj.CreateShortcut(Path.Combine(programs,Product+".lnk"));
        link.TargetPath=Path.Combine(target,Product+".exe");link.WorkingDirectory=target;link.Save();
        using(var key=Registry.CurrentUser.CreateSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\CodexSuite-"+ProductId)) {
            key.SetValue("DisplayName",Product);key.SetValue("DisplayVersion",Version);key.SetValue("Publisher","1720491553-web");
            key.SetValue("UninstallString","\""+Path.Combine(target,"卸载.exe")+"\" /uninstall");
            key.SetValue("InstallLocation",target);key.SetValue("NoModify",1);key.SetValue("NoRepair",1);
        }
    }
    void Remove() {
        target=Path.GetDirectoryName(Application.ExecutablePath);
        var expected=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Programs","CodexSuite",ProductId);
        if(!string.Equals(Path.GetFullPath(target),Path.GetFullPath(expected),StringComparison.OrdinalIgnoreCase))throw new Exception("请从已安装程序的卸载入口运行");
        bool other=false;
        foreach(var id in new string[]{"channels","workbench"}) {
            using(var key=Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\CodexSuite-"+id))
                if(id!=ProductId && key!=null)other=true;
        }
        if(!other && ProductId!="remote") {
            var rollback=Process.Start(new ProcessStartInfo(Path.Combine(target,Product+".exe"),"--rollback"){UseShellExecute=false,CreateNoWindow=true});
            rollback.WaitForExit(15000);if(!rollback.HasExited||rollback.ExitCode!=0)throw new Exception("请先在程序中完成配置回退再卸载");
        }
        var running=Path.Combine(target,Product+".exe");
        using(var file=new FileStream(running,FileMode.Open,FileAccess.ReadWrite,FileShare.None)){}
        using(var s=Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
        using(var zip=new ZipArchive(s,ZipArchiveMode.Read)) {
            foreach(var entry in zip.Entries) {
                var full=Path.GetFullPath(Path.Combine(target,entry.FullName));
                if(!full.StartsWith(Path.GetFullPath(target)+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))throw new Exception("无效的文件路径");
                if(File.Exists(full))File.Delete(full);
            }
        }
        CleanEmpty(target);
        var shortcut=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs),Product+".lnk");if(File.Exists(shortcut))File.Delete(shortcut);
        Registry.CurrentUser.DeleteSubKeyTree(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\CodexSuite-"+ProductId,false);
    }
    void CleanEmpty(string path) {
        foreach(string dir in Directory.GetDirectories(path)){
            if((File.GetAttributes(dir)&FileAttributes.ReparsePoint)!=0)continue;
            CleanEmpty(dir);
            if(Directory.GetFileSystemEntries(dir).Length==0)Directory.Delete(dir);
        }
    }
    [STAThread] static void Main(string[] args) {Application.EnableVisualStyles();Application.Run(new Setup(Array.IndexOf(args,"/uninstall")>=0));}
}
