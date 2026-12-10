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
    [DllImport("AxClickTrace.dll",CallingConvention=CallingConvention.Cdecl)] static extern int AxTraceStartKeys(IntPtr root,uint duration,int lowLevel,int keyBoundary);
    [DllImport("AxClickTrace.dll",CallingConvention=CallingConvention.Cdecl)] static extern int AxTraceAddWindow(IntPtr hwnd);
    [DllImport("AxClickTrace.dll",CallingConvention=CallingConvention.Cdecl)] static extern int AxTraceDrain([Out] Row[] rows,int capacity);
    [DllImport("AxClickTrace.dll",CallingConvention=CallingConvention.Cdecl)] static extern void AxTraceStatus(out TraceStatus state);
    [DllImport("AxClickTrace.dll",CallingConvention=CallingConvention.Cdecl)] static extern void AxTraceStop();
    sealed class Trial {
        public int index,requestedHoldMs,regressionRound;
        public string kind,target,error,phase,classification;
        public long downCallQpc,downReturnedQpc,upCallQpc,upReturnedQpc,queryStartQpc,queryEndQpc;
        public double actualCallHoldMs,downCallDurationMs,clockUncertaintyMs;
        public double? domHoldMs,domDownDelayEstimateMs;
        public bool success,foregroundBefore,foregroundAfter,cursorMoved,functionOnce,targetMoved,inputCallPairCompleted;
        public object observed,coordinate;
        public object[] events;
        public object[] nativeQueueEvidence;
    }
    readonly string output;
    readonly DesktopWindow form;
    WebView2 view;
    readonly int perInterval;
    readonly int[] holdIntervals;
    readonly int clickGapMs;
    readonly int? shuffleSeed;
    readonly string[] ids;
    readonly bool adminApiBridge;
    readonly bool hostInputProcessingRequested;
    readonly string browserExecutableFolder,requestedProfile;
    string runtimeProbeStatus,browserExecutableName;
    bool? runtimeFolderMatches,profileMatches;
    bool hostInputProcessingApplied;
    readonly bool regressionChecksRequested;
    readonly int regressionRepeats;
    int regressionRound;
    readonly List<Dictionary<string,object>> postGestureKeyChecks=new List<Dictionary<string,object>>();
    readonly string keyboardTransitionKey;
    readonly object keyboardTransitionFixture;
    readonly List<object> keyboardTransitionStages=new List<object>();
    object keyboardTransitionInput;
    string keyboardTransitionValidity="not_run";
    readonly bool internalDragChecksRequested,conversationDragChecksRequested,nativeTraceEnabled;
    readonly bool nativeDropBridgeProbe,cancelDragProbe,customDragFirst,repeatCustomAfterCancel,acceptInternalNoopDrop,externalDropDisabledOnly,reregisterDropAfterCancelProbe;
    bool externalDropBeforeProbe,baseAllowDropBeforeProbe;
    int PlannedClicks { get { return perInterval*holdIntervals.Length*(keyboardTransitionKey!=null?2:5)+regressionRepeats*((internalDragChecksRequested?20:0)+(conversationDragChecksRequested?16:0)+(repeatCustomAfterCancel?4:0)+(reregisterDropAfterCancelProbe?4:0)); } }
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
            ValidateRuntimeEnvironment(config);
            ParseKeyboardTransitionKey(config);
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
        keyboardTransitionKey=ParseKeyboardTransitionKey(config);
        keyboardTransitionFixture=config.ContainsKey("keyboardTransitionFixture")?config["keyboardTransitionFixture"]:null;
        holdIntervals=config.ContainsKey("holdMs")?((System.Collections.IEnumerable)config["holdMs"]).Cast<object>().Select(Convert.ToInt32).ToArray():new[]{20,30,40,50,60,70,80};
        clickGapMs=config.ContainsKey("clickGapMs")?Convert.ToInt32(config["clickGapMs"]):1000;
        shuffleSeed=config.ContainsKey("shuffleSeed")&&config["shuffleSeed"]!=null?(int?)Convert.ToInt32(config["shuffleSeed"]):null;
        if(perInterval<1||perInterval>20||holdIntervals.Length==0||holdIntervals.Distinct().Count()!=holdIntervals.Length||holdIntervals.Any(n=>n<10||n>300)||clickGapMs<1000||clickGapMs>3000||(shuffleSeed.HasValue&&shuffleSeed.Value<0)||perInterval*holdIntervals.Length*(keyboardTransitionKey!=null?2:5)>150)throw new InvalidDataException("Distinct 10..300ms holds, 1000..3000ms gaps, nonnegative seed, 1..20 rounds, maximum 150 clicks");
        ids=((System.Collections.IEnumerable)config["ids"]).Cast<object>().Select(Convert.ToString).ToArray();
        if(ids.Length!=3)throw new InvalidDataException("Three isolated sessions required");
        adminApiBridge=Convert.ToBoolean(config["adminApiBridge"]);
        hostInputProcessingRequested=config.ContainsKey("hostInputProcessing")&&Convert.ToBoolean(config["hostInputProcessing"]);
        browserExecutableFolder=config.ContainsKey("browserExecutableFolder")&&config["browserExecutableFolder"]!=null?Path.GetFullPath((string)config["browserExecutableFolder"]):null;
        requestedProfile=Path.GetFullPath((string)config["profile"]);
        runtimeProbeStatus=browserExecutableFolder==null?"pending_profile_verification":"pending_runtime_and_profile_verification";
        regressionChecksRequested=config.ContainsKey("regressionChecks")&&Convert.ToBoolean(config["regressionChecks"]);
        regressionRepeats=ParseRegressionRepeats(config,regressionChecksRequested,keyboardTransitionKey);
        internalDragChecksRequested=config.ContainsKey("internalDragChecks")&&Convert.ToBoolean(config["internalDragChecks"]);
        conversationDragChecksRequested=config.ContainsKey("conversationDragChecks")&&Convert.ToBoolean(config["conversationDragChecks"]);
        nativeTraceEnabled=!config.ContainsKey("nativeTraceEnabled")||Convert.ToBoolean(config["nativeTraceEnabled"]);
        nativeDropBridgeProbe=config.ContainsKey("nativeDropBridgeProbe")&&Convert.ToBoolean(config["nativeDropBridgeProbe"]);
        cancelDragProbe=config.ContainsKey("cancelDragProbe")&&Convert.ToBoolean(config["cancelDragProbe"]);
        customDragFirst=config.ContainsKey("customDragFirst")&&Convert.ToBoolean(config["customDragFirst"]);
        repeatCustomAfterCancel=config.ContainsKey("repeatCustomAfterCancel")&&Convert.ToBoolean(config["repeatCustomAfterCancel"]);
        acceptInternalNoopDrop=config.ContainsKey("acceptInternalNoopDrop")&&Convert.ToBoolean(config["acceptInternalNoopDrop"]);
        externalDropDisabledOnly=config.ContainsKey("externalDropDisabledOnly")&&Convert.ToBoolean(config["externalDropDisabledOnly"]);
        reregisterDropAfterCancelProbe=config.ContainsKey("reregisterDropAfterCancelProbe")&&Convert.ToBoolean(config["reregisterDropAfterCancelProbe"]);
        if(keyboardTransitionKey!=null&&(!new[]{"Escape","Shift","Enter"}.Contains(keyboardTransitionKey)||regressionChecksRequested||internalDragChecksRequested||nativeDropBridgeProbe||cancelDragProbe||customDragFirst||repeatCustomAfterCancel||acceptInternalNoopDrop||externalDropDisabledOnly||reregisterDropAfterCancelProbe))throw new InvalidDataException("Keyboard transition requires one allowed key and no prior keyboard/drag regressions or interventions");
        if(reregisterDropAfterCancelProbe&&(!cancelDragProbe||!customDragFirst||!repeatCustomAfterCancel))throw new InvalidDataException("Drop re-registration probe requires cancel, custom-first and repeat-custom probes");
        if(externalDropDisabledOnly&&(!internalDragChecksRequested||nativeDropBridgeProbe||cancelDragProbe||acceptInternalNoopDrop||customDragFirst||repeatCustomAfterCancel))throw new InvalidDataException("External-drop-only probe requires internal checks without other drag interventions");
        if(acceptInternalNoopDrop&&(!internalDragChecksRequested||cancelDragProbe||nativeDropBridgeProbe||customDragFirst||repeatCustomAfterCancel))throw new InvalidDataException("No-op drop probe requires internal checks without other drag interventions");
        if(cancelDragProbe&&(!internalDragChecksRequested||nativeDropBridgeProbe))throw new InvalidDataException("Cancel-drag probe requires internal checks with original external-drop routing");
        if(customDragFirst&&!cancelDragProbe)throw new InvalidDataException("Custom-first ordering requires the explicit cancel-drag probe suite");
        if(repeatCustomAfterCancel&&!customDragFirst)throw new InvalidDataException("Repeated custom drop requires custom-first ordering");
        if(internalDragChecksRequested&&!regressionChecksRequested)throw new InvalidDataException("Internal drag checks require base regressions");
        if(conversationDragChecksRequested&&(!hostInputProcessingRequested||!regressionChecksRequested||keyboardTransitionKey!=null||internalDragChecksRequested||nativeDropBridgeProbe||cancelDragProbe||customDragFirst||repeatCustomAfterCancel||acceptInternalNoopDrop||externalDropDisabledOnly||reregisterDropAfterCancelProbe))throw new InvalidDataException("Conversation guard requires host input, base regressions and unchanged drop routing without intervention probes");
        if(PlannedClicks>150)throw new InvalidDataException("All measured clicks including post-drag checks must be at most 150");
        if(IntPtr.Size!=8||Marshal.SizeOf(typeof(Input))!=40)throw new InvalidOperationException("Unexpected Windows INPUT ABI");
        form.Text="AX Workspace - isolated native input test";
        form.FormClosing+=delegate(object s,FormClosingEventArgs e){if(!finishing){cancelled=true;e.Cancel=true;}};
        form.Shown+=async delegate{await Run();};
    }
    static double Ms(long ticks){return ticks*1000.0/Stopwatch.Frequency;}
    static string ParseKeyboardTransitionKey(Dictionary<string,object> config) {
        object value;if(!config.TryGetValue("keyboardTransitionKey",out value)||value==null)return null;
        string key=value as string;
        if(key==null||!new[]{"Escape","Shift","Enter"}.Contains(key))throw new InvalidDataException("Keyboard transition key must be exactly Escape, Shift or Enter; no fallback to the ordinary scenario");
        return key;
    }
    static int ParseRegressionRepeats(Dictionary<string,object> config,bool enabled,string transitionKey) {
        object value;if(!config.TryGetValue("regressionRepeats",out value))return 1;
        if(!(value is int)||(int)value<1||(int)value>3)throw new InvalidDataException("Regression repeats must be an integer from 1 to 3");
        int count=(int)value;
        if(count!=1&&(!enabled||transitionKey!=null))throw new InvalidDataException("Repeated regressions require their suite and cannot precede a fresh keyboard transition");
        return count;
    }
    static bool SameFolder(string left,string right) {
        return !String.IsNullOrWhiteSpace(left)&&!String.IsNullOrWhiteSpace(right)&&String.Equals(
            Path.GetFullPath(left).TrimEnd(Path.DirectorySeparatorChar,Path.AltDirectorySeparatorChar),
            Path.GetFullPath(right).TrimEnd(Path.DirectorySeparatorChar,Path.AltDirectorySeparatorChar),StringComparison.OrdinalIgnoreCase);
    }
    static void ValidateRuntimeEnvironment(Dictionary<string,object> config) {
        object profileValue;
        if(!config.TryGetValue("profile",out profileValue)||!SameFolder(profileValue as string,Environment.GetEnvironmentVariable("WEBVIEW2_USER_DATA_FOLDER")))
            throw new InvalidDataException("Owned profile child environment mismatch; no input allowed");
        object value;
        if(!config.TryGetValue("browserExecutableFolder",out value)||value==null)return;
        var folder=value as string;
        if(String.IsNullOrWhiteSpace(folder)||!Directory.Exists(folder))throw new InvalidDataException("Explicit runtime directory unavailable; no fallback or input allowed");
        if(!SameFolder(folder,Environment.GetEnvironmentVariable("WEBVIEW2_BROWSER_EXECUTABLE_FOLDER")))
            throw new InvalidDataException("Explicit runtime child environment mismatch; no fallback or input allowed");
    }
    void VerifyRequestedRuntime() {
        runtimeProbeStatus="verification_failed";
        profileMatches=SameFolder(requestedProfile,view.CoreWebView2.Environment.UserDataFolder);
        if(profileMatches!=true)throw new InvalidOperationException("Actual profile differs from isolated request; no input sent");
        if(browserExecutableFolder==null){runtimeProbeStatus="verified_isolated_profile_runtime_inherited";return;}
        // Check the browser that actually started, not merely the requested SDK
        // option or the installed Edge version. A policy redirect must fail closed.
        using(var browser=Process.GetProcessById((int)view.CoreWebView2.BrowserProcessId)) {
            var executable=browser.MainModule.FileName;
            browserExecutableName=Path.GetFileName(executable);
            runtimeFolderMatches=SameFolder(browserExecutableFolder,Path.GetDirectoryName(executable));
        }
        if(runtimeFolderMatches!=true)
            throw new InvalidOperationException("Actual runtime directory differs from explicit request; no input sent");
        runtimeProbeStatus="verified_loaded_directory_and_profile";
    }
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
    void FinishRegression(string name,Dictionary<string,object> observed,bool passed,object details,bool recovered=false) {
        var audit=(Dictionary<string,object>)observed["audit"];
        var events=Rows(audit["events"]);
        passed=passed&&Convert.ToInt32(audit["dropped"])==0&&events.All(e=>Convert.ToBoolean(e["trusted"]));
        regressionChecks.Add(new Dictionary<string,object>{{"name",name},{"round",regressionRound},{"expectedOutcome",ExpectedGestureOutcome(name,acceptInternalNoopDrop)},
            {"eventCounts",events.GroupBy(e=>Convert.ToString(e["kind"])).ToDictionary(g=>g.Key,g=>g.Count())},
            {"dragEvents",new{dragstart=events.Count(e=>Convert.ToString(e["kind"])=="dragstart"),drop=events.Count(e=>Convert.ToString(e["kind"])=="drop"),dragend=events.Count(e=>Convert.ToString(e["kind"])=="dragend")}},
            {"passed",passed&&!recovered},{"probeSatisfied",passed},{"recoveryAttempted",recovered},{"observed",observed},{"details",details}});
        Drain();if(nativeTraceEnabled)AxTraceStatus(out beforeStop);Save();
        if(!passed)throw new InvalidOperationException("Native regression failed: "+name+"; no recovery counted");
    }
    static string ExpectedGestureOutcome(string name,bool acceptsInternal) {
        if(name.StartsWith("conversation_guard_"))return "native_dragstart_canceled_without_drop_or_dragend";
        if(name=="native_html_drag_escape")return "escape_cancel_without_drop";
        if(name=="drag_capture_cancel")return "pointer_capture_cancel_without_reorder";
        if(name=="button_release_outside")return "button_release_outside_without_activation";
        if(name=="native_text_selection")return "text_selection_without_drag";
        if(name.StartsWith("custom_mime_"))return "accepted_custom_mime_drop";
        if(name=="selected_text_internal_drag"||name=="link_internal_drag")return acceptsInternal?"accepted_internal_copy_noop_drop":"rejected_noneditable_drop";
        return name;
    }
    static bool DragEventContract(string outcome,int starts,int drops,int ends,bool escapeSent) {
        if(starts!=1||ends!=1)return false;
        if(outcome=="accepted_custom_mime_drop"||outcome=="accepted_internal_copy_noop_drop")return drops==1;
        if(outcome=="escape_cancel_without_drop")return drops==0&&escapeSent;
        if(outcome=="rejected_noneditable_drop")return drops==0;
        return false;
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
        var focusInput=new Trial{index=0,kind="keyboard_focus_setup",target="prompt",requestedHoldMs=holdIntervals[0]};
        long foregroundBeforeFocus=GetForegroundWindow().ToInt64();Pt cursorBeforeFocus;if(!GetCursorPos(out cursorBeforeFocus))throw new InvalidOperationException("Cannot read cursor before prompt focus setup");
        try{await Task.Run(()=>SendTrial(focusInput));}catch(Exception ex){focusInput.error=ex.GetType().Name+": "+ex.Message;}
        // Extend observation only. Never resend this setup input or increase its hold.
        const int focusObservationWindowMs=1000;await Task.Delay(focusObservationWindowMs);
        focusInput.queryStartQpc=Stopwatch.GetTimestamp();var focusObserved=Decode(await Js("productClickAudit.regressionTake()"));focusInput.queryEndQpc=Stopwatch.GetTimestamp();
        long foregroundAfterFocus=GetForegroundWindow().ToInt64();Pt cursorAfterFocus;bool cursorReadAfterFocus=GetCursorPos(out cursorAfterFocus);
        bool cursorMovedDuringFocus=!cursorReadAfterFocus||cursorBeforeFocus.x!=cursorAfterFocus.x||cursorBeforeFocus.y!=cursorAfterFocus.y;
        bool focusReady=focusInput.error==null&&PromptFocusObserved(focusObserved)&&foregroundBeforeFocus==Handle.ToInt64()&&foregroundAfterFocus==Handle.ToInt64()&&!cursorMovedDuringFocus;
        setupInputs.Add(new{kind="keyboard_focus_setup",round=regressionRound,passed=focusReady,
            input=new{focusInput.requestedHoldMs,focusInput.downCallQpc,focusInput.downReturnedQpc,focusInput.upCallQpc,focusInput.upReturnedQpc,focusInput.actualCallHoldMs,focusInput.downCallDurationMs,focusInput.error},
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
        await PostGestureKeyCheck("after_pointer_drag_escape");
        if(internalDragChecksRequested)await RunInternalDragRegressions();
        if(conversationDragChecksRequested)await RunConversationDragRegressions();
        SampleMemory("regressions_complete");
    }
    async Task RunConversationDragRegressions() {
        if(!view.AllowExternalDrop||!hostInputProcessingApplied)throw new InvalidOperationException("Conversation checks must preserve product compatibility/drop settings");
        string id=Convert.ToString(Decode(await Js("productClickAudit.regressionPeek()"))["active"]);
        foreach(string source in new[]{"text","link","image"}) {
            await Js("productClickAudit.prepareConversationDragFixture()");await Task.Delay(150);
            if(source=="text") {
                await PlaceFixturePoint("selectionStart");var selectionEnd=Decode(await Js("productClickAudit.fixturePoint('selectionEnd')"));
                await GestureRegression("native_text_selection",ScreenPoint(selectionEnd),id);
            }
            await PlaceFixturePoint(source);var end=Decode(await Js("productClickAudit.fixturePoint('drop')"));
            string name="conversation_guard_"+source;
            await Js("productClickAudit.regressionStart("+Quote(name)+")");var input=await Task.Run(()=>SendGesture(ScreenPoint(end)));
            await Task.Delay(300);var observed=Decode(await Js("productClickAudit.regressionTake()"));var audit=(Dictionary<string,object>)observed["audit"];var events=Rows(audit["events"]);
            var starts=events.Where(e=>Convert.ToString(e["kind"])=="dragstart").ToArray();Pt cursor;
            bool stable=GetForegroundWindow()==Handle&&GetCursorPos(out cursor)&&cursor.x==targetPoint.x&&cursor.y==targetPoint.y&&(GetAsyncKeyState(1)&0x8000)==0;
            bool passed=input["error"]==null&&stable&&starts.Length==1&&Convert.ToBoolean(starts[0]["defaultPreventedAfterDispatch"])&&!events.Any(e=>Convert.ToString(e["kind"])=="drop"||Convert.ToString(e["kind"])=="dragend");
            FinishRegression(name,observed,passed,new{input=input,meaning="Actual product conversation message-body. Native SendInput starts drag; product cancels dragstart before native drag loop. No replay, no CDP input/cancel, external drop remains true."});
            await Js("productClickAudit.cleanupDragFixture()");
            await RunTrial("new_task","new-chat","#new-chat",id,10,name+"_followup");
            await RunTrial("folder_cancel","folder-cancel","#folder-dialog button[value='cancel']",id,10,name+"_followup");
            await RunTrial("settings_open","settings-open","#settings-open",id,20,name+"_followup");
            await RunTrial("settings_close","settings-close","#settings-close",id,20,name+"_followup");
            await PostGestureKeyCheck(name+"_followup");
        }
        await Js("productClickAudit.prepareConversationCustomFixture()");await Task.Delay(150);await PlaceFixturePoint("custom");
        var customEnd=Decode(await Js("productClickAudit.fixturePoint('drop')"));
        await GestureRegression("custom_mime_registered_conversation_source",ScreenPoint(customEnd),id);await PostGestureButtons("after_registered_conversation_drop",id);
    }
    Pt ScreenPoint(Dictionary<string,object> c) {
        Point p=view.PointToScreen(new Point((int)Math.Round(Convert.ToDouble(c["x"])*view.ClientSize.Width/Convert.ToDouble(c["width"])),(int)Math.Round(Convert.ToDouble(c["y"])*view.ClientSize.Height/Convert.ToDouble(c["height"]))));
        return new Pt{x=p.X,y=p.Y};
    }
    void VerifyOwnedPoint(Pt p) {
        EnsureKeyboardContext();IntPtr hit=WindowFromPoint(p);
        if(hit!=Handle&&!IsChild(Handle,hit))throw new InvalidOperationException("Gesture destination is outside the owned test window");
    }
    async Task<Dictionary<string,object>> PlaceFixturePoint(string which) {
        EnsureKeyboardContext();Pt prior;if(!GetCursorPos(out prior))throw new InvalidOperationException("Cannot read fixture cursor");
        if(cursorPositioned&&(prior.x!=targetPoint.x||prior.y!=targetPoint.y))throw new InvalidOperationException("Pointer moved before fixture setup");
        var c=Decode(await Js("productClickAudit.fixturePoint("+Quote(which)+")"));Pt p=ScreenPoint(c);
        EnsureKeyboardContext();Pt after;if(!GetCursorPos(out after)||after.x!=prior.x||after.y!=prior.y)throw new InvalidOperationException("Pointer changed during fixture query");
        VerifyOwnedPoint(p);if(!SetCursorPos(p.x,p.y))throw new Win32Exception(Marshal.GetLastWin32Error(),"Fixture cursor setup failed");
        targetPoint=p;cursorPositioned=true;VerifyTarget();return c;
    }
    Dictionary<string,object> SendGesture(Pt destination,bool escapeWhileHeld=false) {
        // No page queries while held: native OLE drag may run a nested message loop.
        Pt start=targetPoint;bool held=false;long down=0,downReturned=0,up=0,upReturned=0,escapeSent=0;
        string failure=null;
        try {
            WaitUntil(Stopwatch.GetTimestamp(),150);VerifyTarget();VerifyOwnedPoint(destination);
            down=Stopwatch.GetTimestamp();Send(true);held=true;downReturned=Stopwatch.GetTimestamp();WaitUntil(downReturned,100);
            for(int step=1;step<=12;step++) {
                CheckHeldPointer();Pt next=new Pt{x=start.x+(destination.x-start.x)*step/12,y=start.y+(destination.y-start.y)*step/12};VerifyOwnedPoint(next);
                // SetCursorPos is an OS mouse move, not DOM dispatch or CDP input.
                if(!SetCursorPos(next.x,next.y))throw new Win32Exception(Marshal.GetLastWin32Error(),"Native gesture movement failed");
                targetPoint=next;WaitUntil(Stopwatch.GetTimestamp(),25);CheckHeldPointer();
                if(escapeWhileHeld&&step==6){escapeSent=Stopwatch.GetTimestamp();PulseKey(27);break;}
            }
            WaitUntil(Stopwatch.GetTimestamp(),100);CheckHeldPointer();
        }catch(Exception ex){failure=ex.GetType().Name+": "+ex.Message;}
        finally {if(held){up=Stopwatch.GetTimestamp();try{Send(false);upReturned=Stopwatch.GetTimestamp();}catch(Exception ex){failure=(failure??"")+"; release: "+ex.Message;}}}
        return new Dictionary<string,object>{{"downCallQpc",down},{"downReturnedQpc",downReturned},{"upCallQpc",up},{"upReturnedQpc",upReturned},{"escapeSentQpc",escapeSent},{"start",start},{"end",targetPoint},{"error",failure},
            {"scope","Native mouse down/up and OS cursor motion inside owned window; no synthetic DOM dispatch"}};
    }
    async Task PostGestureButtons(string phase,string expectedId) {
        await Js("productClickAudit.cleanupDragFixture()");
        await RunTrial("new_task","new-chat","#new-chat",expectedId,20,phase);
        await RunTrial("folder_cancel","folder-cancel","#folder-dialog button[value='cancel']",expectedId,20,phase);
        await RunTrial("settings_open","settings-open","#settings-open",expectedId,20,phase);
        await RunTrial("settings_close","settings-close","#settings-close",expectedId,20,phase);
        await PostGestureKeyCheck(phase);
    }
    async Task PostGestureKeyCheck(string phase) {
        CheckModifiersReleased();VerifyTarget();
        var before=Decode(await Js("productClickAudit.regressionStart("+Quote(phase+"_shift")+")"));
        long sent=Stopwatch.GetTimestamp();string failure=null;
        try{await Task.Run(()=>PulseKey(16));}catch(Exception ex){failure=ex.GetType().Name+": "+ex.Message;}
        long returned=Stopwatch.GetTimestamp();await Task.Delay(150);
        var observed=Decode(await Js("productClickAudit.regressionTake()"));var state=(Dictionary<string,object>)observed["state"];var audit=(Dictionary<string,object>)observed["audit"];var events=Rows(audit["events"]);
        Pt cursor;bool stable=GetCursorPos(out cursor)&&cursor.x==targetPoint.x&&cursor.y==targetPoint.y;
        bool passed=failure==null&&GetForegroundWindow()==Handle&&stable&&Convert.ToBoolean(state["documentFocused"])&&Convert.ToInt32(audit["dropped"])==0&&events.All(e=>Convert.ToBoolean(e["trusted"]))&&
            events.Count(e=>Convert.ToString(e["kind"])=="keydown"&&Convert.ToString(e["key"])=="Shift")==1&&events.Count(e=>Convert.ToString(e["kind"])=="keyup"&&Convert.ToString(e["key"])=="Shift")==1&&
            events.Count(e=>Convert.ToString(e["kind"])=="keydown"||Convert.ToString(e["kind"])=="keyup")==2&&!events.Any(e=>Convert.ToString(e["kind"])=="input")&&
            Convert.ToString(before["focusedTarget"])==Convert.ToString(state["focusedTarget"])&&Convert.ToString(before["active"])==Convert.ToString(state["active"])&&
            Convert.ToInt32(before["promptLength"])==Convert.ToInt32(state["promptLength"])&&!Convert.ToBoolean(state["drag"])&&!Convert.ToBoolean(state["pointerCaptured"])&&!Convert.ToBoolean(state["listHeld"]);
        postGestureKeyChecks.Add(new Dictionary<string,object>{{"phase",phase},{"round",regressionRound},{"passed",passed},{"key","Shift"},{"sendStartQpc",sent},{"sendReturnedQpc",returned},{"error",failure},{"observed",observed},
            {"meaning","Separate native Shift down/up after the preceding gesture/checks. Any earlier gesture recovery remains separately failed; this key check inserts no text and performs no drag recovery."}});
        Drain();if(nativeTraceEnabled)AxTraceStatus(out beforeStop);Save();
        if(!passed)throw new InvalidOperationException("Post-gesture native key failed at "+phase+"; no recovery counted");
    }
    async Task GestureRegression(string name,Pt destination,string expectedId) {
        bool customMime=name.StartsWith("custom_mime_");
        await Js("productClickAudit.regressionStart("+Quote(name)+")");var input=await Task.Run(()=>SendGesture(destination,name=="native_html_drag_escape"));string inputError=input["error"] as string;
        await Task.Delay(1000);object cancellation=null;bool customDropBeforeCancel=true,recoveryAttempted=false;
        if(cancelDragProbe&&(name=="selected_text_internal_drag"||name=="link_internal_drag"||customMime||(reregisterDropAfterCancelProbe&&name=="native_html_drag_escape"))) {
            long beforeStart=Stopwatch.GetTimestamp();var beforeCancel=Decode(await Js("productClickAudit.regressionSnapshot()"));long beforeEnd=Stopwatch.GetTimestamp();
            var beforeEvents=Rows(((Dictionary<string,object>)beforeCancel["audit"])["events"]);var beforeState=(Dictionary<string,object>)beforeCancel["state"];
            bool alreadyEnded=beforeEvents.Any(e=>Convert.ToString(e["kind"])=="dragend");
            if(customMime)customDropBeforeCancel=Convert.ToInt32(beforeState["customDropCount"])==1&&Convert.ToBoolean(beforeState["customDropMatches"])&&beforeEvents.Count(e=>Convert.ToString(e["kind"])=="drop")==1;
            long callStart=0,callEnd=0;string result=null,cancelError=null;
            long registerStart=0,registerEnd=0;bool? externalBeforeRegister=null,externalAfterRegister=null,baseBeforeRegister=null,baseAfterRegister=null;
            try {
                // Explicit probe only: never replay a click/up or call this while held.
                if(inputError!=null)throw new InvalidOperationException("Gesture input failed; cancellation probe not sent");
                VerifyTarget();if(!view.AllowExternalDrop)throw new InvalidOperationException("Original external-drop path required for cancellation probe");
                if(!alreadyEnded){
                    var viewport=(Dictionary<string,object>)beforeCancel["viewport"];Point client=view.PointToClient(new Point(targetPoint.x,targetPoint.y));
                    var args=new{type="dragCancel",x=client.X*Convert.ToDouble(viewport["width"])/view.ClientSize.Width,y=client.Y*Convert.ToDouble(viewport["height"])/view.ClientSize.Height,data=new{items=new object[0],dragOperationsMask=0}};
                    recoveryAttempted=true;callStart=Stopwatch.GetTimestamp();result=await Deadline(view.CoreWebView2.CallDevToolsProtocolMethodAsync("Input.dispatchDragEvent",json.Serialize(args)));callEnd=Stopwatch.GetTimestamp();
                    if(reregisterDropAfterCancelProbe){
                        VerifyTarget();externalBeforeRegister=view.AllowExternalDrop;baseBeforeRegister=((Control)view).AllowDrop;
                        if(!externalBeforeRegister.Value)throw new InvalidOperationException("Expected original external-drop routing before re-registration");
                        registerStart=Stopwatch.GetTimestamp();
                        try{view.AllowExternalDrop=false;}finally{view.AllowExternalDrop=true;}
                        registerEnd=Stopwatch.GetTimestamp();externalAfterRegister=view.AllowExternalDrop;baseAfterRegister=((Control)view).AllowDrop;
                        if(!externalAfterRegister.Value||baseAfterRegister!=baseBeforeRegister)throw new InvalidOperationException("Drop re-registration did not preserve original settings");
                    }
                }
            }catch(Exception ex){cancelError=ex.GetType().Name+": "+ex.Message;}
            await Task.Delay(300);long afterStart=Stopwatch.GetTimestamp();var afterCancel=Decode(await Js("productClickAudit.regressionSnapshot()"));long afterEnd=Stopwatch.GetTimestamp();
            cancellation=new{explicitTestOverride=true,method="Input.dispatchDragEvent",type="dragCancel",alreadyEnded=alreadyEnded,calls=callStart==0?0:1,callStartQpc=callStart,callEndQpc=callEnd,response=result,error=cancelError,
                reregisterRequested=reregisterDropAfterCancelProbe,reregisterStartQpc=registerStart,reregisterEndQpc=registerEnd,externalBeforeRegister=externalBeforeRegister,externalAfterRegister=externalAfterRegister,baseBeforeRegister=baseBeforeRegister,baseAfterRegister=baseAfterRegister,
                beforeCancel=beforeCancel,beforeQueryStartQpc=beforeStart,beforeQueryEndQpc=beforeEnd,afterCancel=afterCancel,afterQueryStartQpc=afterStart,afterQueryEndQpc=afterEnd,
                meaning="Protocol drag cancellation after OS button-up is an intervention. Result is not natural native drag completion and is not counted as a click."};
            if(cancelError!=null)inputError=(inputError??"")+"; cancel probe: "+cancelError;
        }
        long queryStart=Stopwatch.GetTimestamp();var observed=Decode(await Js("productClickAudit.regressionTake()"));long queryEnd=Stopwatch.GetTimestamp();
        var state=(Dictionary<string,object>)observed["state"];var events=Rows(((Dictionary<string,object>)observed["audit"])["events"]);
        bool own=GetForegroundWindow()==Handle;Pt cursor;bool unmoved=GetCursorPos(out cursor)&&cursor.x==targetPoint.x&&cursor.y==targetPoint.y;
        bool common=inputError==null&&own&&unmoved&&(GetAsyncKeyState(1)&0x8000)==0&&!Convert.ToBoolean(state["drag"])&&!Convert.ToBoolean(state["listHeld"])&&!Convert.ToBoolean(state["pointerCaptured"])&&Convert.ToString(state["active"])==expectedId;
        bool behavior;
        if(name=="native_text_selection")behavior=Convert.ToBoolean(state["selectedFixtureText"])&&events.Count(e=>Convert.ToString(e["kind"])=="pointerdown")==1&&events.Count(e=>Convert.ToString(e["kind"])=="pointerup")==1&&!events.Any(e=>Convert.ToString(e["kind"])=="dragstart");
        else if(name=="button_release_outside")behavior=!Convert.ToBoolean(state["folder"])&&events.Count(e=>Convert.ToString(e["kind"])=="pointerdown"&&Convert.ToString(e["target"])=="new-chat")==1&&events.Count(e=>Convert.ToString(e["kind"])=="pointerup")==1&&!events.Any(e=>Convert.ToString(e["kind"])=="click"&&Convert.ToString(e["target"])=="new-chat");
        else {string source=customMime?"native-drag-custom":name=="link_internal_drag"||name=="native_html_drag_escape"?"native-drag-link":"native-drag-text";behavior=DragEventContract(ExpectedGestureOutcome(name,acceptInternalNoopDrop),
                events.Count(e=>Convert.ToString(e["kind"])=="dragstart"&&Convert.ToString(e["target"])==source),events.Count(e=>Convert.ToString(e["kind"])=="drop"),
                events.Count(e=>Convert.ToString(e["kind"])=="dragend"&&Convert.ToString(e["target"])==source),Convert.ToInt64(input["escapeSentQpc"])>0)&&customDropBeforeCancel;
            if(customMime)behavior=behavior&&Convert.ToInt32(state["customDropCount"])==1&&Convert.ToBoolean(state["customDropMatches"])&&events.Count(e=>Convert.ToString(e["kind"])=="drop")==1;
            if(acceptInternalNoopDrop&&!customMime&&name!="native_html_drag_escape")behavior=behavior&&Convert.ToInt32(state["noopDropCount"])==1&&Convert.ToBoolean(state["noopDropTrusted"])&&events.Count(e=>Convert.ToString(e["kind"])=="drop")==1;
            if(name=="native_html_drag_escape")behavior=behavior&&Convert.ToInt64(input["escapeSentQpc"])>0&&!events.Any(e=>Convert.ToString(e["kind"])=="drop");
        }
        FinishRegression(name,observed,common&&behavior,new{input=input,inputError=inputError,cancellation=cancellation,customDropBeforeCancel=customDropBeforeCancel,queryStartQpc=queryStart,queryEndQpc=queryEnd,foregroundOwn=own,cursorUnchanged=unmoved,
            scope=customMime?"Native drag of an isolated custom MIME item to its accepting DOM target. Exactly one trusted matching payload drop must precede any cancellation.":acceptInternalNoopDrop?"Explicit test fixture accepts only its internal plain-text/link drops as copy/no-op; no content mutation or CDP. HTML Escape cancellation is separate and must produce no drop.":"Owned isolated noneditable text/link in the actual product page; fixture has no dragover/drop event handlers. Internal drag initiation/end, not external file drop. Subsequent product click checks are separate.",
            dropObserved=events.Any(e=>Convert.ToString(e["kind"])=="drop")},recoveryAttempted);
    }
    async Task RunInternalDragRegressions() {
        if(externalDropDisabledOnly?view.AllowExternalDrop||((Control)view).AllowDrop!=baseAllowDropBeforeProbe:nativeDropBridgeProbe?view.AllowExternalDrop||!((Control)view).AllowDrop:!view.AllowExternalDrop)throw new InvalidOperationException("Internal-drag mode does not match requested native drop probe");
        var state=Decode(await Js("productClickAudit.regressionPeek()"));string id=Convert.ToString(state["active"]);
        if(customDragFirst)await CustomMimeRegression(id);
        await Js("productClickAudit.prepareDragFixture()");await Task.Delay(150);
        await PlaceFixturePoint("selectionStart");var end=Decode(await Js("productClickAudit.fixturePoint('selectionEnd')"));
        await GestureRegression("native_text_selection",ScreenPoint(end),id);
        await PlaceFixturePoint("text");var destination=Decode(await Js("productClickAudit.fixturePoint('drop')"));
        await GestureRegression("selected_text_internal_drag",ScreenPoint(destination),id);await PostGestureButtons("after_selected_text_drag",id);
        await Js("productClickAudit.prepareDragFixture()");await Task.Delay(150);await PlaceFixturePoint("link");destination=Decode(await Js("productClickAudit.fixturePoint('drop')"));
        await GestureRegression("link_internal_drag",ScreenPoint(destination),id);await PostGestureButtons("after_link_drag",id);
        if(!customDragFirst)await CustomMimeRegression(id);
        if(repeatCustomAfterCancel)await CustomMimeRegression(id,"custom_mime_after_cancel");
        await Js("productClickAudit.prepareDragFixture()");await Task.Delay(150);await PlaceRegressionTarget("#new-chat");destination=Decode(await Js("productClickAudit.fixturePoint('drop')"));
        await GestureRegression("button_release_outside",ScreenPoint(destination),id);await PostGestureButtons("after_outside_release",id);
        {
            await Js("productClickAudit.prepareDragFixture()");await Task.Delay(150);await PlaceFixturePoint("link");destination=Decode(await Js("productClickAudit.fixturePoint('drop')"));
            await GestureRegression("native_html_drag_escape",ScreenPoint(destination),id);await PostGestureButtons("after_html_drag_escape",id);
        }
        if(reregisterDropAfterCancelProbe)await CustomMimeRegression(id,"custom_mime_after_escape");
    }
    async Task CustomMimeRegression(string id,string name="custom_mime_internal_drop") {
        await Js("productClickAudit.prepareDragFixture(true)");await Task.Delay(150);await PlaceFixturePoint("custom");
        var destination=Decode(await Js("productClickAudit.fixturePoint('drop')"));
        await GestureRegression(name,ScreenPoint(destination),id);await PostGestureButtons(name=="custom_mime_after_escape"?"after_escape_custom_mime_drop":name=="custom_mime_after_cancel"?"after_repeated_custom_mime_drop":"after_custom_mime_drop",id);
    }
    void SendTrial(Trial trial) {
        // No JavaScript query is awaited near the actual input boundary.
        WaitUntil(Stopwatch.GetTimestamp(),keyboardTransitionKey!=null?1000:500);VerifyTarget();bool held=false;
        try{trial.downCallQpc=Stopwatch.GetTimestamp();Send(true);held=true;trial.downReturnedQpc=Stopwatch.GetTimestamp();trial.downCallDurationMs=Ms(trial.downReturnedQpc-trial.downCallQpc);WaitUntil(trial.downReturnedQpc,trial.requestedHoldMs);}
        finally{if(held){trial.upCallQpc=Stopwatch.GetTimestamp();Send(false);trial.upReturnedQpc=Stopwatch.GetTimestamp();}}
        trial.actualCallHoldMs=Ms(trial.upCallQpc-trial.downCallQpc);
        trial.inputCallPairCompleted=true;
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
    async Task RunTrial(string kind,string target,string selector,string expectedId,int hold,string phase="short_click_matrix") {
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
        var trial=new Trial{index=trials.Count+1,kind=kind,target=target,phase=phase,regressionRound=regressionRound,requestedHoldMs=hold,foregroundBefore=true,coordinate=new{css=coordinate,scaleX=sx,scaleY=sy,screen=targetPoint}};
        await Js("productClickAudit.arm("+json.Serialize(new{kind=kind,target=target,expectedId=expectedId,index=trial.index,selector=selector})+")");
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
        trial.targetMoved=keyboardTransitionKey!=null&&audit.ContainsKey("targetMoved")&&Convert.ToBoolean(audit["targetMoved"]);
        trial.success=trial.error==null&&exact&&trial.functionOnce&&!trial.targetMoved&&Convert.ToInt32(audit["dropped"])==0&&!Convert.ToBoolean(state["drag"])&&!Convert.ToBoolean(state["listHeld"])&&trial.foregroundAfter&&!trial.cursorMoved;
        trial.classification=trial.success?"success":!trial.inputCallPairCompleted||!trial.foregroundAfter||trial.cursorMoved?"input_guard_or_send_failed":Convert.ToInt32(audit["dropped"])!=0?"observation_incomplete":trial.targetMoved||rows.Any(r=>Convert.ToString(r["target"])!=target)?"target_changed":pd.Length==1&&pu.Length==0&&!rows.Any(r=>(string)r["kind"]=="click")?"dom_release_not_observed":!exact?"dom_sequence_mismatch":"function_or_state_failed";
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
        if(nativeTraceEnabled)AxTraceStatus(out beforeStop);Save();
        if(!trial.success&&(keyboardTransitionKey==null||trial.classification=="input_guard_or_send_failed"||trial.classification=="observation_incomplete"||Convert.ToBoolean(state["drag"])))throw new InvalidOperationException("Native input/function assertion failed at "+kind+" trial "+trial.index+"; no recovery counted");
        double gap=clickGapMs-Ms(Stopwatch.GetTimestamp()-trial.downCallQpc);if(gap>0)await Task.Delay((int)Math.Ceiling(gap));
    }
    async Task<Dictionary<string,object>> TransitionCheck(string stage,int expectedKeys,bool retain=true) {
        long sent=Stopwatch.GetTimestamp();var snapshot=Decode(await Js("productClickAudit.transitionSnapshot()"));long received=Stopwatch.GetTimestamp();
        if(retain)keyboardTransitionStages.Add(new{stage=stage,sentQpc=sent,receivedQpc=received,snapshot=snapshot});
        if(Convert.ToInt32(snapshot["down"])!=expectedKeys||Convert.ToInt32(snapshot["up"])!=expectedKeys||Convert.ToInt32(snapshot["unexpected"])!=0)
            {keyboardTransitionValidity="invalid_key_boundary";throw new InvalidOperationException("Unexpected/missing key boundary; fresh no-key comparison invalid at "+stage);}
        if(snapshot["messageCount"]==null||Convert.ToInt32(snapshot["messageCount"])!=0||Convert.ToBoolean(snapshot["lastRunIdPresent"])||Convert.ToString(snapshot["taskState"])!="idle")
            {keyboardTransitionValidity="invalid_task_fixture";throw new InvalidOperationException("Keyboard transition requires an empty idle task without a request at "+stage);}
        return snapshot;
    }
    async Task RunKeyboardTransition() {
        keyboardTransitionValidity="in_progress";
        if(keyboardTransitionFixture==null)throw new InvalidDataException("Missing fresh empty server fixture evidence");
        var fixture=Rows(keyboardTransitionFixture);
        if(fixture.Length!=3||fixture.Any(s=>Convert.ToInt32(s["messageCount"])!=0||Convert.ToInt32(s["requestCount"])!=0||Convert.ToBoolean(s["lastRunIdPresent"])||Convert.ToString(s["state"])!="idle"))
            throw new InvalidDataException("Keyboard transition fixture is not three empty idle tasks");
        var schedule=new List<int>();var random=shuffleSeed.HasValue?new Random(shuffleSeed.Value):null;
        for(int round=0;round<perInterval;round++){
            var holds=(int[])holdIntervals.Clone();
            if(random!=null)for(int i=holds.Length-1;i>0;i--){int j=random.Next(i+1);int swap=holds[i];holds[i]=holds[j];holds[j]=swap;}
            schedule.AddRange(holds);
        }
        await TransitionCheck("mouse_before_key_start",0);
        for(int phase=0;phase<2;phase++){
            string phaseName=phase==0?"mouse_before_key":"mouse_after_key";
            foreach(int hold in schedule){
                await TransitionCheck(phaseName+"_prepare",phase,false);
                await Js("productClickAudit.setup("+Quote(ids[0])+")");
                await Wait(async delegate{var s=Decode(await Js("productClickAudit.setupState()"));if(s["error"]!=null)throw new InvalidOperationException(Convert.ToString(s["error"]));return Convert.ToBoolean(s["done"])&&Convert.ToString(((Dictionary<string,object>)s["state"])["active"])==ids[0];},"Restore same empty task without keyboard");
                if(keyboardTransitionKey=="Enter")await Js("productClickAudit.transitionNeutralFocus()");
                await RunTrial("selection",ids[1],"#sessions [data-session-id='"+ids[1]+"'] .session-title-button",ids[1],hold,phaseName);
                await TransitionCheck(phaseName+"_observed",phase,false);
            }
            await TransitionCheck(phaseName+"_complete",phase);
            SampleMemory(phaseName+"_complete");
            if(phase!=0)continue;
            // Escape/Shift preserve the title focus left by the last measured mouse
            // input. Enter alone gets an explicit inert body focus in both phases.
            if(keyboardTransitionKey=="Enter")await Js("productClickAudit.transitionNeutralFocus()");
            var before=await TransitionCheck("before_designated_key",0);
            bool expectedFocus=keyboardTransitionKey=="Enter"?Convert.ToBoolean(before["neutralFocus"]):Convert.ToString(before["focusedTarget"])==ids[1];
            if(!expectedFocus||!Convert.ToBoolean(before["documentFocused"])){keyboardTransitionValidity="invalid_focus_before_key";throw new InvalidOperationException("Unexpected transition key focus; no key sent");}
            CheckModifiersReleased();ushort code=(ushort)(keyboardTransitionKey=="Escape"?27:keyboardTransitionKey=="Shift"?16:13);
            if((GetAsyncKeyState(code)&0x8000)!=0)throw new InvalidOperationException("Designated key was already held; no key sent");
            long down=0,downReturned=0,up=0,upReturned=0;
            try {
                await Task.Run(()=>{EnsureKeyboardContext();bool held=false;try{down=Stopwatch.GetTimestamp();SendKeyPacket(code,false,true);held=true;downReturned=Stopwatch.GetTimestamp();WaitUntil(downReturned,25);}finally{if(held){up=Stopwatch.GetTimestamp();SendKeyPacket(code,false,false);upReturned=Stopwatch.GetTimestamp();}}});
            } finally {keyboardTransitionInput=new{key=keyboardTransitionKey,downCallQpc=down,downReturnedQpc=downReturned,upCallQpc=up,upReturnedQpc=upReturned,requestedHoldMs=25,actualCallHoldMs=up>down?Ms(up-down):(double?)null,focusPreparation=keyboardTransitionKey=="Enter"?"explicit_JS_body_focus_before_each_phase_trial_and_key":"last_measured_title_focus_preserved",before=before,meaning="One tagged Windows SendInput key pair; no text or key payload logging. Call times are not physical-device timestamps."};}
            await Task.Delay(300);Drain();
            var after=await TransitionCheck("after_designated_key",1);
            if(Convert.ToString(before["focusedTarget"])!=Convert.ToString(after["focusedTarget"])||Convert.ToBoolean(before["neutralFocus"])!=Convert.ToBoolean(after["neutralFocus"]))
                {keyboardTransitionValidity="invalid_focus_change";throw new InvalidOperationException("Key changed focus; classify separately instead of attributing later clicks to the key alone");}
        }
        keyboardTransitionValidity="valid_completed_comparison";
    }
    void Save() {
        bool traceComplete=nativeStartResult==0&&beforeStop.active!=0&&beforeStop.threadLimit==0&&nativeTargetErrors==0&&nativeDrainErrors==0&&beforeStop.failures==0&&beforeStop.overflow==0&&beforeStop.contention==0&&nativeRowsOmitted==0&&afterStop.cleanupFailures==0&&afterStop.active==0&&afterStop.hooks==0&&afterStop.count==0;
        int expectedRegressions=regressionRepeats*(conversationDragChecksRequested?8:internalDragChecksRequested?9+(repeatCustomAfterCancel?1:0)+(reregisterDropAfterCancelProbe?1:0):3);
        int expectedPostGestureKeys=regressionChecksRequested?regressionRepeats*(conversationDragChecksRequested?5:internalDragChecksRequested?6+(repeatCustomAfterCancel?1:0)+(reregisterDropAfterCancelProbe?1:0):1):0;
        bool postGestureKeysPassed=postGestureKeyChecks.Count==expectedPostGestureKeys&&postGestureKeyChecks.All(r=>Convert.ToBoolean(r["passed"]));
        bool regressionsPassed=!regressionChecksRequested||(regressionChecks.Count==expectedRegressions&&regressionChecks.All(r=>Convert.ToBoolean(r["passed"]))&&postGestureKeysPassed);
        bool regressionProbeSatisfied=!regressionChecksRequested||(regressionChecks.Count==expectedRegressions&&regressionChecks.All(r=>Convert.ToBoolean(r["probeSatisfied"]))&&postGestureKeysPassed);
        var report=new{format=1,complete=complete,passed=complete&&error==null&&trials.Count==PlannedClicks&&trials.All(t=>t.success)&&(!nativeTraceEnabled||traceComplete)&&regressionsPassed,error=error,
            probeSatisfied=complete&&error==null&&trials.Count==PlannedClicks&&trials.All(t=>t.success)&&(!nativeTraceEnabled||traceComplete)&&regressionProbeSatisfied,
            scope=keyboardTransitionKey==null?"Actual DesktopWindow compiled without test rewriting, actual LocalApp HTML/API and isolated demo state. Native SendInput. Synthetic server stream, not Claude, physical hardware, parent/tray/notification E2E.":"Fresh actual DesktopWindow with three empty idle tasks, no request, no stored messages and no synthetic stream. Before/after one allowed native key. Not physical hardware or parent/tray/notification E2E.",
            runtime=runtime,sdk=typeof(CoreWebView2).Assembly.GetName().Version.ToString(),qpcFrequency=Stopwatch.Frequency,adminApiBridge=adminApiBridge,
            runtimeProbe=new{requested=browserExecutableFolder!=null,requestedFolderName=browserExecutableFolder==null?null:Path.GetFileName(browserExecutableFolder.TrimEnd(Path.DirectorySeparatorChar,Path.AltDirectorySeparatorChar)),
                overrideScope=browserExecutableFolder==null?"runtime_inherited_profile_isolated":"owned_child_process_only",status=runtimeProbeStatus,browserVersionString=runtime,browserExecutableName=browserExecutableName,
                loadedFromRequestedFolder=runtimeFolderMatches,isolatedProfileMatches=profileMatches,meaning="Explicit runtime is a test variant. Matching loaded directory/profile and BrowserVersionString do not prove click or drag improvement."},
            hostInputProcessingRequested=hostInputProcessingRequested,hostInputProcessingApplied=hostInputProcessingApplied,osVersion=Environment.OSVersion.Version.ToString(),
            allowExternalDrop=view!=null&&view.AllowExternalDrop,internalDragChecksRequested=internalDragChecksRequested,conversationDragChecksRequested=conversationDragChecksRequested,nativeTraceEnabled=nativeTraceEnabled,nativeTraceStatus=nativeTraceEnabled?"enabled":"intentionally_disabled",
            nativeDropBridgeProbe=nativeDropBridgeProbe,baseAllowDrop=view!=null&&((Control)view).AllowDrop,
            cancelDragProbe=cancelDragProbe,cancelDragProbeMeaning=cancelDragProbe?"Explicit test intervention using Input.dispatchDragEvent(dragCancel) once after OS release and a 1-second missing-dragend observation. Not an unmodified product or natural drag-completion result.":null,
            customDragFirst=customDragFirst,repeatCustomAfterCancel=repeatCustomAfterCancel,
            reregisterDropAfterCancelProbe=reregisterDropAfterCancelProbe,recoveryMeaning="A missing natural dragend remains passed=false even when the explicit recovery satisfies its probe. Subsequent native button clicks are counted separately.",
            acceptInternalNoopDrop=acceptInternalNoopDrop,acceptInternalNoopDropMeaning=acceptInternalNoopDrop?"Test fixture only: native internal text/link drops accepted as copy/no-op, preserving separate actual custom MIME drop. No CDP cancellation.":null,
            externalDropDisabledOnly=externalDropDisabledOnly,
            dropConfiguration=new {externalDropBeforeProbe=externalDropBeforeProbe,baseAllowDropBeforeProbe=baseAllowDropBeforeProbe,explicitTestOverride=nativeDropBridgeProbe||externalDropDisabledOnly,meaning=externalDropDisabledOnly?"Test-only WebView2.AllowExternalDrop=false. Base Control.AllowDrop is unchanged; no CDP or no-op DOM drop handlers.":nativeDropBridgeProbe?"Test-only external=false/base Control.AllowDrop=true override. Not the unmodified production configuration.":"Unmodified product drop settings"},
            regressionChecksRequested=regressionChecksRequested,regressionChecks=regressionChecks,regressionsPassed=regressionsPassed,
            regressionRepeats=regressionRepeats,postGestureKeyChecks=postGestureKeyChecks,expectedPostGestureKeys=expectedPostGestureKeys,postGestureKeysPassed=postGestureKeysPassed,
            setupInputs=setupInputs,
            keyboardTransition=new{enabled=keyboardTransitionKey!=null,key=keyboardTransitionKey,validity=keyboardTransitionValidity,freshProcessRequired=true,emptyServerFixture=keyboardTransitionFixture,syntheticStreamEnabled=keyboardTransitionKey==null,
                stages=keyboardTransitionStages,input=keyboardTransitionInput,
                nativeKeyRows=keyboardTransitionKey==null?new Row[0]:nativeRows.Where(r=>(r.flags&0x40000000u)!=0).ToArray(),
                coverage="DOM key counter configured before ARM; not global pre-start keyboard history. Native opt-in keys: Escape/Shift/Enter only. No arbitrary key values, characters, scan codes or payloads.",
                classification="target_changed is separate from dom_release_not_observed. Failed clicks are not replayed; subsequent trials restore the same starting task as explicit setup. Input guards/observer failures still abort.",
                summaries=trials.GroupBy(t=>new{t.phase,t.requestedHoldMs,t.classification}).Select(g=>new{g.Key.phase,g.Key.requestedHoldMs,g.Key.classification,count=g.Count()}).ToArray()},
            lowLevelObserverEnabled=false,lowLevelObserverNote="Disabled to avoid UI-thread low-level hook blocking SendInput. Native queue/window hooks and call QPC are separately observed.",
            holdTiming="Requested hold timer starts after SendInput down returns. Call bracket includes down call time; DOM event interval and native queue times are separate measurements, not physical device timing.",
            inputGuard=keyboardTransitionKey==null?"Explicit ARM file plus own foreground, own hit window and stationary cursor. Abort first failure. Setup JS is never counted as input success.":"Fresh one-key comparison. Outcome failures retained while the next distinct trial restores its starting task. External input/foreground/observer failures abort. No failed click replay.",
            memoryAssessment="Samples only, no leak verdict. Host samples include bounded retained diagnostic rows/trials and serializer allocations. WebView process samples are separate. Synthetic stream overlap must be read from conversationMutationTimes, not server delta counts.",
            lastGeometry=lastGeometry,geometryFailure=geometryFailure,
            requestedIntervals=holdIntervals,shuffleSeed=shuffleSeed,minimumClickStartGapMs=clickGapMs,planned=PlannedClicks,attempted=trials.Count,successful=trials.Count(t=>t.success),trials=trials,
            nativeCallbackCoverage=nativeRows.GroupBy(r=>new{r.pid,r.tid,r.hwnd,r.layer,r.message}).Select(g=>new{g.Key.pid,g.Key.tid,g.Key.hwnd,g.Key.layer,g.Key.message,count=g.Count()}).ToArray(),
            nativeTraceComplete=nativeTraceEnabled?(bool?)traceComplete:null,nativeRows=nativeRows,nativeRowsOmitted=nativeRowsOmitted,nativeStartError=nativeTraceEnabled?(int?)nativeStartResult:null,nativeTargets=nativeTargets,nativeTargetErrors=nativeTargetErrors,nativeDrainErrors=nativeDrainErrors,nativeBeforeStop=beforeStop,nativeAfterStop=afterStop,windows=windows,memory=memory,ownedProcessIds=ownedPids.ToArray()};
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
            VerifyRequestedRuntime();
            var appliedField=typeof(DesktopWindow).GetField("hostInputProcessingApplied",Private);
            if(appliedField==null)throw new InvalidOperationException("Product host does not expose applied input compatibility state");
            hostInputProcessingApplied=Convert.ToBoolean(appliedField.GetValue(form));
            if(hostInputProcessingApplied!=hostInputProcessingRequested)throw new InvalidOperationException("Requested/applied host input processing mismatch; no input sent");
            externalDropBeforeProbe=view.AllowExternalDrop;baseAllowDropBeforeProbe=((Control)view).AllowDrop;
            if(nativeDropBridgeProbe){view.AllowExternalDrop=false;((Control)view).AllowDrop=true;}
            if(externalDropDisabledOnly){view.AllowExternalDrop=false;if(((Control)view).AllowDrop!=baseAllowDropBeforeProbe)throw new InvalidOperationException("External-only probe unexpectedly changed base AllowDrop");}
            await Js(File.ReadAllText(Path.Combine(output,"product-short-click-native.js")));
            if(keyboardTransitionKey!=null)await Js("productClickAudit.configureKeyboardTransition("+Quote(keyboardTransitionKey)+")");
            if(acceptInternalNoopDrop)await Js("productClickAudit.configureNoopDropProbe(true)");
            await Js("productClickAudit.setup("+Quote(ids[0])+")");
            await Wait(async delegate {var s=Decode(await Js("productClickAudit.setupState()"));if(s["error"]!=null)throw new InvalidOperationException(Convert.ToString(s["error"]));return Convert.ToBoolean(s["done"]);},"Initial isolated task selection");
            form.Show();ShowWindow(Handle,4);
            File.WriteAllText(Path.Combine(output,"ready.json"),json.Serialize(new{pid=Process.GetCurrentProcess().Id,hwnd=Handle.ToInt64(),title=form.Text,startSignal=Path.Combine(output,"start.signal"),waitSeconds=180,planned=PlannedClicks}));
            await Wait(()=>Task.FromResult(File.Exists(Path.Combine(output,"start.signal"))&&GetForegroundWindow()==Handle),"ARM or owned foreground missing; no input sent",1800);
            if(!GetCursorPos(out originalCursor))throw new Win32Exception(Marshal.GetLastWin32Error(),"Cannot read cursor");
            if(nativeTraceEnabled){
                nativeStartResult=keyboardTransitionKey!=null?AxTraceStartKeys(Handle,300000,0,1):AxTraceStart(Handle,300000,0);traceStarted=nativeStartResult==0;
                if(!traceStarted)throw new Win32Exception(nativeStartResult,"Native observation unavailable");
                Discover();AxTraceStatus(out beforeStop);
                if(beforeStop.active==0||beforeStop.hooks==0||beforeStop.failures!=0||beforeStop.threadLimit!=0)throw new InvalidOperationException("Native observer incomplete");
            }else Discover();
            SampleMemory("before");
            if(keyboardTransitionKey!=null)await RunKeyboardTransition();
            else {
            if(regressionChecksRequested)for(regressionRound=1;regressionRound<=regressionRepeats;regressionRound++)await RunRegressions();
            regressionRound=0;
            int pair=0;
            var random=shuffleSeed.HasValue?new Random(shuffleSeed.Value):null;
            for(int round=0;round<perInterval;round++){
              var roundHolds=(int[])holdIntervals.Clone();
              if(random!=null)for(int i=roundHolds.Length-1;i>0;i--){int j=random.Next(i+1);int swap=roundHolds[i];roundHolds[i]=roundHolds[j];roundHolds[j]=swap;}
              foreach(int hold in roundHolds) {
                string id=ids[(++pair)%2];
                await RunTrial("selection",id,"#sessions [data-session-id='"+id+"'] .session-title-button",id,hold);
                await RunTrial("new_task","new-chat","#new-chat",id,hold);
                await RunTrial("folder_cancel","folder-cancel","#folder-dialog button[value='cancel']",id,hold);
                await RunTrial("settings_open","settings-open","#settings-open",id,hold);
                await RunTrial("settings_close","settings-close","#settings-close",id,hold);
              }
              SampleMemory("round_"+(round+1));
            }
            }
            await Task.Delay(1000);SampleMemory("after_settled");complete=true;resultCode=trials.All(t=>t.success)?0:1;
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
