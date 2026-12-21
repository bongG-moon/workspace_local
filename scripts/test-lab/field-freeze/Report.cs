using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Principal;
using System.Text;
using Row = System.Collections.Generic.Dictionary<string,object>;

internal sealed class Report
{
    private readonly DateTime started=DateTime.Now;
    private readonly Stopwatch clock=Stopwatch.StartNew();
    private readonly StringBuilder live=new StringBuilder();
    private readonly Action<int,string> progress;
    private readonly Trials trials;
    private string history="",route="미확인",screen="창 미확인",service="미확인",root;
    private int activePid;
    private DateTime activeTime;
    internal Recovery RecoveryTarget {get; private set;}

    internal Report(Action<int,string> notify) {
        progress=notify; trials=new Trials(progress);
    }

    private void InspectLive(string state){
        Row ready=null;
        bool present=File.Exists(Path.Combine(state,"runtime.json"));
        try {
            var watch=Stopwatch.StartNew();
            using(var app=new LocalApp(state,null)){
                service="응답 "+watch.ElapsedMilliseconds+"ms";
                if(app.Routing.Is("available",true))route=app.Routing.Flag("applied");
                live.AppendLine(app.Description());
                ready=app.Ready();
                // Only a live authenticated observation can offer recovery.
                // The read-only fallback below may match historical records.
                try{RecoveryTarget=Recovery.Observe(app,ready);}catch{RecoveryTarget=null;}
            }
        } catch (Exception e){
            if(service=="미확인")service=!present?"연결 기록 없음":e is System.Net.WebException
                ?"통신 확인 불가 ("+((System.Net.WebException)e).Status+")":"연결 대상 미확인";
        }
        if(ready==null)try{ready=Data.Ready(state,0,null);}catch{}
        if(ready!=null)try {
            using(var host=Process.GetProcessById(ready.Number("hostPid"))){
                string folder=Data.HostRoot(host,ready);
                IntPtr hwnd=WindowCheck.FindMain(host.Id);
                if(folder!=null && hwnd!=IntPtr.Zero && hwnd.ToInt64()==Convert.ToInt64(ready.Item("hwnd"))){
                    root=folder;
                    activePid=host.Id;
                    activeTime=host.StartTime.ToUniversalTime();
                    live.AppendLine("창 PID "+host.Id+" | AX "+ready.Version("version")+" | WebView2 "+ready.Version("runtime"));
                    live.AppendLine(WindowCheck.Inspect(activePid));
                    bool unused;
                    screen=new DialogCheck(host,hwnd).Run(false,out unused);
                    live.AppendLine("운영 화면 읽기 | "+screen);
                }
            }
        } catch {live.AppendLine("기록과 일치하는 창을 끝까지 확인하지 못했습니다.");}
        if(activePid==0) {
            RecoveryTarget=null;
            live.AppendLine("운영 창과 마지막 실행 기록의 일치를 확인하지 못했습니다. 기본 창 응답만 살펴봅니다.");
            int matched=0;
            foreach(var p in Process.GetProcessesByName("Workspace.Desktop")){
                using(p)try {
                    if(matched<3 && WindowCheck.FindMain(p.Id)!=IntPtr.Zero){
                        live.AppendLine(WindowCheck.Inspect(p.Id)); matched++;
                    }
                }catch{}
            }
            if(matched==0)live.AppendLine("같은 Windows 세션에서 AX 기본 창을 찾지 못했습니다.");
        }
    }
    private void CheckAgain(){
        if(activePid==0)return;
        live.AppendLine().AppendLine("[비교 실행 후 운영 창]");
        try {
            using(var host=Process.GetProcessById(activePid)){
                if(host.StartTime.ToUniversalTime()==activeTime && !host.HasExited){
                    live.AppendLine("동일 실행 유지 | PID "+activePid);
                    live.AppendLine(WindowCheck.Inspect(activePid));return;
                }
            }
        }catch{}
        RecoveryTarget=null;
        live.AppendLine("처음 확인한 운영 창이 닫혔거나 변경되었습니다.");
    }
    internal static string Role(){
        try {
            using(var identity=WindowsIdentity.GetCurrent()){
                var current=new WindowsPrincipal(identity);
                return current.IsInRole(WindowsBuiltInRole.Administrator) ? "관리자 권한" : "일반 권한";
            }
        }catch{return "미확인";}
    }
    internal string Generate(string state) {
        string role=Role();
        progress(6,"운영 창과 WebView2 응답을 확인하고 있습니다");
        try{InspectLive(state);}catch{RecoveryTarget=null;live.AppendLine("운영 창 정보 일부 미확인");}
        progress(19,"버전과 최근 실행 기록을 비교하고 있습니다");
        try{history=HistoryCheck.Inspect(state,root);}catch{history="실행 기록 확인 불가";}
        progress(24,"독립된 체험 환경을 준비하고 있습니다");
        try{trials.Run();}catch(Exception ex){trials.Log.AppendLine("체험 준비 제한 | "+ex.GetType().Name);}
        progress(94,"기존 창 상태를 다시 확인하고 결과를 정리합니다");
        try{CheckAgain();}catch{RecoveryTarget=null;}
        var text=new StringBuilder();
        text.AppendLine("AX Workspace  |  멈춤 진단  0.23.55  /  1.2");
        text.AppendLine(started.ToString("yyyy-MM-dd HH:mm:ss",CultureInfo.InvariantCulture)+" (PC 현지 시각)   소요 "+clock.ElapsedMilliseconds/1000+"초");
        text.AppendLine().AppendLine("[요약]");
        text.AppendLine("진단기     "+role+" | 체험 실행은 현재 권한을 그대로 사용하고 앱에서 검증합니다.");
        if(role=="관리자 권한")text.AppendLine("이 권한에서 구 진단기 1.0의 일반 권한 지정은 WS-33을 일으킬 수 있습니다.");
        text.AppendLine("운영 앱     서버 "+service+" | 실제 클릭 호환성 "+route+" | "+screen);
        text.AppendLine("체험 A      호환성 ON   "+trials.Results[0]);
        text.AppendLine("    "+trials.Inputs[0]);
        text.AppendLine("체험 B      호환성 OFF  "+trials.Results[1]);
        text.AppendLine("    "+trials.Inputs[1]);
        if(!trials.SafeToClean)text.AppendLine("체험 창이 남아 있는지는 확인하지 못했습니다. ‘화면 체험 중’ 창이 보일 때만 닫아 주세요.");
        if(trials.Results.All(x=>x=="팝업 2회 통과"))
            text.AppendLine("두 체험 창의 접근성 동작이 완료됐습니다. 아래의 창 메시지 결과도 함께 확인하세요.");
        else if(trials.Results.Count(x=>x=="팝업 2회 통과")==1)
            text.AppendLine("두 체험 결과가 다릅니다. 미확인 단계와 실행 환경 차이를 먼저 확인하세요.");
        else text.AppendLine("호환성에 따른 차이를 판정할 수 없습니다. 체험 시작과 화면 접근 상태를 확인하세요.");
        text.AppendLine("버튼 누름 설정은 50ms와 15ms입니다. 횟수는 두 번의 예정된 시험 중 동작을 확인한 수입니다.");
        text.AppendLine("진단 중 운영 앱에 클릭, 키 입력, 종료 또는 복구 요청을 보내지 않았습니다.");
        text.AppendLine("접근성 호출과 지정한 체험 창에 보낸 메시지는 물리 입력과 다릅니다. 미확인은 고장 판정이 아닙니다.");
        text.AppendLine().AppendLine("[운영 앱 관측]").AppendLine(live.ToString().TrimEnd());
        text.AppendLine().AppendLine("[시스템과 운영 앱 기록]").AppendLine(history);
        text.AppendLine().AppendLine("[독립 실행 비교  |  AX Workspace 0.23.55  |  매번 빈 프로필]");
        text.AppendLine(trials.Log.ToString().TrimEnd());
        text.AppendLine().AppendLine("점검 끝");
        return text.ToString();
    }
}
