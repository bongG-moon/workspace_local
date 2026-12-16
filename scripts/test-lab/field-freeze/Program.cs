using System;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Windows.Forms;
[assembly: AssemblyTitle("AX Workspace 멈춤 진단")]
[assembly: AssemblyProduct("AX Workspace 진단 도구")]
[assembly: AssemblyVersion("1.2.0.0")]

internal sealed class ProgressWindow:Form {
    readonly Label title=new Label(), description=new Label(), detail=new Label();
    readonly Panel completed=new Panel(),bar=new Panel();
    readonly Button folder=new Button(),close=new Button(),recover=new Button();
    readonly System.Windows.Forms.Timer timer=new System.Windows.Forms.Timer();
    string reportPath;
    bool finished;
    Recovery recovery;
    protected override bool ShowWithoutActivation {get{return true;}}
    public ProgressWindow() {
        Text="AX Workspace    |    멈춤 진단";
        Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        AutoScaleDimensions=new SizeF(96,96);
        AutoScaleMode=AutoScaleMode.Dpi;
        ClientSize=new Size(530,256);
        StartPosition=FormStartPosition.CenterScreen;
        FormBorderStyle=FormBorderStyle.FixedSingle;
        MaximizeBox=false;
        BackColor=Color.FromArgb(34,36,48);
        ForeColor=Color.FromArgb(242,243,250);
        Font=new Font("Malgun Gothic",10f);
        AddLabel(title,26,20,42,14,true,ForeColor);
        title.Text="AX Workspace 멈춤 진단  1.2";
        AddLabel(description,28,68,32,10.5f,true,Color.FromArgb(198,192,255));
        AddLabel(detail,28,129,65,10f,false,Color.FromArgb(214,217,231));
        detail.Text="체험 창 두 개가 차례로 열리고 자동으로 닫힙니다.\r\n점검 중에는 체험 창을 조작하지 마세요.";
        bar.SetBounds(30,108,470,5);bar.BackColor=Color.FromArgb(66,70,88);
        completed.SetBounds(0,0,1,5);completed.BackColor=Color.FromArgb(166,155,243);
        bar.Controls.Add(completed);
        Controls.Add(bar);
        AddButton(folder,248,138,"결과 폴더 열기");
        AddButton(close,396,104,"닫기");
        AddButton(recover,30,146,"화면 입력 복구");
        recover.BackColor=Color.FromArgb(93,81,161);
        recover.Click+=delegate {
            if(!finished || recovery==null)return;
            timer.Stop();
            var target=recovery;
            recovery=null;
            recover.Visible=false;
            finished=false;
            close.Enabled=false;
            title.Text="화면 입력을 복구하고 있습니다";
            description.Text="진단에서 확인한 창이 그대로 열려 있는지 확인합니다.";
            var worker=new Thread(delegate(){
                string result,explanation;
                try {
                    bool on=target.Run();
                    result="앱 화면을 다시 열었습니다";
                    explanation=target.SaveFailed ? "이번 실행에서만 복구했습니다. 앱 설정에서 클릭 호환성을 확인하세요." :
                        "클릭 호환성 "+(on?"ON":"OFF")+"으로 복구했습니다. 앱에서 입력을 확인해 주세요.";
                }catch{
                    result="화면 복구를 확인하지 못했습니다";
                    explanation="앱 상태를 확인해 주세요. 복구 요청을 반복하지 않았습니다.";
                }
                BeginInvoke((Action)delegate {
                    title.Text=result;
                    description.Text=explanation;
                    close.Enabled=true;
                    finished=true;
                });
            });
            worker.IsBackground=true;
            worker.Start();
        };
        folder.Click+=delegate {
            timer.Stop();
            try {Process.Start("explorer.exe","/select,\""+reportPath+"\"");}
            catch {MessageBox.Show(this,reportPath,"결과 파일 위치");}
        };
        close.Click+=delegate{Close();};
        timer.Interval=20000;
        timer.Tick+=delegate {timer.Stop();Close();};
        FormClosing+=delegate(object sender,FormClosingEventArgs e) {
            if(!finished && e.CloseReason==CloseReason.UserClosing){e.Cancel=true;WindowState=FormWindowState.Minimized;}
        };
        Shown+=delegate {
            var t=new Thread(Collect);
            t.IsBackground=true;
            t.Start();
        };
    }
    private void AddLabel(Label l,int x,int y,int height,float points,bool bold,Color color){
        l.SetBounds(x,y,478,height);
        l.UseMnemonic=false;l.ForeColor=color;
        l.Font=new Font(Font.FontFamily,points,bold?FontStyle.Bold:FontStyle.Regular);
        l.TextAlign=ContentAlignment.MiddleLeft;
        l.AutoEllipsis=true;
        Controls.Add(l);
    }
    private void AddButton(Button b,int x,int width,string text){
        b.SetBounds(x,197,width,38);
        b.Text=text;b.Visible=false;b.FlatStyle=FlatStyle.Flat;
        b.BackColor=Color.FromArgb(47,50,66);
        b.FlatAppearance.BorderColor=Color.FromArgb(82,86,109);
        Controls.Add(b);
    }
    private void Step(int percent,string text){
        BeginInvoke((Action)delegate {
            description.Text=text;
            completed.Size=new Size(Math.Max(1,bar.Width*percent/100),bar.Height);
        });
    }
    internal static string Save(string report){
        string name="AX-Workspace-진단-"+DateTime.Now.ToString("yyyyMMdd-HHmmss-fff",CultureInfo.InvariantCulture)+".txt";
        foreach(string dir in new[]{AppDomain.CurrentDomain.BaseDirectory,
            Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
            Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments),Path.GetTempPath()}){
            if(String.IsNullOrEmpty(dir))continue;
            string path=null;
            bool created=false;
            try {
                var local=new DirectoryInfo(dir);
                if(local.FullName.StartsWith(@"\\") || new DriveInfo(local.Root.FullName).DriveType!=DriveType.Fixed)continue;
                bool redirected=false;
                for(var p=local;p!=null;p=p.Parent){
                    if((p.Attributes&FileAttributes.ReparsePoint)!=0){redirected=true;break;}
                }
                if(redirected)continue;
                path=Path.Combine(local.FullName,name);
                using(var file=new FileStream(path,FileMode.CreateNew,FileAccess.Write,FileShare.None)){
                    created=true;
                    using(var writer=new StreamWriter(file,new UTF8Encoding(true)))writer.Write(report);
                }
                return path;
            }catch{if(created)try{File.Delete(path);}catch{}}
        }
        return null;
    }
    private void Collect(){
        string report;
        try{
            var state=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),@"CompanyAgent\local-ui");
            var checks=new Report(Step);
            report=checks.Generate(state);
            recovery=checks.RecoveryTarget;
        } catch(Exception e){report="AX Workspace 멈춤 진단\r\n진단 일부를 완료하지 못했습니다. "+e.GetType().Name;}
        reportPath=Save(report);
        Step(100,reportPath!=null?"아래 TXT 파일 하나만 전달해 주세요.":"결과를 저장할 수 없습니다.");
        BeginInvoke((Action)delegate {
            finished=true;
            title.Text=reportPath!=null?"진단 결과를 저장했습니다":"저장 위치를 확인해 주세요";
            detail.Text=reportPath??"쓰기 가능한 로컬 폴더에서 다시 실행해 주세요.";
            folder.Visible=reportPath!=null;close.Visible=true;
            if(recovery!=null){
                recover.Visible=true;
                description.Text="화면 복구 시 이전 호환성 OFF 설정은 자동 모드로 바뀔 수 있습니다.";
            }else if(reportPath!=null && String.Equals(Path.GetDirectoryName(reportPath),AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\'),StringComparison.OrdinalIgnoreCase))timer.Start();
        });
    }
    [STAThread]private static void Main(){
        bool first;
        using(var mutex=new Mutex(true,@"Local\AX-Workspace-Freezing-Check-053",out first)){
            if(!first)return;
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using(var form=new ProgressWindow())Application.Run(form);
        }
    }
}
