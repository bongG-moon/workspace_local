// Real Windows SendInput into an isolated WebView2 fixed page. Not real Claude/app workflow evidence.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
internal sealed class TraceNativeLive : Form {
    [StructLayout(LayoutKind.Sequential)] struct PointNative { public int x,y; }
    [StructLayout(LayoutKind.Sequential)] struct Mouse {public int x,y;public uint data,flags,time;public UIntPtr extra;}
    [StructLayout(LayoutKind.Sequential)] struct Input {public uint type;public Mouse mouse;}
    [DllImport("user32.dll",SetLastError=true)] static extern uint SendInput(uint n,Input[] input,int size);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr hwnd,int command);
    [DllImport("user32.dll")] static extern bool SetCursorPos(int x,int y);
    [DllImport("user32.dll")] static extern bool GetCursorPos(out PointNative point);
    readonly string output;
    readonly bool memoryOnly;
    readonly bool waitForStartFile;
    readonly WebView2 view=new WebView2{Dock=DockStyle.Fill};
    readonly JavaScriptSerializer json=new JavaScriptSerializer{MaxJsonLength=16*1024*1024};
    readonly List<object> actions=new List<object>(), memory=new List<object>();
    ClickTraceSession trace; int code=1; IntPtr beforeForeground; PointNative beforeCursor;
    [STAThread] static int Main(string[] args){if(args.Length<1||args.Length>2)return 2;Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);using(var form=new TraceNativeLive(args[0],args.Length==2&&args[1]=="memory",args.Length==2&&args[1]=="armed")){Application.Run(form);return form.code;}}
    protected override bool ShowWithoutActivation {get{return memoryOnly;}}
    TraceNativeLive(string output,bool memoryOnly,bool waitForStartFile){this.output=Path.GetFullPath(output);this.memoryOnly=memoryOnly;this.waitForStartFile=waitForStartFile;beforeForeground=GetForegroundWindow();GetCursorPos(out beforeCursor);Text="AX isolated short click test";ClientSize=new Size(800,500);StartPosition=FormStartPosition.Manual;Location=memoryOnly?new Point(-16000,-16000):new Point(50,50);if(memoryOnly){Opacity=0;ShowInTaskbar=false;}Controls.Add(view);Shown+=async delegate{await Run();};}
    void MouseButton(bool down){var input=new Input{type=0,mouse=new Mouse{flags=down?2u:4u,extra=new UIntPtr(0x41584354)}};if(SendInput(1,new[]{input},Marshal.SizeOf(typeof(Input)))!=1)throw new InvalidOperationException("SendInput failed");}
    void SampleMemory(string phase){
        var processes=new List<object>();var pids=new HashSet<int>{Process.GetCurrentProcess().Id};
        foreach(var info in view.CoreWebView2.Environment.GetProcessInfos())pids.Add(info.ProcessId);
        foreach(int pid in pids)try{using(var p=Process.GetProcessById(pid)){processes.Add(new{pid=pid,host=pid==Process.GetCurrentProcess().Id,privateBytes=p.PrivateMemorySize64,workingSet=p.WorkingSet64,handles=p.HandleCount,cpuMs=p.TotalProcessorTime.TotalMilliseconds});}}catch(ArgumentException){}
        memory.Add(new{phase=phase,qpc=Stopwatch.GetTimestamp(),managedBytes=GC.GetTotalMemory(false),processes=processes});
    }
    async Task Run(){
        string error=null;int succeeded=0,notificationFocusChanges=0;bool complete=false;
        try{
            var env=await CoreWebView2Environment.CreateAsync(null,Path.Combine(output,"profile"));
            await view.EnsureCoreWebView2Async(env);
            Environment.SetEnvironmentVariable("AX_CLICK_TRACE_DIR",output);
            Environment.SetEnvironmentVariable("AX_CLICK_TRACE_MODE","detail");
            if(memoryOnly)trace=await ClickTraceSession.Attach(this,view);
            var loaded=new TaskCompletionSource<bool>();view.CoreWebView2.NavigationCompleted+=delegate{loaded.TrySetResult(true);};
            view.CoreWebView2.NavigateToString("<!doctype html><meta charset=utf-8><style>button{position:fixed;left:40px;top:60px;width:220px;height:80px}body{font:20px sans-serif}</style><p>독립 WebView 입력 검증</p><button id='new-chat'>클릭 테스트</button><script>window.testCount=0;document.querySelector('button').onclick=()=>{testCount++;document.querySelector('p').textContent='count '+testCount}</script>");
            if(await Task.WhenAny(loaded.Task,Task.Delay(10000))!=loaded.Task)throw new TimeoutException("Navigation");
            if(memoryOnly){
                SampleMemory("warmup_start");
                for(int i=0;i<500;i++){
                    string value=await view.CoreWebView2.ExecuteScriptAsync("(()=>{const b=document.querySelector('button');for(let i=0;i<100;i++){b.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,button:0,buttons:1,pointerId:1}));b.dispatchEvent(new PointerEvent('pointerup',{bubbles:true,button:0,buttons:0,pointerId:1}));}const r=AXClickTrace.take();return {count:r.events.length,dropped:r.dropped,active:r.active,listeners:r.listeners};})()");
                    var report=json.Deserialize<Dictionary<string,object>>(value);
                    if(Convert.ToInt32(report["count"])>2048)throw new InvalidOperationException("DOM buffer exceeded bound");
                    if((i+1)%20==0)SampleMemory("after_"+(i+1));
                    await Task.Delay(50);
                }
                await view.CoreWebView2.ExecuteScriptAsync("document.querySelector('button').dispatchEvent(new PointerEvent('pointerup',{bubbles:true,button:0,buttons:0,pointerId:1}));");
                var stop=typeof(ClickTraceSession).GetMethod("StopAsync",System.Reflection.BindingFlags.Instance|System.Reflection.BindingFlags.NonPublic);
                await (Task)stop.Invoke(trace,null);trace=null;
                string stopped=await view.CoreWebView2.ExecuteScriptAsync("AXClickTrace.take()");
                var state=json.Deserialize<Dictionary<string,object>>(stopped);
                if(Convert.ToBoolean(state["active"])||Convert.ToInt32(state["listeners"])!=0)throw new InvalidOperationException("DOM observer did not stop");
                var reloaded=new TaskCompletionSource<bool>();
                System.EventHandler<CoreWebView2NavigationCompletedEventArgs> done=delegate{reloaded.TrySetResult(true);};
                view.CoreWebView2.NavigationCompleted+=done;
                try{view.CoreWebView2.NavigateToString("<!doctype html><p>after stop</p>");if(await Task.WhenAny(reloaded.Task,Task.Delay(5000))!=reloaded.Task)throw new TimeoutException("Reload after stop");}
                finally{view.CoreWebView2.NavigationCompleted-=done;}
                if(json.Deserialize<string>(await view.CoreWebView2.ExecuteScriptAsync("typeof AXClickTrace"))!="undefined")throw new InvalidOperationException("Observer reinstalled after stop");
                await Task.Delay(2000);GC.Collect();GC.WaitForPendingFinalizers();GC.Collect();SampleMemory("final_after_gc");
                complete=true;code=0;return;
            }
            Show();ShowWindow(Handle,4);
            string signal=Path.Combine(output,"run-input.signal");
            File.WriteAllText(Path.Combine(output,"ready-for-foreground.json"),json.Serialize(new{pid=Process.GetCurrentProcess().Id,hwnd=Handle.ToInt64(),title=Text,maximumWaitSeconds=120,signal=waitForStartFile?signal:null}));
            for(int wait=0;wait<480&&(GetForegroundWindow()!=Handle||(waitForStartFile&&!File.Exists(signal)));wait++)await Task.Delay(250);
            if(GetForegroundWindow()!=Handle)throw new InvalidOperationException("Test window could not become foreground; no input sent");
            if(waitForStartFile&&!File.Exists(signal))throw new InvalidOperationException("Explicit start signal missing; no input sent");
            trace=await ClickTraceSession.Attach(this,view);
            await view.CoreWebView2.ExecuteScriptAsync(File.ReadAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"dom-audit.js")));
            view.Focus();await Task.Delay(500);
            var point=view.PointToScreen(new Point(150,100));
            if(!SetCursorPos(point.X,point.Y))throw new InvalidOperationException("Cannot position test pointer; no input sent");
            PointNative verified;if(!GetCursorPos(out verified))throw new InvalidOperationException("Cannot read test pointer; no input sent");
            if(verified.x!=point.X||verified.y!=point.Y)throw new InvalidOperationException("Pointer coordinate mismatch; no input sent");
            SampleMemory("warmup_start");
            var holds=new List<int>();for(int i=0;i<100;i++)holds.Add(60);for(int i=0;i<30;i++){holds.Add(150);holds.Add(300);}
            // Reproducible shuffle: hold duration is the only changing fixed-page condition.
            var random=new Random(914);for(int i=holds.Count-1;i>0;i--){int j=random.Next(i+1);int t=holds[i];holds[i]=holds[j];holds[j]=t;}
            for(int i=0;i<260;i++){
                long tick=Stopwatch.GetTimestamp();bool notification=i>=holds.Count;int hold=notification?60:holds[i];
                if(GetForegroundWindow()!=Handle)throw new InvalidOperationException("Foreign foreground change; remaining inputs aborted");
                PointNative cursor;GetCursorPos(out cursor);if(cursor.x!=point.X||cursor.y!=point.Y)throw new InvalidOperationException("External pointer movement; remaining inputs aborted");
                WorkspaceNotificationCard card=null;
                try {
                if(notification){card=new WorkspaceNotificationCard(new string('a',64),"completed","Diagnostic","Diagnostic","",delegate{});card.Present(Handle);if(GetForegroundWindow()!=Handle){notificationFocusChanges++;throw new InvalidOperationException("Notification changed foreground; no click sent");}}
                if(GetForegroundWindow()!=Handle)throw new InvalidOperationException("Foreground changed before down; no input sent");
                long down=Stopwatch.GetTimestamp(),up=0;bool held=false;
                try{MouseButton(true);held=true;await Task.Delay(hold);}finally{if(held){up=Stopwatch.GetTimestamp();MouseButton(false);}}
                await Task.Delay(250);
                int count=json.Deserialize<int>(await view.CoreWebView2.ExecuteScriptAsync("window.testCount"));
                bool pass=count==succeeded+1;if(pass)succeeded=count;
                actions.Add(new{index=i+1,requestedHoldMs=hold,actualHoldMs=(up-down)*1000.0/Stopwatch.Frequency,downCallQpc=down,upCallQpc=up,
                    notification=notification,foregroundAtCheck=GetForegroundWindow()==Handle,success=pass,count=count});
                } finally { if(card!=null){card.Finish(false);card.Dispose();} }
                if((i+1)%20==0)SampleMemory("after_"+(i+1));
                double elapsed=(Stopwatch.GetTimestamp()-tick)*1000.0/Stopwatch.Frequency;
                await Task.Delay(Math.Max(0,1000-(int)elapsed));
            }
            complete=true;GC.Collect();GC.WaitForPendingFinalizers();GC.Collect();SampleMemory("final_after_gc");
            code=succeeded==260&&notificationFocusChanges==0?0:1;
        }catch(Exception e){error=e.GetType().Name+": "+e.Message;}
        finally{
            if(trace!=null)trace.Dispose();
            File.WriteAllText(Path.Combine(output,"live-result.json"),json.Serialize(new{passed=code==0,complete=complete,error=error,succeeded=succeeded,
                notificationFocusChanges=notificationFocusChanges,actions=actions,memory=memory,
                memoryOnly=memoryOnly,scope=memoryOnly?"Actual WebView2 environment process memory, 100000 synthetic DOM events, bounded observer drains and stop. No Windows mouse input." : "Real SendInput, actual WebView2 fixed page and current production notification class. No Claude, real task switching or user mouse trial."}));
            if(!memoryOnly&&GetForegroundWindow()==Handle){SetCursorPos(beforeCursor.x,beforeCursor.y);if(beforeForeground!=IntPtr.Zero)SetForegroundWindow(beforeForeground);}
            Close();
        }
    }
}
