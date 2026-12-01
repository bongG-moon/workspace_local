// Actual product DesktopWindow input harness. Production host source compiles unchanged.
// Test entry suppresses parent stdin control reader; notification/tray E2E is excluded.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed class ProductShortClickNative {
    [StructLayout(LayoutKind.Sequential)] struct Pt { public int x,y; }
    [StructLayout(LayoutKind.Sequential)] struct Rect { public int left,top,right,bottom; }
    [StructLayout(LayoutKind.Sequential)] struct Mouse { public int x,y; public uint data,flags,time; public UIntPtr extra; }
    [StructLayout(LayoutKind.Sequential)] struct Keyboard { public ushort vk,scan; public uint flags,time; public UIntPtr extra; }
    [StructLayout(LayoutKind.Explicit)] struct InputData { [FieldOffset(0)] public Mouse mouse; [FieldOffset(0)] public Keyboard keyboard; }
    [StructLayout(LayoutKind.Sequential)] struct Input { public uint type; public InputData data; }
    [StructLayout(LayoutKind.Sequential)] struct Row {
        public long qpc,costTicks; public ulong hwnd,foreground,focus,capture;
        public uint pid,tid,layer,message,messageTime,flags; public int x,y,leftDown; public uint reserved;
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
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr hwnd,uint flags);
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
        public int index,requestedHoldMs;
        public string kind,target,error;
        public long downCallQpc,downReturnedQpc,upCallQpc,upReturnedQpc,queryStartQpc,queryEndQpc;
        public double actualCallHoldMs,downCallDurationMs,clockUncertaintyMs;
        public double? domHoldMs,domDownDelayEstimateMs;
        public bool success,foregroundBefore,foregroundAfter,cursorMoved,functionOnce;
        public object observed,coordinate;
        public object[] events;
        public object[] nativeQueueEvidence;
    }
    readonly string output;
    readonly DesktopWindow form;
    WebView2 view;
    readonly int perInterval;
    readonly int[] holdIntervals;
    readonly string[] ids;
    readonly bool adminApiBridge;
    readonly bool hostInputProcessingRequested;
    bool hostInputProcessingApplied;
    readonly bool regressionChecksRequested;
    readonly List<Dictionary<string,object>> regressionChecks=new List<Dictionary<string,object>>();
    readonly List<object> setupInputs=new List<object>();
    readonly JavaScriptSerializer json=new JavaScriptSerializer {MaxJsonLength=32*1024*1024};
    readonly List<Trial> trials=new List<Trial>();
    readonly List<Row> nativeRows=new List<Row>();
    readonly List<object> windows=new List<object>(),memory=new List<object>(),nativeTargets=new List<object>();
    readonly HashSet<uint> registeredThreads=new HashSet<uint>();
    readonly HashSet<int> ownedPids=new HashSet<int>();
    readonly Row[] drainBuffer=new Row[4096];
    static readonly BindingFlags Private=BindingFlags.Instance|BindingFlags.NonPublic;
    string runtime,error;
    int nativeRowsOmitted,nativeStartResult=-1,nativeTargetErrors,nativeDrainErrors,resultCode=1;
    bool traceStarted,complete,cursorPositioned,finishing;
    volatile bool cancelled;
    TraceStatus beforeStop,afterStop;
    Pt targetPoint,originalCursor;
    object lastGeometry,geometryFailure;
    IntPtr postedTarget;
    IntPtr Handle {get{return form.Handle;}}
    [STAThread] static int Main() {
        string output=AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
        try {
            var path=Path.Combine(output,"product-run.json");var info=new FileInfo(path);
            if(!info.Exists||info.Length>8192)return 2;
            var j=new JavaScriptSerializer{MaxJsonLength=8192};var config=j.Deserialize<Dictionary<string,object>>(File.ReadAllText(path));
            if(!String.Equals(Path.GetFullPath((string)config["output"]).TrimEnd(Path.DirectorySeparatorChar),output,StringComparison.OrdinalIgnoreCase))return 2;
            Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
            using(var window=new DesktopWindow(new Dictionary<string,object>{{"url",config["url"]},{"profile",config["profile"]},{"theme","dark"},{"background",false},{"adminApiBridge",config["adminApiBridge"]},{"hostInputProcessing",config.ContainsKey("hostInputProcessing")&&Convert.ToBoolean(config["hostInputProcessing"])}})) {
                typeof(DesktopWindow).GetField("controlReaderStarted",Private).SetValue(window,true);
                var driver=new ProductShortClickNative(output,window,config);
                Application.Run(window);return driver.resultCode;
            }
        }catch(Exception e){File.WriteAllText(Path.Combine(output,"startup-error.txt"),e.ToString());return 2;}
    }
    ProductShortClickNative(string path,DesktopWindow window,Dictionary<string,object> config) {
        output=path;form=window;perInterval=Convert.ToInt32(config["perInterval"]);
        holdIntervals=config.ContainsKey("holdMs")?((System.Collections.IEnumerable)config["holdMs"]).Cast<object>().Select(Convert.ToInt32).ToArray():new[]{20,30,40,50,60,70,80};
        if(perInterval<1||perInterval>20||holdIntervals.Length==0||holdIntervals.Distinct().Count()!=holdIntervals.Length||holdIntervals.Any(n=>!new[]{10,15,20,30,40,50,60,70,80}.Contains(n))||perInterval*holdIntervals.Length*5>150)throw new InvalidDataException("Distinct 10/15/20..80ms intervals, 1..20 rounds, maximum 150 clicks");
        ids=((System.Collections.IEnumerable)config["ids"]).Cast<object>().Select(Convert.ToString).ToArray();
        if(ids.Length!=3)throw new InvalidDataException("Three isolated sessions required");
        adminApiBridge=Convert.ToBoolean(config["adminApiBridge"]);
        hostInputProcessingRequested=config.ContainsKey("hostInputProcessing")&&Convert.ToBoolean(config["hostInputProcessing"]);
        regressionChecksRequested=config.ContainsKey("regressionChecks")&&Convert.ToBoolean(config["regressionChecks"]);
        if(IntPtr.Size!=8||Marshal.SizeOf(typeof(Input))!=40)throw new InvalidOperationException("Unexpected Windows INPUT ABI");
        form.Text="AX Workspace - isolated native input test";
        form.FormClosing+=delegate(object s,FormClosingEventArgs e){if(!finishing){cancelled=true;e.Cancel=true;}};
        form.Shown+=async delegate{await Run();};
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
        if(cancelled||File.Exists(Path.Combine(output,"cancel.signal")))throw new OperationCanceledException("Test window closed; no further down sent");
        if(GetForegroundWindow()!=Handle)throw new InvalidOperationException("Foreground changed; no further down sent");
        Pt cursor;if(!GetCursorPos(out cursor)||cursor.x!=targetPoint.x||cursor.y!=targetPoint.y)throw new InvalidOperationException("Pointer moved; no further down sent");
        IntPtr at=WindowFromPoint(cursor);if(at!=Handle&&!IsChild(Handle,at)){
            geometryFailure=new{qpc=Stopwatch.GetTimestamp(),expected=WindowInfo(Handle),foreground=WindowInfo(GetForegroundWindow()),cursor=cursor,targetScreen=targetPoint,actualHit=WindowInfo(at),actualRoot=WindowInfo(GetAncestor(at,2)),mapping=lastGeometry};
            File.WriteAllText(Path.Combine(output,"geometry-failure.json"),json.Serialize(geometryFailure),new UTF8Encoding(false));
            throw new InvalidOperationException("Pointer is outside the owned window; no input sent");
        }
        if((GetAsyncKeyState(1)&0x8000)!=0)throw new InvalidOperationException("Left button already held; no input sent");
    }
    object WindowInfo(IntPtr hwnd) {
        uint pid;uint tid=GetWindowThreadProcessId(hwnd,out pid);Rect rect;GetWindowRect(hwnd,out rect);
        var name=new StringBuilder(256);GetClassName(hwnd,name,name.Capacity);
        return new{hwnd=hwnd.ToInt64(),pid=pid,tid=tid,className=name.ToString(),rect=rect,isExpectedRoot=hwnd==Handle,isChildOfExpectedRoot=IsChild(Handle,hwnd)};
    }
    void Send(bool down) {
        var input=new Input{type=0,data=new InputData{mouse=new Mouse{flags=down?2u:4u,extra=new UIntPtr(0x41585054u)}}};
        if(SendInput(1,new[]{input},Marshal.SizeOf(typeof(Input)))!=1)throw new Win32Exception(Marshal.GetLastWin32Error(),"SendInput failed");
    }
    void EnsureKeyboardContext() {
        if(cancelled||File.Exists(Path.Combine(output,"cancel.signal"))||GetForegroundWindow()!=Handle)throw new OperationCanceledException("Owned keyboard context changed; no further key down");
    }
    void CheckModifiersReleased() {
        EnsureKeyboardContext();foreach(int key in new[]{16,17,18,91,92})if((GetAsyncKeyState(key)&0x8000)!=0)throw new InvalidOperationException("Modifier already held; no keyboard input sent");
    }
    void SendKeyPacket(ushort code,bool unicode,bool down) {
        uint flags=(unicode?4u:0u)|(down?0u:2u)|(!unicode&&code==37?1u:0u);
        var input=new Input{type=1,data=new InputData{keyboard=new Keyboard{vk=unicode?(ushort)0:code,scan=unicode?code:(ushort)0,flags=flags,extra=new UIntPtr(0x41585054u)}}};
        if(SendInput(1,new[]{input},Marshal.SizeOf(typeof(Input)))!=1)throw new Win32Exception(Marshal.GetLastWin32Error(),"Keyboard SendInput failed");
    }
    void PulseKey(ushort code,bool unicode=false) {
        EnsureKeyboardContext();bool held=false;
        try{SendKeyPacket(code,unicode,true);held=true;WaitUntil(Stopwatch.GetTimestamp(),25);}
        finally{if(held)SendKeyPacket(code,unicode,false);}
    }
    void CheckHeldPointer() {
        EnsureKeyboardContext();Pt at;
        if(!GetCursorPos(out at)||at.x!=targetPoint.x||at.y!=targetPoint.y)throw new InvalidOperationException("Pointer moved during owned drag");
        IntPtr hit=WindowFromPoint(at);if(hit!=Handle&&!IsChild(Handle,hit))throw new InvalidOperationException("Owned drag pointer left the test window");
        if((GetAsyncKeyState(1)&0x8000)==0)throw new InvalidOperationException("Owned drag hold ended unexpectedly");
    }
    async Task<Dictionary<string,object>> PlaceRegressionTarget(string selector) {
        EnsureKeyboardContext();Pt prior;if(!GetCursorPos(out prior))throw new InvalidOperationException("Cannot read cursor");
        if(cursorPositioned&&(prior.x!=targetPoint.x||prior.y!=targetPoint.y))throw new InvalidOperationException("Pointer moved before regression target preparation");
        await Js("productClickAudit.prepare("+Quote(selector)+")");await Task.Delay(150);
        var c=Decode(await Js("productClickAudit.point("+Quote(selector)+")"));
        EnsureKeyboardContext();Pt after;if(!GetCursorPos(out after)||after.x!=prior.x||after.y!=prior.y)throw new InvalidOperationException("Pointer moved during regression target query");
        double sx=view.ClientSize.Width/Convert.ToDouble(c["width"]),sy=view.ClientSize.Height/Convert.ToDouble(c["height"]);
        Point p=view.PointToScreen(new Point((int)Math.Round(Convert.ToDouble(c["x"])*sx),(int)Math.Round(Convert.ToDouble(c["y"])*sy)));
        targetPoint=new Pt{x=p.X,y=p.Y};if(!SetCursorPos(p.X,p.Y))throw new Win32Exception(Marshal.GetLastWin32Error(),"Cannot position regression target");
        cursorPositioned=true;VerifyTarget();return c;
    }
    void FinishRegression(string name,Dictionary<string,object> observed,bool passed,object details) {
        var audit=(Dictionary<string,object>)observed["audit"];
        passed=passed&&Convert.ToInt32(audit["dropped"])==0&&Rows(audit["events"]).All(e=>Convert.ToBoolean(e["trusted"]));
        regressionChecks.Add(new Dictionary<string,object>{{"name",name},{"passed",passed},{"observed",observed},{"details",details}});
        Drain();AxTraceStatus(out beforeStop);Save();
        if(!passed)throw new InvalidOperationException("Native regression failed: "+name+"; no recovery counted");
    }
    bool PromptFocusObserved(Dictionary<string,object> observed) {
        var state=(Dictionary<string,object>)observed["state"];var audit=(Dictionary<string,object>)observed["audit"];var events=Rows(audit["events"]);
        return Convert.ToBoolean(state["documentFocused"])&&Convert.ToString(state["focusedId"])=="prompt"&&Convert.ToInt32(audit["dropped"])==0&&new[]{"pointerdown","pointerup","click"}.All(kind=>events.Count(e=>Convert.ToString(e["kind"])==kind&&Convert.ToString(e["target"])=="prompt")==1)&&events.All(e=>Convert.ToBoolean(e["trusted"]));
    }
    async Task RunRegressions() {
        CheckModifiersReleased();
        // A JavaScript focus call alone does not establish Win32 child focus.
        // This real pointer setup is logged separately from measured clicks.
        var focusCoordinate=await PlaceRegressionTarget("#prompt");await Js("productClickAudit.regressionStart('keyboard_focus_setup')");
        var focusInput=new Trial{index=0,kind="keyboard_focus_setup",target="prompt",requestedHoldMs=20};
        long foregroundBeforeFocus=GetForegroundWindow().ToInt64();Pt cursorBeforeFocus;if(!GetCursorPos(out cursorBeforeFocus))throw new InvalidOperationException("Cannot read cursor before prompt focus setup");
        await Task.Run(()=>SendTrial(focusInput));
        // Extend observation only. Never resend this setup input or increase its hold.
        const int focusObservationWindowMs=1000;await Task.Delay(focusObservationWindowMs);
        focusInput.queryStartQpc=Stopwatch.GetTimestamp();var focusObserved=Decode(await Js("productClickAudit.regressionTake()"));focusInput.queryEndQpc=Stopwatch.GetTimestamp();
        long foregroundAfterFocus=GetForegroundWindow().ToInt64();Pt cursorAfterFocus;bool cursorReadAfterFocus=GetCursorPos(out cursorAfterFocus);
        bool cursorMovedDuringFocus=!cursorReadAfterFocus||cursorBeforeFocus.x!=cursorAfterFocus.x||cursorBeforeFocus.y!=cursorAfterFocus.y;
        bool focusReady=PromptFocusObserved(focusObserved)&&foregroundBeforeFocus==Handle.ToInt64()&&foregroundAfterFocus==Handle.ToInt64()&&!cursorMovedDuringFocus;
        setupInputs.Add(new{kind="keyboard_focus_setup",passed=focusReady,
            input=new{focusInput.requestedHoldMs,focusInput.downCallQpc,focusInput.downReturnedQpc,focusInput.upCallQpc,focusInput.upReturnedQpc,focusInput.actualCallHoldMs,focusInput.downCallDurationMs},
            observation=new{requestedWindowAfterReleaseMs=focusObservationWindowMs,observedAfterReleaseMs=Ms(focusInput.queryEndQpc-focusInput.upReturnedQpc),focusInput.queryStartQpc,focusInput.queryEndQpc,clockUncertaintyMs=Ms(focusInput.queryEndQpc-focusInput.queryStartQpc)/2},
            context=new{expectedForeground=Handle.ToInt64(),foregroundBefore=foregroundBeforeFocus,foregroundAfter=foregroundAfterFocus,cursorBefore=cursorBeforeFocus,cursorAfter=cursorAfterFocus,cursorReadAfter=cursorReadAfterFocus,cursorMoved=cursorMovedDuringFocus,coordinate=focusCoordinate},
            observed=focusObserved,countedAsMeasuredClick=false});
        if(!focusReady)throw new InvalidOperationException("Native prompt focus setup failed; keyboard test not started");
        if(await Js("productClickAudit.prepareTyping()")!="true")throw new InvalidOperationException("Prompt focus setup failed");
        await Js("productClickAudit.regressionStart('keyboard_ascii_tab')");
        await Task.Run(()=>{foreach(char ch in "ax20")PulseKey(ch,true);PulseKey(37);PulseKey(8);});
        await Task.Delay(100);var typed=Decode(await Js("productClickAudit.regressionPeek()"));
        await Task.Run(()=>PulseKey(9));await Task.Delay(100);var tabbed=Decode(await Js("productClickAudit.regressionPeek()"));
        await Task.Run(()=>{EnsureKeyboardContext();bool held=false;try{SendKeyPacket(16,false,true);held=true;PulseKey(9);}finally{if(held)SendKeyPacket(16,false,false);}});
        await Task.Delay(100);var typing=Decode(await Js("productClickAudit.regressionTake()"));
        var typingState=(Dictionary<string,object>)typing["state"];var typingEvents=Rows(((Dictionary<string,object>)typing["audit"])["events"]);
        bool typedOk=Convert.ToBoolean(typed["promptExpected"])&&Convert.ToBoolean(typingState["promptExpected"])&&Convert.ToString(tabbed["focusedId"])!="prompt"&&Convert.ToString(typingState["focusedId"])=="prompt"&&typingEvents.Count(e=>Convert.ToString(e["kind"])=="input")>=5;
        FinishRegression("keyboard_ascii_tab",typing,typedOk,new{typedSnapshot=typed,tabSnapshot=tabbed,scope="Native Unicode packets for owned ASCII text, ArrowLeft/Backspace, Tab/Shift+Tab. No Enter/send, IME or clipboard test."});
        await Js("productClickAudit.cleanupTyping()");
        CheckModifiersReleased();await Js("productClickAudit.prepareSettings()");await Js("productClickAudit.regressionStart('modal_escape')");
        await Task.Run(()=>PulseKey(27));await Task.Delay(150);
        var modal=Decode(await Js("productClickAudit.regressionTake()"));var modalState=(Dictionary<string,object>)modal["state"];var modalAudit=(Dictionary<string,object>)modal["audit"];var modalBefore=(Dictionary<string,object>)modalAudit["before"];var modalEvents=Rows(modalAudit["events"]);
        bool modalOk=Convert.ToBoolean(modalBefore["settings"])&&!Convert.ToBoolean(modalState["settings"])&&modalEvents.Count(e=>Convert.ToString(e["kind"])=="keydown"&&Convert.ToString(e["key"])=="Escape")==1&&modalEvents.Count(e=>Convert.ToString(e["kind"])=="keyup"&&Convert.ToString(e["key"])=="Escape")==1&&modalEvents.Count(e=>Convert.ToString(e["kind"])=="cancel")==1;
        FinishRegression("modal_escape",modal,modalOk,new{scope="Product settings setup, then native Escape cancel. Setup is not counted as input success."});
        CheckModifiersReleased();var coordinate=await PlaceRegressionTarget("#sessions [data-session-id='"+ids[0]+"'] .session-drag");
        var before=Decode(await Js("productClickAudit.regressionStart('drag_capture_cancel')"));
        Dictionary<string,object> started=null,moved=null,cancelledState=null;bool mouseHeld=false;
        try {
            VerifyTarget();await Task.Run(()=>Send(true));mouseHeld=true;await Task.Delay(100);
            started=Decode(await Js("productClickAudit.regressionPeek()"));
            if(!Convert.ToBoolean(started["drag"])||!Convert.ToBoolean(started["pointerCaptured"]))throw new InvalidOperationException("Product drag did not start/capture");
            double sx=view.ClientSize.Width/Convert.ToDouble(coordinate["width"]),sy=view.ClientSize.Height/Convert.ToDouble(coordinate["height"]);
            double x=Convert.ToDouble(coordinate["x"]),y=Convert.ToDouble(coordinate["y"]),dy=y>Convert.ToDouble(coordinate["height"])/2?-24:24;
            for(int step=1;step<=4;step++){
                CheckHeldPointer();Point p=view.PointToScreen(new Point((int)Math.Round((x+24*step/4.0)*sx),(int)Math.Round((y+dy*step/4.0)*sy)));
                if(!SetCursorPos(p.X,p.Y))throw new Win32Exception(Marshal.GetLastWin32Error(),"Cannot move owned drag pointer");targetPoint=new Pt{x=p.X,y=p.Y};CheckHeldPointer();await Task.Delay(40);
            }
            moved=Decode(await Js("productClickAudit.regressionPeek()"));
            if(!Convert.ToBoolean(moved["dragActive"]))throw new InvalidOperationException("Native pointer movement did not activate product drag");
            await Task.Run(()=>PulseKey(27));await Task.Delay(80);cancelledState=Decode(await Js("productClickAudit.regressionPeek()"));
        }finally{if(mouseHeld)Send(false);}
        await Task.Delay(150);var drag=Decode(await Js("productClickAudit.regressionTake()"));var dragState=(Dictionary<string,object>)drag["state"];var dragAudit=(Dictionary<string,object>)drag["audit"];var dragEvents=Rows(dragAudit["events"]);
        bool dragOk=!Convert.ToBoolean(cancelledState["drag"])&&!Convert.ToBoolean(dragState["drag"])&&!Convert.ToBoolean(dragState["pointerCaptured"])&&!Convert.ToBoolean(dragState["listHeld"])&&json.Serialize(before["order"])==json.Serialize(dragState["order"])&&Convert.ToString(before["active"])==Convert.ToString(dragState["active"])&&dragEvents.Count(e=>Convert.ToString(e["kind"])=="pointerdown")==1&&dragEvents.Count(e=>Convert.ToString(e["kind"])=="pointerup")==1&&dragEvents.Any(e=>Convert.ToString(e["kind"])=="gotpointercapture")&&dragEvents.Any(e=>Convert.ToString(e["kind"])=="lostpointercapture");
        FinishRegression("drag_capture_cancel",drag,dragOk,new{started=started,moved=moved,cancelled=cancelledState,scope="Native down/up, OS cursor movement inside owned product window, native Escape while held. Order and active task unchanged; no drop/drag replay."});
        SampleMemory("regressions_complete");
    }
    void SendTrial(Trial trial) {
        // No JavaScript query is awaited near the actual input boundary.
        WaitUntil(Stopwatch.GetTimestamp(),500);VerifyTarget();bool held=false;
        try{trial.downCallQpc=Stopwatch.GetTimestamp();Send(true);held=true;trial.downReturnedQpc=Stopwatch.GetTimestamp();trial.downCallDurationMs=Ms(trial.downReturnedQpc-trial.downCallQpc);WaitUntil(trial.downReturnedQpc,trial.requestedHoldMs);}
        finally{if(held){trial.upCallQpc=Stopwatch.GetTimestamp();Send(false);trial.upReturnedQpc=Stopwatch.GetTimestamp();}}
        trial.actualCallHoldMs=Ms(trial.upCallQpc-trial.downCallQpc);
    }
    async Task<string> Js(string expression){
        // ExecuteScriptAsync reports an uncaught page exception as JSON null.
        // Keep observer/preparation failures distinct from failed product clicks.
        string wrapped="(()=>{try{return {ok:true,value:("+expression+")};}catch(e){return {ok:false,error:String(e),stack:String(e.stack)}}})()";
        var value=Decode(await Deadline(view.CoreWebView2.ExecuteScriptAsync(wrapped)));
        if(value==null||!value.ContainsKey("ok"))throw new InvalidOperationException("Observer expression returned no envelope");
        if(!Convert.ToBoolean(value["ok"]))throw new InvalidOperationException("Observer/preparation failed: "+Convert.ToString(value["error"]));
        object result;return value.TryGetValue("value",out result)?json.Serialize(result):"null";
    }
    async Task Wait(Func<Task<bool>> check,string label,int attempts=100) {
        for(int i=0;i<attempts;i++){if(cancelled||File.Exists(Path.Combine(output,"cancel.signal")))throw new OperationCanceledException("Owned test cancelled");if(await check())return;await Task.Delay(100);}
        throw new TimeoutException(label);
    }
    Dictionary<string,object>[] Rows(object value){return ((System.Collections.IEnumerable)value).Cast<Dictionary<string,object>>().ToArray();}
    string Quote(string value){return json.Serialize(value);}
    async Task RunTrial(string kind,string target,string selector,string expectedId,int hold) {
        if(GetForegroundWindow()!=Handle)throw new InvalidOperationException("Foreground changed before target preparation");
        Pt prior;if(!GetCursorPos(out prior))throw new InvalidOperationException("Cannot read cursor");
        if(cursorPositioned&&(prior.x!=targetPoint.x||prior.y!=targetPoint.y))throw new InvalidOperationException("Pointer moved between tests; no further input sent");
        if(kind=="selection"){
            // Setup only: expose the next sidebar task at this monitor's DPI.
            // No DOM click and no input is counted until a fresh hit test passes.
            await Js("productClickAudit.prepare("+Quote(selector)+")");await Task.Delay(150);
        }
        var coordinate=Decode(await Js("productClickAudit.point("+Quote(selector)+")"));
        double sx=view.ClientSize.Width/Convert.ToDouble(coordinate["width"]),sy=view.ClientSize.Height/Convert.ToDouble(coordinate["height"]);
        var point=view.PointToScreen(new Point((int)Math.Round(Convert.ToDouble(coordinate["x"])*sx),(int)Math.Round(Convert.ToDouble(coordinate["y"])*sy)));
        if(cancelled||File.Exists(Path.Combine(output,"cancel.signal"))||GetForegroundWindow()!=Handle)throw new OperationCanceledException("Foreground/cancel changed during target query; cursor not moved");
        Pt rechecked;if(!GetCursorPos(out rechecked)||rechecked.x!=prior.x||rechecked.y!=prior.y)throw new OperationCanceledException("Pointer moved during target query; cursor not moved");
        targetPoint=new Pt{x=point.X,y=point.Y};
        lastGeometry=new{kind=kind,target=target,selector=selector,css=coordinate,scaleX=sx,scaleY=sy,targetScreen=targetPoint,
            viewClientWidth=view.ClientSize.Width,viewClientHeight=view.ClientSize.Height,view=WindowInfo(view.Handle),form=WindowInfo(Handle),foreground=WindowInfo(GetForegroundWindow()),cursorBefore=prior};
        File.WriteAllText(Path.Combine(output,"target-geometry.json"),json.Serialize(lastGeometry),new UTF8Encoding(false));
        if(!SetCursorPos(point.X,point.Y))throw new Win32Exception(Marshal.GetLastWin32Error(),"Cannot position owned target");
        cursorPositioned=true;VerifyTarget();
        var trial=new Trial{index=trials.Count+1,kind=kind,target=target,requestedHoldMs=hold,foregroundBefore=true,coordinate=new{css=coordinate,scaleX=sx,scaleY=sy,screen=targetPoint}};
        await Js("productClickAudit.arm("+json.Serialize(new{kind=kind,target=target,expectedId=expectedId,index=trial.index})+")");
        trials.Add(trial);
        try {
            await Task.Run(()=>SendTrial(trial));
            await Task.Delay(250);
            await Wait(async delegate {
                var s=Decode(await Js("productClickAudit.peek().state"));
                if(kind=="selection")return Convert.ToString(s["active"])==expectedId&&!Convert.ToBoolean(s["pending"]);
                if(kind=="new_task")return Convert.ToBoolean(s["folder"]);
                if(kind=="folder_cancel")return !Convert.ToBoolean(s["folder"]);
                return Convert.ToBoolean(s["settings"])==(kind=="settings_open");
            },"Expected product outcome",25);
        }catch(Exception e){trial.error=e.GetType().Name+": "+e.Message;}
        trial.queryStartQpc=Stopwatch.GetTimestamp();var observed=Decode(await Js("productClickAudit.take()"));trial.queryEndQpc=Stopwatch.GetTimestamp();
        trial.observed=observed;var audit=(Dictionary<string,object>)observed["audit"];var state=(Dictionary<string,object>)observed["state"];
        var rows=Rows(audit["events"]);trial.events=rows.Cast<object>().ToArray();
        var pd=rows.Where(r=>(string)r["kind"]=="pointerdown").ToArray();var pu=rows.Where(r=>(string)r["kind"]=="pointerup").ToArray();
        trial.clockUncertaintyMs=Ms(trial.queryEndQpc-trial.queryStartQpc)/2;
        if(pd.Length==1){double offset=Ms(trial.queryStartQpc)+trial.clockUncertaintyMs-Convert.ToDouble(observed["now"]);trial.domDownDelayEstimateMs=Convert.ToDouble(pd[0]["observedMs"])+offset-Ms(trial.downCallQpc);}
        if(pd.Length==1&&pu.Length==1)trial.domHoldMs=Convert.ToDouble(pu[0]["eventTime"])-Convert.ToDouble(pd[0]["eventTime"]);
        var transitions=Rows(audit["transitions"]);var reads=Rows(audit["sessionReads"]);
        bool sameTask=Convert.ToString(state["active"])==expectedId&&!Convert.ToBoolean(state["pending"]);
        if(kind=="selection")trial.functionOnce=sameTask&&reads.Count(r=>Convert.ToString(r["id"])==expectedId)==1;
        else {string name=kind.StartsWith("settings")?"settings":"folder";bool open=kind=="new_task"||kind=="settings_open";trial.functionOnce=sameTask&&Convert.ToBoolean(state[name])==open&&transitions.Count(r=>Convert.ToString(r["name"])==name&&Convert.ToBoolean(r["open"])==open)==1;}
        trial.foregroundAfter=GetForegroundWindow()==Handle;Pt after;trial.cursorMoved=!GetCursorPos(out after)||after.x!=targetPoint.x||after.y!=targetPoint.y;
        bool exact=rows.Length==5&&rows.Select(r=>(string)r["kind"]).SequenceEqual(new[]{"pointerdown","mousedown","pointerup","mouseup","click"})&&rows.All(r=>Convert.ToString(r["target"])==target&&Convert.ToBoolean(r["trusted"]));
        trial.success=trial.error==null&&exact&&trial.functionOnce&&Convert.ToInt32(audit["dropped"])==0&&!Convert.ToBoolean(state["drag"])&&!Convert.ToBoolean(state["listHeld"])&&trial.foregroundAfter&&!trial.cursorMoved;
        Drain();
        trial.nativeQueueEvidence=nativeRows.Where(r=>r.layer==2&&r.qpc>=trial.downCallQpc&&r.qpc<=trial.queryEndQpc&&(r.message==0x0201||r.message==0x0202))
            .GroupBy(r=>new{r.hwnd,r.pid,r.tid}).Select(g=>{
                var downs=g.Where(r=>r.message==0x0201).ToArray();var ups=g.Where(r=>r.message==0x0202).ToArray();
                bool paired=downs.Length==1&&ups.Length==1&&ups[0].qpc>=downs[0].qpc;
                uint interval=paired?unchecked(ups[0].messageTime-downs[0].messageTime):0;
                return (object)new{g.Key.hwnd,g.Key.pid,g.Key.tid,downCount=downs.Length,upCount=ups.Length,
                    association=paired?"single_same_window_pair_inside_trial_bracket_candidate":"unpaired_or_ambiguous",
                    queuedMessageIntervalMs=paired&&interval<120000?(double?)interval:null,
                    callbackIntervalMs=paired?(double?)Ms(ups[0].qpc-downs[0].qpc):null,
                    rows=g.ToArray(),meaning="Queue message timestamps and observer callbacks are not physical device timing."};
            }).ToArray();
        AxTraceStatus(out beforeStop);Save();
        if(!trial.success)throw new InvalidOperationException("Native input/function assertion failed at "+kind+" trial "+trial.index+"; no recovery counted");
        double gap=1000-Ms(Stopwatch.GetTimestamp()-trial.downCallQpc);if(gap>0)await Task.Delay((int)Math.Ceiling(gap));
    }
    void Save() {
        bool traceComplete=nativeStartResult==0&&beforeStop.active!=0&&beforeStop.threadLimit==0&&nativeTargetErrors==0&&nativeDrainErrors==0&&beforeStop.failures==0&&beforeStop.overflow==0&&beforeStop.contention==0&&nativeRowsOmitted==0&&afterStop.cleanupFailures==0&&afterStop.active==0&&afterStop.hooks==0&&afterStop.count==0;
        bool regressionsPassed=!regressionChecksRequested||(regressionChecks.Count==3&&regressionChecks.All(r=>Convert.ToBoolean(r["passed"])));
        var report=new{format=1,complete=complete,passed=complete&&error==null&&trials.Count==perInterval*holdIntervals.Length*5&&trials.All(t=>t.success)&&traceComplete&&regressionsPassed,error=error,
            scope="Actual DesktopWindow compiled without test rewriting, actual LocalApp HTML/API and isolated demo state. Native SendInput. Synthetic server stream, not Claude, physical hardware, parent/tray/notification E2E.",
            runtime=runtime,sdk=typeof(CoreWebView2).Assembly.GetName().Version.ToString(),qpcFrequency=Stopwatch.Frequency,adminApiBridge=adminApiBridge,
            hostInputProcessingRequested=hostInputProcessingRequested,hostInputProcessingApplied=hostInputProcessingApplied,osVersion=Environment.OSVersion.Version.ToString(),
            regressionChecksRequested=regressionChecksRequested,regressionChecks=regressionChecks,regressionsPassed=regressionsPassed,
            setupInputs=setupInputs,
            lowLevelObserverEnabled=false,lowLevelObserverNote="Disabled to avoid UI-thread low-level hook blocking SendInput. Native queue/window hooks and call QPC are separately observed.",
            holdTiming="Requested hold timer starts after SendInput down returns. Call bracket includes down call time; DOM event interval and native queue times are separate measurements, not physical device timing.",
            inputGuard="Explicit ARM file plus own foreground, own hit window and stationary cursor. Abort first failure. Setup JS is never counted as input success.",
            memoryAssessment="Samples only, no leak verdict. Host samples include bounded retained diagnostic rows/trials and serializer allocations. WebView process samples are separate. Synthetic stream overlap must be read from conversationMutationTimes, not server delta counts.",
            lastGeometry=lastGeometry,geometryFailure=geometryFailure,
            requestedIntervals=holdIntervals,planned=perInterval*holdIntervals.Length*5,attempted=trials.Count,successful=trials.Count(t=>t.success),trials=trials,
            nativeCallbackCoverage=nativeRows.GroupBy(r=>new{r.pid,r.tid,r.hwnd,r.layer,r.message}).Select(g=>new{g.Key.pid,g.Key.tid,g.Key.hwnd,g.Key.layer,g.Key.message,count=g.Count()}).ToArray(),
            nativeTraceComplete=traceComplete,nativeRows=nativeRows,nativeRowsOmitted=nativeRowsOmitted,nativeStartError=nativeStartResult,nativeTargets=nativeTargets,nativeTargetErrors=nativeTargetErrors,nativeDrainErrors=nativeDrainErrors,nativeBeforeStop=beforeStop,nativeAfterStop=afterStop,windows=windows,memory=memory,ownedProcessIds=ownedPids.ToArray()};
        File.WriteAllText(Path.Combine(output,"product-click-result.json"),json.Serialize(report),new UTF8Encoding(false));
    }
    async Task Run() {
        try {
            await Wait(async delegate {
                view=(WebView2)typeof(DesktopWindow).GetField("view",Private).GetValue(form);
                if(view==null||view.CoreWebView2==null)return false;
                return await Js("Boolean(typeof selectSession==='function'&&typeof boot!=='undefined'&&boot&&document.getElementById('settings-open')&&sessions?.length===3)")=="true";
            },"Actual product page boot",200);
            runtime=view.CoreWebView2.Environment.BrowserVersionString;
            var appliedField=typeof(DesktopWindow).GetField("hostInputProcessingApplied",Private);
            if(appliedField==null)throw new InvalidOperationException("Product host does not expose applied input compatibility state");
            hostInputProcessingApplied=Convert.ToBoolean(appliedField.GetValue(form));
            if(hostInputProcessingApplied!=hostInputProcessingRequested)throw new InvalidOperationException("Requested/applied host input processing mismatch; no input sent");
            await Js(File.ReadAllText(Path.Combine(output,"product-short-click-native.js")));
            await Js("productClickAudit.setup("+Quote(ids[0])+")");
            await Wait(async delegate {var s=Decode(await Js("productClickAudit.setupState()"));if(s["error"]!=null)throw new InvalidOperationException(Convert.ToString(s["error"]));return Convert.ToBoolean(s["done"]);},"Initial isolated task selection");
            form.Show();ShowWindow(Handle,4);
            File.WriteAllText(Path.Combine(output,"ready.json"),json.Serialize(new{pid=Process.GetCurrentProcess().Id,hwnd=Handle.ToInt64(),title=form.Text,startSignal=Path.Combine(output,"start.signal"),waitSeconds=180,planned=perInterval*holdIntervals.Length*5}));
            await Wait(()=>Task.FromResult(File.Exists(Path.Combine(output,"start.signal"))&&GetForegroundWindow()==Handle),"ARM or owned foreground missing; no input sent",1800);
            if(!GetCursorPos(out originalCursor))throw new Win32Exception(Marshal.GetLastWin32Error(),"Cannot read cursor");
            nativeStartResult=AxTraceStart(Handle,300000,0);traceStarted=nativeStartResult==0;
            if(!traceStarted)throw new Win32Exception(nativeStartResult,"Native observation unavailable");
            Discover();AxTraceStatus(out beforeStop);
            if(beforeStop.active==0||beforeStop.hooks==0||beforeStop.failures!=0||beforeStop.threadLimit!=0)throw new InvalidOperationException("Native observer incomplete");
            SampleMemory("before");
            if(regressionChecksRequested)await RunRegressions();
            int pair=0;
            for(int round=0;round<perInterval;round++){
              foreach(int hold in holdIntervals) {
                string id=ids[(++pair)%2];
                await RunTrial("selection",id,"#sessions [data-session-id='"+id+"'] .session-title-button",id,hold);
                await RunTrial("new_task","new-chat","#new-chat",id,hold);
                await RunTrial("folder_cancel","folder-cancel","#folder-dialog button[value='cancel']",id,hold);
                await RunTrial("settings_open","settings-open","#settings-open",id,hold);
                await RunTrial("settings_close","settings-close","#settings-close",id,hold);
              }
              SampleMemory("round_"+(round+1));
            }
            await Task.Delay(1000);SampleMemory("after_settled");complete=true;resultCode=0;
        }catch(Exception e){error=e.GetType().Name+": "+e.Message;}
        finally {
            if(traceStarted){Drain();AxTraceStatus(out beforeStop);AxTraceStop();Drain();AxTraceStatus(out afterStop);traceStarted=false;}
            if(afterStop.hooks!=0||afterStop.active!=0||afterStop.count!=0||beforeStop.threadLimit!=0||nativeTargetErrors!=0||nativeDrainErrors!=0||beforeStop.failures!=0||beforeStop.overflow!=0||beforeStop.contention!=0||nativeRowsOmitted!=0||afterStop.cleanupFailures!=0){error=(error??"")+"; native observation/cleanup incomplete";resultCode=1;}
            try{Save();}finally{
                Pt current;if(cursorPositioned&&GetForegroundWindow()==Handle&&GetCursorPos(out current)&&current.x==targetPoint.x&&current.y==targetPoint.y)SetCursorPos(originalCursor.x,originalCursor.y);
                finishing=true;typeof(DesktopWindow).GetField("exiting",Private).SetValue(form,true);form.Close();
            }
        }
    }
}
