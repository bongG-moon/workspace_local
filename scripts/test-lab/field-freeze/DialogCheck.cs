using System;
using System.Diagnostics;
using System.Threading;
using System.Windows.Automation;

// Look up known app controls. No desktop-wide search, foreground activation, global input, or clipboard.
internal sealed class DialogCheck
{
    private readonly Process host;
    private readonly IntPtr hwnd;
    private AutomationElement root;
    private volatile bool expired;
    private volatile string stage="화면 연결";
    private volatile string result="";
    private volatile bool completed;

    internal DialogCheck(Process host,IntPtr hwnd) {this.host=host;this.hwnd=hwnd;}

    private bool Current(){
        return !expired && hwnd!=IntPtr.Zero && !host.HasExited && WindowCheck.FindMain(host.Id)==hwnd;
    }
    private void Guard(){
        if(!Current())throw new InvalidOperationException();
    }
    private AutomationElement Id(string id){
        return root.FindFirst(TreeScope.Descendants, new PropertyCondition(AutomationElement.AutomationIdProperty,id));
    }
    private static AutomationElement Named(AutomationElement scope, ControlType type,string name){
        return scope.FindFirst(TreeScope.Descendants, new AndCondition(
            new PropertyCondition(AutomationElement.ControlTypeProperty,type),
            new PropertyCondition(AutomationElement.NameProperty,name)));
    }
    private static bool Visible(AutomationElement e) {
        return e!=null && !e.Current.IsOffscreen && e.Current.IsEnabled;
    }
    private static bool WaitUntil(Func<bool> match,int milliseconds) {
        var watch=Stopwatch.StartNew();
        do {
            try {if(match())return true;}
            catch(ElementNotAvailableException){}
            Thread.Sleep(125);
        } while(watch.ElapsedMilliseconds<milliseconds);
        return false;
    }
    private void Invoke(AutomationElement button) {
        var action=(InvokePattern)button.GetCurrentPattern(InvokePattern.Pattern);
        Guard();
        action.Invoke();
    }
    private AutomationElement Button() {
        var e=Id("new-chat");
        if(e==null || e.Current.Name!="새 업무")e=Named(root,ControlType.Button,"새 업무");
        return e;
    }
    private AutomationElement Editor() {
        var box=Id("task-name");
        if(box==null)box=Named(root,ControlType.Edit,"업무 이름 선택");
        return box;
    }
    private void InspectOnly(){
        // Don't read names, values, selected text, titles or any user data from the running app.
        stage="운영 화면 요소 확인";
        var edit=Id("task-name");
        var button=Id("new-chat");
        result=edit!=null ? (Visible(edit)?"업무 이름 입력칸 표시":"업무 이름 입력칸 감지, 숨김 또는 비활성")
            :button!=null ? (Visible(button)?"새 업무 또는 새 대화 버튼 표시":"시작 버튼 감지, 숨김 또는 비활성")
            :"알려진 화면 요소 미확인";
        if(edit!=null && Visible(edit))
            result+=edit.Current.HasKeyboardFocus ? " (접근성 키보드 포커스 있음)" : " (접근성 키보드 포커스 없음)";
    }
    private void RunTrial(){
        const string marker="AX-입력-055";
        for(int i=1;i<=2;i++){
            string prefix=i+"회 ";
            stage=prefix+"새 업무 버튼 찾기";
            AutomationElement button=null;
            if(!WaitUntil(delegate {button=Button();return Visible(button);},4300))return;
            stage=prefix+"새 업무 열기";
            Invoke(button);
            AutomationElement edit=null;
            if(!WaitUntil(delegate {edit=Editor();return Visible(edit);},2700))return;
            stage=prefix+"이름 입력";
            var input=(ValuePattern)edit.GetCurrentPattern(ValuePattern.Pattern);
            Guard();
            if(input.Current.Value!="")return;
            Guard();
            input.SetValue(marker);
            if(!WaitUntil(delegate{return input.Current.Value==marker;},1500))return;
            stage=prefix+"취소 버튼 찾기";
            var dialog=Id("folder-dialog") ?? Named(root,ControlType.Window,"새 업무 시작");
            var cancel=Named(dialog??root,ControlType.Button,"취소");
            if(!Visible(cancel))return;
            stage=prefix+"취소 및 목록 복귀";
            Invoke(cancel);
            if(!WaitUntil(delegate{return Editor()==null && Visible(Button());},2700))return;
            result+=prefix+"열기, 한글 입력값 확인, 취소, 목록 복귀 성공. ";
        }
        completed=true;
    }
    internal string DirectInput(out string summary){
        int clicks=0,chars=0,tabs=0,escapes=0;
        string zoom="미확인";
        var notes=new System.Collections.Generic.List<string>();
        var worker=new Thread(delegate(){
            string step="체험 창 확인";
            try{
                Guard();
                root=AutomationElement.FromHandle(hwnd);
                foreach(int duration in new[]{50,15}){
                    step=duration+"ms 버튼 위치";
                    var button=Button();
                    if(!Visible(button)){notes.Add("버튼 상태 미확인");break;}
                    var test=new TrialInput(hwnd,button,Current);
                    step=duration+"ms 버튼 누름과 놓음";
                    if(!test.Foreground)notes.Add("비활성 창에서 시작");
                    test.Click(duration);
                    if(!WaitUntil(delegate{return Visible(Editor());},2100)){notes.Add(step+" 후 팝업 미확인");break;}
                    clicks++;
                    notes.Add(duration+"ms 새 업무 열림");
                    step="문자 입력";
                    var edit=Editor();
                    Guard();
                    edit.SetFocus();
                    if(!WaitUntil(delegate{return edit.Current.HasKeyboardFocus;},1000)){notes.Add("입력 초점 미확인");break;}
                    var input=(ValuePattern)edit.GetCurrentPattern(ValuePattern.Pattern);
                    if(input.Current.Value!=""){notes.Add("빈 입력란 미확인");break;}
                    test.Character();
                    if(WaitUntil(delegate{return input.Current.Value=="A";},1200)){chars++;notes.Add("문자 확인");}else notes.Add("문자 미확인");
                    step="Tab 이동";
                    test.Key(9,15);
                    if(WaitUntil(delegate{return !edit.Current.HasKeyboardFocus;},900)){tabs++;notes.Add("Tab 이동 확인");}else notes.Add("Tab 미확인");
                    step="Esc 닫기";
                    test.Key(27,1);
                    if(!WaitUntil(delegate{return Editor()==null && Visible(Button());},1500)){notes.Add("Esc 닫힘 미확인");break;}
                    escapes++;notes.Add("Esc 닫힘 확인");
                }
                step="화면 배율 안내";
                if(Visible(Button())){
                    var test=new TrialInput(hwnd,Button(),Current);
                    test.Zoom(1);
                    bool shown=WaitUntil(delegate{return Id("workspace-zoom-feedback")!=null;},1150);
                    test.Zoom(-1);
                    zoom=!shown?"미확인":WaitUntil(delegate{return Id("workspace-zoom-feedback")==null;},3000)?"표시 후 사라짐":"표시, 사라짐 미확인";
                    notes.Add("배율 안내 "+zoom);
                }
            } catch {notes.Add(step+" 시험 제한");}
        });
        worker.IsBackground=true;
        worker.SetApartmentState(ApartmentState.MTA);
        worker.Start();
        bool done=worker.Join(17000);
        expired=true;
        summary=done?"클릭 "+clicks+"/2 | 문자 "+chars+"/2 | Tab "+tabs+"/2 | Esc "+escapes+"/2 | 배율 안내 "+zoom:"시간 초과";
        return !done?"창 메시지 시간 초과":notes.Count>0?String.Join(" / ",notes):"체험 창 위치 또는 입력 대상 미확인";
    }
    internal string Run(bool demo,out bool passed) {
        var worker=new Thread(delegate(){
            try {
                Guard();
                root=AutomationElement.FromHandle(hwnd);
                if(demo)RunTrial();else InspectOnly();
            } catch(Exception e){
                if(e is ElementNotAvailableException)stage+=" (요소 사라짐)";
                else if(e is InvalidOperationException)stage+=" (창 또는 지원 기능 확인 불가)";
                else stage+=" (접근 제한 또는 처리 오류)";
            }
        });
        worker.IsBackground=true;
        worker.SetApartmentState(ApartmentState.MTA);
        worker.Start();
        bool done=worker.Join(demo?20000:3200);
        expired=true;
        passed=demo && done && completed;
        if(!done)return result+stage+" 시간 초과";
        if(demo && !passed || result.Length==0)return result+stage+" 미확인";
        return result.TrimEnd();
    }
}
