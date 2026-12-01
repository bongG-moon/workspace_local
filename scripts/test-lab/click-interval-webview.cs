// Isolated actual WebView2 + browser-protocol input. No Windows mouse injection.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed class ClickIntervalWebView : Form {
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true,ExactSpelling=true)] static extern IntPtr CreateWaitableTimerExW(IntPtr attributes,string name,uint flags,uint access);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool SetWaitableTimer(IntPtr timer,ref long dueTime,int period,IntPtr callback,IntPtr argument,bool resume);
    [DllImport("kernel32.dll",SetLastError=true)] static extern uint WaitForSingleObject(IntPtr handle,uint milliseconds);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    sealed class Trial {
        public int index, requestedHoldMs, counterBefore, counterAfter;
        public bool success, timingWithinFiveMs, downAckOverrun, trusted;
        public long downCallQpc, upCallQpc;
        public double callHoldMs, downAckMs;
        public double? domHoldMs, callbackHoldMs;
        public string error;
        public object[] events;
    }
    readonly string output;
    readonly int perInterval;
    readonly WebView2 view = new WebView2 { Dock=DockStyle.Fill };
    readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength=16*1024*1024 };
    readonly List<Trial> trials = new List<Trial>();
    readonly List<object> memory = new List<object>();
    readonly HashSet<int> ownedPids = new HashSet<int>();
    string runtime, error;
    bool complete;
    int resultCode=1;
    [STAThread] static int Main(string[] args) {
        if(args.Length!=2)return 2;
        int count;
        if(!Int32.TryParse(args[1],out count)||count<1||count>100)return 2;
        Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
        using(var form=new ClickIntervalWebView(args[0],count)){Application.Run(form);return form.resultCode;}
    }
    protected override bool ShowWithoutActivation { get { return true; } }
    protected override CreateParams CreateParams { get {var cp=base.CreateParams;cp.ExStyle|=0x08000000|0x00000080;return cp;} }
    ClickIntervalWebView(string output,int count) {
        this.output=Path.GetFullPath(output);perInterval=count;
        Text="AX isolated WebView interval matrix";ClientSize=new Size(800,500);
        StartPosition=FormStartPosition.Manual;Location=new Point(-16000,-16000);
        ShowInTaskbar=false;Opacity=0;Controls.Add(view);
        Shown+=async delegate { await Run(); };
    }
    static double Ms(long ticks) { return ticks*1000.0/Stopwatch.Frequency; }
    Task HoldUntil(long start,int milliseconds) {
        return Task.Run(delegate {
            IntPtr timer=CreateWaitableTimerExW(IntPtr.Zero,null,2,0x00100002); // unnamed, high resolution, SYNCHRONIZE | TIMER_MODIFY_STATE
            if(timer==IntPtr.Zero)throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error(),"High resolution local timer unavailable; no coarse fallback");
            try {
                double remaining=milliseconds-Ms(Stopwatch.GetTimestamp()-start);
                if(remaining<=0)return;
                long due=-Math.Max(1,(long)Math.Ceiling(remaining*10000));
                if(!SetWaitableTimer(timer,ref due,0,IntPtr.Zero,IntPtr.Zero,false))throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error(),"Cannot arm local timer");
                if(WaitForSingleObject(timer,10000)!=0)throw new InvalidOperationException("Local hold timer did not signal");
            } finally {CloseHandle(timer);}
        });
    }
    async Task<T> Deadline<T>(Task<T> operation) {
        if(await Task.WhenAny(operation,Task.Delay(10000))!=operation)throw new TimeoutException("WebView command deadline");
        return await operation;
    }
    Task<string> Mouse(bool down) {
        return view.CoreWebView2.CallDevToolsProtocolMethodAsync("Input.dispatchMouseEvent",json.Serialize(new {
            type=down?"mousePressed":"mouseReleased",x=150,y=100,button="left",buttons=down?1:0,clickCount=1,pointerType="mouse"
        }));
    }
    static double Percentile(IEnumerable<double> values,double fraction) {
        double[] sorted=values.OrderBy(x=>x).ToArray();
        return sorted.Length==0?Double.NaN:sorted[Math.Max(0,(int)Math.Ceiling(fraction*sorted.Length)-1)];
    }
    object Distribution(IEnumerable<double?> values) {
        double[] selected=values.Where(x=>x.HasValue).Select(x=>x.Value).ToArray();
        return selected.Length==0?null:new {count=selected.Length,min=selected.Min(),median=Percentile(selected,.5),p95=Percentile(selected,.95),max=selected.Max()};
    }
    object Summaries() {
        return new[]{30,40,50,60,70,80}.Select(hold=>{
            var rows=trials.Where(t=>t.requestedHoldMs==hold).ToArray();
            return new {requestedHoldMs=hold,planned=perInterval,attempted=rows.Length,successful=rows.Count(t=>t.success),
                timingWithinFiveMs=rows.Count(t=>t.timingWithinFiveMs),ackOverruns=rows.Count(t=>t.downAckOverrun),
                domHoldMs=Distribution(rows.Select(t=>t.domHoldMs)),callHoldMs=Distribution(rows.Select(t=>(double?)t.callHoldMs)),
                callbackHoldMs=Distribution(rows.Select(t=>t.callbackHoldMs)),downAckMs=Distribution(rows.Select(t=>(double?)t.downAckMs))};
        }).ToArray();
    }
    void Save() {
        var report=new {format=1,passed=error==null&&complete&&trials.Count==6*perInterval&&trials.All(t=>t.success),complete=complete,error=error,
            scope="Browser protocol through actual isolated WebView2 fixed page. Not Windows WM_MOUSE, physical input, product task workflow, notification activation or Claude execution.",
            timing="No CDP timestamp supplied. Unnamed process-local high-resolution waitable timer starts with down call; up waits for both down acknowledgement and timer. No system timer-resolution or Windows setting change. Slow acknowledgement can extend hold and is flagged. DOM event timestamps, callback times and call QPC are reported separately.",
            sampleDesign="Balanced seeded six-duration blocks, 1000ms minimum down-call start spacing, same fixed page and target; no JS query between down and up.",
            pageState="Visible offscreen non-activating host with opacity zero; browser protocol input bypasses HWND routing.",
            runtime=runtime,sdk=FileVersionInfo.GetVersionInfo(typeof(CoreWebView2).Assembly.Location).FileVersion,
            qpcFrequency=Stopwatch.Frequency,plannedPerInterval=perInterval,plannedTotal=6*perInterval,
            completedClicks=trials.Count,successfulClicks=trials.Count(t=>t.success),intervals=Summaries(),trials=trials,memory=memory,
            observedOwnedProcessIds=ownedPids.ToArray(),build=json.DeserializeObject(File.ReadAllText(Path.Combine(output,"matrix-build.json")))};
        string target=Path.Combine(output,"webview-matrix.json"),temporary=target+".tmp";
        File.WriteAllText(temporary,json.Serialize(report));
        if(File.Exists(target))File.Replace(temporary,target,null);else File.Move(temporary,target);
    }
    void SampleMemory(string phase) {
        var rows=new List<object>();
        ownedPids.Add(Process.GetCurrentProcess().Id);
        foreach(var info in view.CoreWebView2.Environment.GetProcessInfos())ownedPids.Add(info.ProcessId);
        foreach(int pid in ownedPids)try {using(var p=Process.GetProcessById(pid)){rows.Add(new {pid=pid,host=pid==Process.GetCurrentProcess().Id,privateBytes=p.PrivateMemorySize64,workingSet=p.WorkingSet64,handles=p.HandleCount});}}catch(ArgumentException){}
        memory.Add(new {phase=phase,qpc=Stopwatch.GetTimestamp(),managedBytes=GC.GetTotalMemory(false),processes=rows});
    }
    async Task Run() {
        try {
            var environment=await CoreWebView2Environment.CreateAsync(null,Path.Combine(output,"profile"));
            await view.EnsureCoreWebView2Async(environment);runtime=environment.BrowserVersionString;
            var navigation=new TaskCompletionSource<bool>();
            EventHandler<CoreWebView2NavigationCompletedEventArgs> handler=delegate(object s,CoreWebView2NavigationCompletedEventArgs e){if(e.IsSuccess)navigation.TrySetResult(true);else navigation.TrySetException(new InvalidOperationException("Navigation failed"));};
            view.CoreWebView2.NavigationCompleted+=handler;
            try {
                view.CoreWebView2.NavigateToString(@"<!doctype html><meta charset='utf-8'><style>body{font:20px sans-serif}button{position:fixed;left:40px;top:60px;width:220px;height:80px}</style><p>Independent fixed-page input test</p><button id='test'>Click test</button><script>
window.testCount=0;window.testEvents=[];window.eventDrops=0;
for(const kind of ['pointerdown','mousedown','pointerup','mouseup','click'])window.addEventListener(kind,e=>{if(e.button!==0)return;if(testEvents.length>=32){eventDrops++;return;}testEvents.push({kind,eventTime:e.timeStamp,observedMs:performance.now(),trusted:e.isTrusted,button:e.button,buttons:e.buttons,x:e.clientX,y:e.clientY,target:e.target.id});},{capture:true,passive:true});
document.getElementById('test').onclick=()=>{testCount++;document.querySelector('p').textContent='count '+testCount};
window.takeTest=()=>({count:testCount,events:testEvents.splice(0),dropped:eventDrops,now:performance.now(),hidden:document.hidden,focused:document.hasFocus()});
</script>");
                await Deadline(navigation.Task);
            }finally{view.CoreWebView2.NavigationCompleted-=handler;}
            string hit=await Deadline(view.CoreWebView2.ExecuteScriptAsync("document.elementFromPoint(150,100)?.id"));
            if(json.Deserialize<string>(hit)!="test")throw new InvalidOperationException("Fixed target not hit-testable");
            var schedule=new List<int>();var random=new Random(30802026);
            for(int block=0;block<perInterval;block++){
                var holds=new[]{30,40,50,60,70,80};
                for(int i=holds.Length-1;i>0;i--){int j=random.Next(i+1),temp=holds[i];holds[i]=holds[j];holds[j]=temp;}
                schedule.AddRange(holds);
            }
            SampleMemory("before");Save();int previousCount=0;
            for(int i=0;i<schedule.Count;i++){
                var trial=new Trial{index=i+1,requestedHoldMs=schedule[i],counterBefore=previousCount};
                bool releaseNeeded=false;Exception failure=null;
                try {
                    trial.downCallQpc=Stopwatch.GetTimestamp();
                    Task holdTimer=HoldUntil(trial.downCallQpc,trial.requestedHoldMs);
                    releaseNeeded=true;
                    Task<string> down=Mouse(true);
                    Task<double> acknowledgement=MeasureAck(down,trial.downCallQpc);
                    // Preserve CDP processing order without adding the whole
                    // requested hold AFTER waiting for acknowledgement.
                    await Task.WhenAll(acknowledgement,holdTimer);
                    trial.downAckMs=await acknowledgement;
                    trial.downAckOverrun=trial.downAckMs>trial.requestedHoldMs;
                    trial.upCallQpc=Stopwatch.GetTimestamp();
                    await Deadline(Mouse(false));releaseNeeded=false;
                    trial.callHoldMs=Ms(trial.upCallQpc-trial.downCallQpc);
                    var value=json.Deserialize<Dictionary<string,object>>(await Deadline(view.CoreWebView2.ExecuteScriptAsync("takeTest()")));
                    trial.counterAfter=Convert.ToInt32(value["count"]);
                    trial.events=((System.Collections.IEnumerable)value["events"]).Cast<object>().ToArray();
                    var rows=trial.events.Cast<Dictionary<string,object>>().ToArray();
                    var pd=rows.Where(r=>(string)r["kind"]=="pointerdown").ToArray();
                    var pu=rows.Where(r=>(string)r["kind"]=="pointerup").ToArray();
                    if(pd.Length==1&&pu.Length==1){trial.domHoldMs=Convert.ToDouble(pu[0]["eventTime"])-Convert.ToDouble(pd[0]["eventTime"]);trial.callbackHoldMs=Convert.ToDouble(pu[0]["observedMs"])-Convert.ToDouble(pd[0]["observedMs"]);}
                    trial.trusted=rows.All(r=>Convert.ToBoolean(r["trusted"]));
                    trial.timingWithinFiveMs=trial.domHoldMs.HasValue&&Math.Abs(trial.domHoldMs.Value-trial.requestedHoldMs)<=5;
                    trial.success=trial.counterAfter==previousCount+1&&Convert.ToInt32(value["dropped"])==0&&trial.trusted
                        &&rows.Length==5&&new[]{"pointerdown","mousedown","pointerup","mouseup","click"}.All(k=>rows.Count(r=>(string)r["kind"]==k)==1)
                        &&rows.All(r=>(string)r["target"]=="test")&&trial.domHoldMs.HasValue&&trial.domHoldMs.Value>=0;
                    previousCount=trial.counterAfter;
                    if(!trial.success)trial.error="Expected exactly one trusted down/up/click sequence and one callback";
                }catch(Exception e){trial.error=e.GetType().Name+": "+e.Message;failure=e;}
                if(releaseNeeded)try{await Deadline(Mouse(false));}catch(Exception e){trial.error+="; release: "+e.Message;}
                trials.Add(trial);
                if((i+1)%60==0)SampleMemory("after_"+(i+1));
                Save();
                if(failure!=null)throw failure;
                if(!trial.success)throw new InvalidOperationException("Input outcome mismatch; no recovery counted");
                double elapsed=Ms(Stopwatch.GetTimestamp()-trial.downCallQpc);
                if(elapsed<1000)await Task.Delay((int)Math.Ceiling(1000-elapsed));
            }
            GC.Collect();GC.WaitForPendingFinalizers();GC.Collect();SampleMemory("after_gc");complete=true;resultCode=0;
        }catch(Exception e){error=e.GetType().Name+": "+e.Message;}
        finally {try{Save();}finally{view.Dispose();Close();}}
    }
    async Task<double> MeasureAck(Task<string> task,long started) {await Deadline(task);return Ms(Stopwatch.GetTimestamp()-started);}
}
