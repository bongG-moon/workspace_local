using System;
using System.IO;
using System.Reflection;
using System.Security.Cryptography;
using System.Diagnostics;
using System.Threading;
using System.Text;
using System.Collections;
using System.Linq;
using Row = System.Collections.Generic.Dictionary<string,object>;

internal sealed class Trials
{
    const string Payload="AX-Workspace-0.23.56.exe";
    readonly string ticket="AXF-"+Guid.NewGuid().ToString("N").Substring(0,20);
    readonly Action<int,string> progress;
    internal readonly StringBuilder Log=new StringBuilder();
    internal readonly string[] Results={"미실행","미실행"};
    internal readonly string[] Inputs={"확인 생략","확인 생략"};
    internal bool SafeToClean=true;
    internal string Cache;
    public Trials(Action<int,string> progress){this.progress=progress;}
    public void Run() {
        string top=Path.GetFullPath(Path.GetTempPath());
        string dir=Path.Combine(top,ticket);
        if(new Uri(dir).IsUnc || new DriveInfo(Path.GetPathRoot(dir)).DriveType!=DriveType.Fixed || Directory.Exists(dir))throw new IOException();
        Directory.CreateDirectory(dir);
        Cache=Path.Combine(dir,"cache");
        try {
            string exe=Path.Combine(dir,Payload);
            using(var source=Assembly.GetExecutingAssembly().GetManifestResourceStream(Payload))
            using(var output=new FileStream(exe,FileMode.CreateNew,FileAccess.Write,FileShare.None)){
                if(source==null)throw new InvalidDataException();
                source.CopyTo(output);
            }
            using(var sha=SHA256.Create())
            using(var file=File.OpenRead(exe)){
                if(BitConverter.ToString(sha.ComputeHash(file)).Replace("-","")!=Reference.Digest)throw new InvalidDataException();
                Test(exe,Path.Combine(dir,"a"),0);
                if(SafeToClean)Test(exe,Path.Combine(dir,"b"),1);
                else Log.AppendLine("첫 체험 실행의 종료 미확인으로 다음 실행을 생략했습니다.");
            }
        } finally {
            if(SafeToClean && String.Equals(Path.GetFullPath(dir),Path.Combine(top,ticket),StringComparison.OrdinalIgnoreCase)){
                for(int retry=0;retry<8 && Directory.Exists(dir);retry++){
                    try {Clean(dir,dir);} catch {Thread.Sleep(450);}
                }
                if(Directory.Exists(dir))Log.AppendLine("체험 임시 폴더가 사용 중이어서 일부 파일이 남았습니다.");
            } else Log.AppendLine("체험 창 종료를 확인하지 못해 임시 폴더를 보존했습니다.");
        }
    }
    // Delete only our new, non-reparse temp tree. Never follow a WebView junction.
    static void Clean(string root,string dir){
        if ((File.GetAttributes(dir)&FileAttributes.ReparsePoint)!=0)throw new IOException();
        foreach(var path in Directory.GetFileSystemEntries(dir)){
            if(!Path.GetFullPath(path).StartsWith(root+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))
                throw new IOException();
            var attr=File.GetAttributes(path);
            if((attr&FileAttributes.ReparsePoint)!=0)throw new IOException();
            if((attr&FileAttributes.Directory)!=0)Clean(root,path);else File.Delete(path);
        }
        Directory.Delete(dir,false);
    }
    void Test(string exe,string folder,int index){
        bool on=index==0;
        string label=on?"A  호환성 ON":"B  호환성 OFF";
        Log.AppendLine().AppendLine("["+label+"]");
        progress(28+index*34,label+"    체험 창을 준비하고 있습니다");
        string state=Path.Combine(folder,"demo");
        // Same as a regular launch. Do not force a role or alter the inherited
        // token. The packaged launcher still verifies the user, session and role.
        var start=new ProcessStartInfo(exe,"--demo --state \""+folder+"\" --cache-root \""+Cache+"\""){
            UseShellExecute=false,WorkingDirectory=Path.GetDirectoryName(exe),CreateNoWindow=true,WindowStyle=ProcessWindowStyle.Hidden
        };
        start.EnvironmentVariables["AX_WORKSPACE_INPUT_COMPATIBILITY"]=on?"1":"0";
        start.EnvironmentVariables["CLAUDE_CONFIG_DIR"]=Path.Combine(folder,"trial-config");
        var started=DateTime.UtcNow;
        var timer=Stopwatch.StartNew();
        LocalApp app=null;
        Process host=null,entry=null;
        string phase="체험 실행";
        try{
            entry=Process.Start(start);
            SafeToClean=false;
            phase="체험 서버 시작";
            string record=Path.Combine(state,"runtime.json");
            while(timer.Elapsed.TotalSeconds<70){
                if(File.Exists(record)){
                    phase="체험 서버 식별";
                    try {app=new LocalApp(state,started);break;}
                    catch{if(timer.Elapsed.TotalSeconds>=45)break;}
                }
                if(entry.HasExited && entry.ExitCode!=0){
                    Log.AppendLine("실행기 종료 코드 "+entry.ExitCode);
                    if(entry.ExitCode==20)Log.AppendLine("오류 안내창을 표시했습니다. 표시된 WS 번호를 함께 알려 주세요. 20만으로 원인을 판정할 수 없습니다.");
                    Results[index]="체험 시작 중단 (실행기 종료 "+entry.ExitCode+")";
                    return;
                }
                Thread.Sleep(400);
            }
            if(app==null){
                Results[index]=phase+" 미확인 (제한 시간)";
                Log.AppendLine(Results[index]);
                return;
            }
            Log.AppendLine(app.Description()+" | 빌드 "+app.DemoBuild);
            phase="실제 적용 확인";
            if(!app.Verified(on))throw new InvalidOperationException();
            phase="체험 창 식별";
            Row ready=null;
            var readyWait=Stopwatch.StartNew();
            do {
                try{ready=app.Ready();}catch{}
                if(ready!=null || app.Server.HasExited)break;
                Thread.Sleep(220);
            }while(readyWait.Elapsed.TotalSeconds<5);
            if(ready==null)throw new InvalidDataException();
            host=Process.GetProcessById(ready.Number("hostPid"));
            var root=Data.HostRoot(host,ready);
            var hwnd=WindowCheck.FindMain(host.Id);
            if(String.IsNullOrEmpty(root) || !root.StartsWith(Cache+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase)
                || host.StartTime.ToUniversalTime()<started.AddSeconds(-1) || hwnd==IntPtr.Zero
                || Convert.ToInt64(ready.Item("hwnd"))!=hwnd.ToInt64())throw new InvalidDataException();
            Log.AppendLine("체험 창 PID "+host.Id+" | 서버 준비 "+timer.ElapsedMilliseconds+"ms");
            phase="앱 화면 준비";
            var wait=Stopwatch.StartNew();
            string status="";
            do {
                try {
                    var events=Data.ReadFile(Path.Combine(state,"ui-diagnostics.json"),262144).Item("events") as IEnumerable;
                    Row row=events.OfType<Row>().LastOrDefault(r=>r.Text("module")=="app" && r.Text("event")=="startup"
                        && r.Text("launchId")==ready.Text("launchId") && r.Number("hostPid")==host.Id);
                    status=row.Text("status");
                } catch{}
                if(status=="ready" || status=="failed" || host.HasExited)break;
                Thread.Sleep(280);
            }while(wait.Elapsed.TotalSeconds<22);
            if(status!="ready"){
                Log.AppendLine(status=="failed"?"화면 시작 오류 기록됨":"화면 준비 신호 미확인");
                throw new InvalidOperationException();
            }
            Log.AppendLine("화면 준비 완료 "+timer.ElapsedMilliseconds+"ms");
            phase="새 업무 자동 확인";
            progress(45+index*34,label+"    새 업무 열기와 입력, 취소를 확인합니다");
            bool pass;
            string detail=new DialogCheck(host,hwnd).Run(true,out pass);
            Log.AppendLine("Windows 접근성 확인 | "+detail);
            Results[index]=pass?"팝업 2회 통과":"팝업 동작 미확인";
            if(pass)Log.AppendLine("체험 창 직접 메시지 | "+new DialogCheck(host,hwnd).DirectInput(out Inputs[index]));
            Log.AppendLine(WindowCheck.Inspect(host.Id));
        } catch(Exception ex) {
            Results[index]=phase+" 미확인";
            Log.AppendLine(Results[index]+" | "+ex.GetType().Name);
        } finally {
            if(app!=null){
                try {SafeToClean=app.StopDemo() && (host==null || host.WaitForExit(6000));}catch{SafeToClean=false;}
                app.Dispose();
            }
            if(host!=null)host.Dispose();
            if(entry!=null)entry.Dispose();
            Log.AppendLine(SafeToClean?(app==null?"체험 미시작":"체험 종료 확인"):"체험 종료 미확인");
        }
    }
}
