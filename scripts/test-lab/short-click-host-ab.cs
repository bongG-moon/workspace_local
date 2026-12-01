// Diagnostic-only fixed-page HWND input comparison. No production code or user profile.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed class ShortClickHostAB : Form {
    [StructLayout(LayoutKind.Sequential)] struct Pt { public int x,y; }
    [StructLayout(LayoutKind.Sequential)] struct Rect { public int left,top,right,bottom; }
    [StructLayout(LayoutKind.Sequential)] struct Mouse { public int x,y; public uint data,flags,time; public UIntPtr extra; }
    [StructLayout(LayoutKind.Sequential)] struct Input { public uint type; public Mouse mouse; }
    [StructLayout(LayoutKind.Sequential)] struct Row {
        public long qpc,costTicks; public ulong hwnd,foreground,focus,capture;
        public uint pid,tid,layer,message,messageTime,flags; public int x,y,leftDown; public uint mouseActivateResult;
    }
    [StructLayout(LayoutKind.Sequential)] struct TraceStatus {
        public long observed,overflow,contention,maxCostTicks,frequency;
        public int count,capacity,active,hooks,failures,lastError,cleanupFailures,threadLimit;
    }
    delegate bool EnumProc(IntPtr hwnd,IntPtr arg);
    [DllImport("user32.dll",SetLastError=true)] static extern uint SendInput(uint count,Input[] values,int size);
    [DllImport("user32.dll",SetLastError=true)] static extern bool SetCursorPos(int x,int y);
    [DllImport("user32.dll")] static extern bool GetCursorPos(out Pt point);
    [DllImport("user32.dll")] static extern short GetAsyncKeyState(int key);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr hwnd,int command);
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(Pt point);
    [DllImport("user32.dll")] static extern bool IsChild(IntPtr parent,IntPtr child);
    [DllImport("user32.dll")] static extern bool IsWindow(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr root,EnumProc callback,IntPtr arg);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr hwnd,out Rect rect);
    [DllImport("user32.dll")] static extern bool ScreenToClient(IntPtr hwnd,ref Pt point);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr hwnd,StringBuilder value,int capacity);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd,out uint pid);
    [DllImport("user32.dll",SetLastError=true)] static extern bool PostMessage(IntPtr hwnd,uint message,IntPtr wparam,IntPtr lparam);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true,ExactSpelling=true)] static extern IntPtr CreateWaitableTimerExW(IntPtr attributes,string name,uint flags,uint access);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool SetWaitableTimer(IntPtr timer,ref long dueTime,int period,IntPtr callback,IntPtr argument,bool resume);
    [DllImport("kernel32.dll")] static extern uint WaitForSingleObject(IntPtr handle,uint milliseconds);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("AxClickTrace.dll",CallingConvention=CallingConvention.Cdecl)] static extern int AxTraceStart(IntPtr root,uint duration,int lowLevel);
    [DllImport("AxClickTrace.dll",CallingConvention=CallingConvention.Cdecl)] static extern int AxTraceAddWindow(IntPtr hwnd);
    [DllImport("AxClickTrace.dll",CallingConvention=CallingConvention.Cdecl)] static extern int AxTraceDrain([Out] Row[] rows,int capacity);
    [DllImport("AxClickTrace.dll",CallingConvention=CallingConvention.Cdecl)] static extern void AxTraceStatus(out TraceStatus state);
    [DllImport("AxClickTrace.dll",CallingConvention=CallingConvention.Cdecl)] static extern void AxTraceStop();
    sealed class Trial {
        public int index,requestedHoldMs,counterBefore,counterAfter,hostStallMs;
        public long downCallQpc,downReturnedQpc,upCallQpc,upReturnedQpc,queryStartQpc,queryEndQpc;
        public double actualCallHoldMs,downCallDurationMs,clockUncertaintyMs;
        public double? domHoldMs,domDownDelayEstimateMs;
        public bool success,foregroundBefore,foregroundAfter,cursorMoved;
        public string error;
        public object[] events;
    }
    readonly string output,mode;
    readonly bool hostRouting;
    readonly int perInterval,stallMs;
    readonly WebView2 view=new WebView2 {Dock=DockStyle.Fill,AllowExternalDrop=true};
    readonly JavaScriptSerializer json=new JavaScriptSerializer {MaxJsonLength=32*1024*1024};
    readonly List<Trial> trials=new List<Trial>();
    readonly List<Row> nativeRows=new List<Row>();
    readonly List<object> windows=new List<object>(),memory=new List<object>();
    readonly List<object> nativeTargets=new List<object>();
    readonly HashSet<uint> registeredThreads=new HashSet<uint>();
    readonly HashSet<int> ownedPids=new HashSet<int>();
    readonly Row[] drainBuffer=new Row[4096];
    string runtime,error;
    object coordinateContext;
    int nativeRowsOmitted,nativeStartResult=-1,nativeTargetErrors,nativeDrainErrors,resultCode=1;
    bool traceStarted,complete,cursorPositioned,finishing;
    volatile bool cancelled;
    TraceStatus beforeStop,afterStop;
    Pt targetPoint,originalCursor;
    IntPtr postedTarget;
    [STAThread] static int Main(string[] args) {
        if(args.Length==0){
            try{
                string configPath=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"ab-run.json");
                var info=new FileInfo(configPath);if(!info.Exists||info.Length>4096)return 2;
                var config=new JavaScriptSerializer{MaxJsonLength=4096}.Deserialize<Dictionary<string,object>>(File.ReadAllText(configPath));
                string selected=Path.GetFullPath((string)config["output"]);
                if(!String.Equals(selected.TrimEnd(Path.DirectorySeparatorChar),AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar),StringComparison.OrdinalIgnoreCase))return 2;
                args=new[]{selected,(string)config["mode"],Convert.ToBoolean(config["allowHostInputProcessing"]).ToString(),Convert.ToInt32(config["perInterval"]).ToString(),Convert.ToInt32(config["hostStallMs"]).ToString()};
            }catch{return 2;}
        }
        int count,stall;bool routing;
        if(args.Length!=5||(args[1]!="sendinput"&&args[1]!="posted")||!Boolean.TryParse(args[2],out routing)||!Int32.TryParse(args[3],out count)||count<1||count>30||!Int32.TryParse(args[4],out stall)||stall<0||stall>1000)return 2;
        Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
        using(var form=new ShortClickHostAB(args[0],args[1],routing,count,stall)){Application.Run(form);return form.resultCode;}
    }
    protected override bool ShowWithoutActivation {get{return true;}}
    protected override void OnFormClosing(FormClosingEventArgs e){
        if(!finishing){cancelled=true;e.Cancel=true;}
        base.OnFormClosing(e);
    }
    ShortClickHostAB(string output,string mode,bool routing,int count,int stall) {
        this.output=Path.GetFullPath(output);this.mode=mode;hostRouting=routing;perInterval=count;stallMs=stall;
        Text="AX short click A/B - host routing "+routing;ClientSize=new Size(800,500);StartPosition=FormStartPosition.Manual;
        Location=mode=="posted"?new Point(-16000,-16000):new Point(80,80);
        if(mode=="posted"){ShowInTaskbar=false;Opacity=0;}
        Controls.Add(view);Shown+=async delegate{await Run();};
    }
    static double Ms(long ticks){return ticks*1000.0/Stopwatch.Frequency;}
    static void WaitUntil(long start,int ms) {
        IntPtr timer=CreateWaitableTimerExW(IntPtr.Zero,null,2,0x00100002);
        if(timer==IntPtr.Zero)throw new Win32Exception(Marshal.GetLastWin32Error(),"High-resolution local timer unavailable");
        try {
            double remaining=ms-Ms(Stopwatch.GetTimestamp()-start);if(remaining<=0)return;
            long due=-Math.Max(1,(long)Math.Ceiling(remaining*10000));
            if(!SetWaitableTimer(timer,ref due,0,IntPtr.Zero,IntPtr.Zero,false)||WaitForSingleObject(timer,5000)!=0)throw new InvalidOperationException("Local hold timer failed");
        } finally {CloseHandle(timer);}
    }
    async Task<T> Deadline<T>(Task<T> task){if(await Task.WhenAny(task,Task.Delay(10000))!=task)throw new TimeoutException("WebView command deadline");return await task;}
    Dictionary<string,object> Decode(string value){return json.Deserialize<Dictionary<string,object>>(value);}
    void RegisterNativeTarget(IntPtr hwnd){
        if(!traceStarted)return;
        uint pid;uint tid=GetWindowThreadProcessId(hwnd,out pid);
        if(!registeredThreads.Add(tid))return;
        int result=AxTraceAddWindow(hwnd); // Win32 error code: zero is success.
        nativeTargets.Add(new{hwnd=hwnd.ToInt64(),pid=pid,tid=tid,error=result,coverage="installation_only_until_callback_observed"});
        if(result!=0)nativeTargetErrors++;
    }
    void Discover() {
        windows.Clear();postedTarget=IntPtr.Zero;
        RegisterNativeTarget(Handle);
        EnumChildWindows(Handle,delegate(IntPtr hwnd,IntPtr arg){
            uint pid;uint tid=GetWindowThreadProcessId(hwnd,out pid);Rect rect;GetWindowRect(hwnd,out rect);
            var name=new StringBuilder(256);GetClassName(hwnd,name,name.Capacity);
            windows.Add(new{hwnd=hwnd.ToInt64(),pid=pid,tid=tid,className=name.ToString(),rect=rect});
            if(targetPoint.x>=rect.left&&targetPoint.x<rect.right&&targetPoint.y>=rect.top&&targetPoint.y<rect.bottom)postedTarget=hwnd;
            RegisterNativeTarget(hwnd);return true;
        },IntPtr.Zero);
        if(nativeTargetErrors!=0)throw new InvalidOperationException("Native target observation unavailable; no input sent");
    }
    void Drain() {
        if(!traceStarted)return;
        int count;
        while((count=AxTraceDrain(drainBuffer,drainBuffer.Length))>0)for(int i=0;i<count;i++){
            if(nativeRows.Count<30000)nativeRows.Add(drainBuffer[i]);else nativeRowsOmitted++;
        }
        if(count<0)nativeDrainErrors++;
    }
    void SampleMemory(string phase) {
        ownedPids.Add(Process.GetCurrentProcess().Id);foreach(var info in view.CoreWebView2.Environment.GetProcessInfos())ownedPids.Add(info.ProcessId);
        var rows=new List<object>();foreach(int pid in ownedPids)try{using(var p=Process.GetProcessById(pid)){rows.Add(new{pid=pid,privateBytes=p.PrivateMemorySize64,handles=p.HandleCount});}}catch(ArgumentException){}
        memory.Add(new{phase=phase,qpc=Stopwatch.GetTimestamp(),managedBytes=GC.GetTotalMemory(false),processes=rows});
    }
    void VerifyTarget() {
        if(cancelled)throw new OperationCanceledException("Test window closed; no further down sent");
        if(GetForegroundWindow()!=Handle)throw new InvalidOperationException("Foreground changed; no further down sent");
        Pt cursor;if(!GetCursorPos(out cursor)||cursor.x!=targetPoint.x||cursor.y!=targetPoint.y)throw new InvalidOperationException("Pointer moved; no further down sent");
        IntPtr at=WindowFromPoint(cursor);if(at!=Handle&&!IsChild(Handle,at))throw new InvalidOperationException("Pointer is outside the owned window; no input sent");
        if((GetAsyncKeyState(1)&0x8000)!=0)throw new InvalidOperationException("Left button already held; no input sent");
    }
    void Send(bool down) {
        if(mode=="sendinput"){
            var input=new Input{type=0,mouse=new Mouse{flags=down?2u:4u,extra=new UIntPtr(0x41585343u)}};
            if(SendInput(1,new[]{input},Marshal.SizeOf(typeof(Input)))!=1)throw new Win32Exception(Marshal.GetLastWin32Error(),"SendInput failed");
        } else {
            if(!IsWindow(postedTarget)||!IsChild(Handle,postedTarget))throw new InvalidOperationException("Owned input child disappeared");
            Pt point=targetPoint;if(!ScreenToClient(postedTarget,ref point))throw new InvalidOperationException("Cannot map child point");
            IntPtr packed=new IntPtr((point.y&0xffff)<<16|(point.x&0xffff));
            if(!PostMessage(postedTarget,down?0x0201u:0x0202u,new IntPtr(down?1:0),packed))throw new Win32Exception(Marshal.GetLastWin32Error(),"PostMessage failed");
        }
    }
    void SendTrial(Trial trial,ManualResetEvent ready,ManualResetEvent go) {
        ready.Set();go.WaitOne();WaitUntil(Stopwatch.GetTimestamp(),50);
        if(cancelled)throw new OperationCanceledException("Test window closed; no further down sent");
        if(mode=="sendinput")VerifyTarget();
        bool held=false;
        try{trial.downCallQpc=Stopwatch.GetTimestamp();Send(true);held=true;trial.downReturnedQpc=Stopwatch.GetTimestamp();trial.downCallDurationMs=Ms(trial.downReturnedQpc-trial.downCallQpc);WaitUntil(trial.downCallQpc,trial.requestedHoldMs);}
        finally{if(held){trial.upCallQpc=Stopwatch.GetTimestamp();Send(false);trial.upReturnedQpc=Stopwatch.GetTimestamp();}}
        trial.actualCallHoldMs=Ms(trial.upCallQpc-trial.downCallQpc);
    }
    void Save() {
        bool traceComplete=nativeStartResult==0&&beforeStop.active!=0&&beforeStop.threadLimit==0&&nativeTargetErrors==0&&nativeDrainErrors==0&&beforeStop.failures==0&&beforeStop.overflow==0&&beforeStop.contention==0&&nativeRowsOmitted==0&&afterStop.cleanupFailures==0&&afterStop.active==0&&afterStop.hooks==0&&afterStop.count==0;
        var report=new{format=1,complete=complete,passed=complete&&error==null&&trials.Count==perInterval*6&&trials.All(t=>t.success)&&traceComplete,error=error,
            mode=mode,allowHostInputProcessing=hostRouting,hostStallMs=stallMs,runtime=runtime,sdk=typeof(CoreWebView2).Assembly.GetName().Version.ToString(),qpcFrequency=Stopwatch.Frequency,
            scope=mode=="sendinput"?"Windows SendInput into an isolated actual WebView2 fixed button; not physical hardware or product/Claude workflow.":"Posted WM_LBUTTONDOWN/UP to an owned discovered WebView child; bypasses OS input routing and physical button state. Diagnostic comparison only.",
            timing="High resolution process-local timer on worker thread. Native QPC is call time; DOM observation aligned to query brackets. No supplied CDP timestamps or browser-protocol clicks.",
            lowLevelObserverEnabled=mode=="sendinput"&&stallMs==0,
            lowLevelObserverNote=stallMs>0?"Disabled during deliberate host stall: a low-level hook on that UI thread would block SendInput itself and contaminate short hold timing. Queue/window-procedure observers remain enabled.":"Low-level hook callback runs on the host UI thread. Down call duration and observed native/DOM hold must be checked separately from the requested interval.",
            limitations="Fixed button only. Drag capture, text selection, resize, keyboard/IME, external drops and product workflow require separate regression checks.",coordinateContext=coordinateContext,nativeTraceComplete=traceComplete,
            planned=perInterval*6,attempted=trials.Count,successful=trials.Count(t=>t.success),trials=trials,windows=windows,postedTarget=postedTarget.ToInt64(),
            nativeRows=nativeRows,nativeRowsOmitted=nativeRowsOmitted,nativeStartError=nativeStartResult,nativeTargets=nativeTargets,nativeTargetErrors=nativeTargetErrors,nativeDrainErrors=nativeDrainErrors,nativeBeforeStop=beforeStop,nativeAfterStop=afterStop,memory=memory,ownedProcessIds=ownedPids.ToArray()};
        File.WriteAllText(Path.Combine(output,"short-click-result.json"),json.Serialize(report),new UTF8Encoding(false));
    }
    async Task Run() {
        try {
            Directory.CreateDirectory(output);
            var env=await CoreWebView2Environment.CreateAsync(null,Path.Combine(output,"profile"));
            var options=env.CreateCoreWebView2ControllerOptions();options.AllowHostInputProcessing=hostRouting;
            if(options.AllowHostInputProcessing!=hostRouting)throw new InvalidOperationException("Controller option readback mismatch");
            await Deadline(view.EnsureCoreWebView2Async(env,options).ContinueWith(t=>{if(t.IsFaulted)throw t.Exception;return true;}));runtime=env.BrowserVersionString;
            view.CoreWebView2.Settings.AreDevToolsEnabled=false;view.CoreWebView2.Settings.AreHostObjectsAllowed=false;
            view.CoreWebView2.Settings.IsWebMessageEnabled=false;
            var loaded=new TaskCompletionSource<bool>();view.CoreWebView2.NavigationCompleted+=delegate(object sender,CoreWebView2NavigationCompletedEventArgs e){if(e.IsSuccess)loaded.TrySetResult(true);else loaded.TrySetException(new InvalidOperationException("Page load failed"));};
            view.CoreWebView2.NavigateToString(@"<!doctype html><meta charset='utf-8'><style>body{font:20px sans-serif}button{position:fixed;left:40px;top:60px;width:220px;height:80px}</style><p>Isolated short click comparison</p><button id='test'>Click test</button><script>
window.testCount=0;window.testEvents=[];window.eventDrops=0;
for(const kind of ['pointerdown','mousedown','pointerup','mouseup','click'])window.addEventListener(kind,e=>{if(e.button!==0)return;if(testEvents.length>=32){eventDrops++;return;}testEvents.push({kind,eventTime:e.timeStamp,observedMs:performance.now(),trusted:e.isTrusted,button:e.button,buttons:e.buttons,x:e.clientX,y:e.clientY,target:e.target.id});},{capture:true,passive:true});
document.getElementById('test').onclick=()=>{testCount++;document.querySelector('p').textContent='count '+testCount};
window.takeTest=()=>({count:testCount,events:testEvents.splice(0),dropped:eventDrops,now:performance.now(),hidden:document.hidden,focused:document.hasFocus()});</script>");
            await Deadline(loaded.Task);
            if(json.Deserialize<string>(await Deadline(view.CoreWebView2.ExecuteScriptAsync("document.elementFromPoint(150,100)?.id")))!="test")throw new InvalidOperationException("Test target not hit-testable");
            var viewport=Decode(await Deadline(view.CoreWebView2.ExecuteScriptAsync("({width:innerWidth,height:innerHeight,dpr:devicePixelRatio})")));
            double scaleX=view.ClientSize.Width/Convert.ToDouble(viewport["width"]),scaleY=view.ClientSize.Height/Convert.ToDouble(viewport["height"]);
            if(scaleX<=0||scaleY<=0)throw new InvalidOperationException("Invalid WebView coordinate scale");
            var point=view.PointToScreen(new Point((int)Math.Round(150*scaleX),(int)Math.Round(100*scaleY)));targetPoint=new Pt{x=point.X,y=point.Y};
            coordinateContext=new{cssX=150,cssY=100,scaleX=scaleX,scaleY=scaleY,viewport=viewport,screen=targetPoint};
            if(mode=="sendinput"){
                // Launchers may request SW_HIDE. Show only this isolated test
                // form without activation; the driver selects it explicitly.
                Show();ShowWindow(Handle,4); // SW_SHOWNOACTIVATE
                File.WriteAllText(Path.Combine(output,"ready.json"),json.Serialize(new{pid=Process.GetCurrentProcess().Id,hwnd=Handle.ToInt64(),title=Text,targetScreen=targetPoint,startSignal=Path.Combine(output,"start.signal"),waitSeconds=180}));
                for(int wait=0;wait<720&&!cancelled&&(!File.Exists(Path.Combine(output,"start.signal"))||GetForegroundWindow()!=Handle);wait++)await Task.Delay(250);
                if(cancelled)throw new OperationCanceledException("Test window closed; no input sent");
                if(!File.Exists(Path.Combine(output,"start.signal"))||GetForegroundWindow()!=Handle)throw new InvalidOperationException("Start signal or own foreground missing; no input sent");
                if(!GetCursorPos(out originalCursor))throw new Win32Exception(Marshal.GetLastWin32Error(),"Cannot read cursor; no input sent");
                if(!SetCursorPos(point.X,point.Y))throw new Win32Exception(Marshal.GetLastWin32Error(),"Cannot position owned test target; no input sent");
                cursorPositioned=true;
                view.Focus();await Task.Delay(250);VerifyTarget();
            }
            // Native API takes milliseconds and returns a Win32 error code.
            // Record ownership immediately so every later error stops our hooks.
            nativeStartResult=AxTraceStart(Handle,300000,mode=="sendinput"&&stallMs==0?1:0);
            traceStarted=nativeStartResult==0;
            if(!traceStarted)throw new Win32Exception(nativeStartResult,"Native observer start failed; no input sent");
            Discover();
            AxTraceStatus(out beforeStop);
            if(beforeStop.active==0||beforeStop.hooks==0||beforeStop.failures!=0||beforeStop.threadLimit!=0)throw new InvalidOperationException("Native observer support incomplete; no input sent");
            if(mode=="posted"&&postedTarget==IntPtr.Zero)throw new InvalidOperationException("No owned child target");
            var schedule=new List<int>();var random=new Random(30802026);
            for(int block=0;block<perInterval;block++){var holds=new[]{30,40,50,60,70,80};for(int i=holds.Length-1;i>0;i--){int j=random.Next(i+1),temp=holds[i];holds[i]=holds[j];holds[j]=temp;}schedule.AddRange(holds);}
            await Deadline(view.CoreWebView2.ExecuteScriptAsync("takeTest()"));SampleMemory("before");
            int previous=0;
            for(int i=0;i<schedule.Count;i++){
                if(cancelled)throw new OperationCanceledException("Test window closed; no further down sent");
                var trial=new Trial{index=i+1,requestedHoldMs=schedule[i],hostStallMs=stallMs,counterBefore=previous,foregroundBefore=GetForegroundWindow()==Handle};
                trials.Add(trial);
                try{
                    using(var ready=new ManualResetEvent(false))using(var go=new ManualResetEvent(false)){
                        Task sender=Task.Run(()=>SendTrial(trial,ready,go));
                        while(!ready.WaitOne(0))await Task.Delay(1);go.Set();
                        // Intentional test-only host pause. Never added to production input handling.
                        if(stallMs>0)Thread.Sleep(stallMs);
                        await sender;
                    }
                    await Task.Delay(250);
                    trial.queryStartQpc=Stopwatch.GetTimestamp();var value=Decode(await Deadline(view.CoreWebView2.ExecuteScriptAsync("takeTest()")));trial.queryEndQpc=Stopwatch.GetTimestamp();
                    trial.counterAfter=Convert.ToInt32(value["count"]);trial.events=((System.Collections.IEnumerable)value["events"]).Cast<object>().ToArray();
                    var rows=trial.events.Cast<Dictionary<string,object>>().ToArray();var pd=rows.Where(r=>(string)r["kind"]=="pointerdown").ToArray();var pu=rows.Where(r=>(string)r["kind"]=="pointerup").ToArray();
                    trial.clockUncertaintyMs=Ms(trial.queryEndQpc-trial.queryStartQpc)/2;
                    if(pd.Length==1){double offset=Ms(trial.queryStartQpc)+(Ms(trial.queryEndQpc-trial.queryStartQpc)/2)-Convert.ToDouble(value["now"]);trial.domDownDelayEstimateMs=Convert.ToDouble(pd[0]["observedMs"])+offset-Ms(trial.downCallQpc);}
                    if(pd.Length==1&&pu.Length==1)trial.domHoldMs=Convert.ToDouble(pu[0]["eventTime"])-Convert.ToDouble(pd[0]["eventTime"]);
                    trial.foregroundAfter=GetForegroundWindow()==Handle;Pt after;trial.cursorMoved=!GetCursorPos(out after)||after.x!=targetPoint.x||after.y!=targetPoint.y;
                    trial.success=trial.counterAfter==previous+1&&Convert.ToInt32(value["dropped"])==0&&rows.Length==5&&rows.Select(r=>(string)r["kind"]).SequenceEqual(new[]{"pointerdown","mousedown","pointerup","mouseup","click"})&&rows.All(r=>(string)r["target"]=="test"&&Convert.ToBoolean(r["trusted"]))&&(mode!="sendinput"||(trial.foregroundAfter&&!trial.cursorMoved));
                    previous=trial.counterAfter;
                    if(!trial.success)throw new InvalidOperationException("Expected one down/up/click sequence and exactly one callback; trial failed and no recovery counted");
                }catch(Exception e){trial.error=e.GetType().Name+": "+e.Message;throw;}
                finally{Drain();AxTraceStatus(out beforeStop);Save();}
                if((i+1)%30==0)SampleMemory("after_"+(i+1));
                double elapsed=Ms(Stopwatch.GetTimestamp()-trial.downCallQpc);if(elapsed<1000)await Task.Delay((int)Math.Ceiling(1000-elapsed));
            }
            SampleMemory("after");complete=true;resultCode=0;
        }catch(Exception e){error=e.GetType().Name+": "+e.Message;}
        finally{
            if(traceStarted){Drain();AxTraceStatus(out beforeStop);AxTraceStop();Drain();AxTraceStatus(out afterStop);traceStarted=false;}
            if(afterStop.hooks!=0||afterStop.active!=0||afterStop.count!=0){error=(error??"")+"; native cleanup incomplete";resultCode=1;}
            if((nativeStartResult==0&&beforeStop.active==0)||beforeStop.threadLimit!=0||nativeTargetErrors!=0||nativeDrainErrors!=0||beforeStop.failures!=0||beforeStop.overflow!=0||beforeStop.contention!=0||nativeRowsOmitted!=0||afterStop.cleanupFailures!=0){error=(error??"")+"; native observation incomplete";resultCode=1;}
            try{Save();}finally{
                Pt current;
                if(cursorPositioned&&GetForegroundWindow()==Handle&&GetCursorPos(out current)&&current.x==targetPoint.x&&current.y==targetPoint.y)SetCursorPos(originalCursor.x,originalCursor.y);
                finishing=true;view.Dispose();Close();
            }
        }
    }
}
