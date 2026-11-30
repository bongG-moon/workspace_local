using System;
using System.Collections.Generic;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal sealed class FakeRawApi : IClickRawMouseApi, IClickFocusSampleApi
{
    internal List<ClickRawRegistration> Rows = new List<ClickRawRegistration>();
    internal List<ClickRawRegistration> Writes = new List<ClickRawRegistration>();
    internal bool QueryFail, RegisterFail, RemoveFail, Foreground = true, ReadFail, IgnoreRemove;
    internal int Queries, Reads, Contexts, Releases, FocusCalls, FocusRevision;
    internal bool InWeb = true;
    internal ushort Flags;
    internal int? Tick;
    public bool Registrations(out ClickRawRegistration[] rows, out int error)
    { Queries++; rows = Rows.ToArray(); error = QueryFail ? 5 : 0; return !QueryFail; }
    public bool Register(ClickRawRegistration row, out int error)
    {
        Writes.Add(row); bool remove = row.Flags == 1;
        error = (remove ? RemoveFail : RegisterFail) ? 5 : 0;
        if (error != 0) return false;
        if (!remove || !IgnoreRemove) Rows.Clear();
        if (!remove) Rows.Add(row);
        return true;
    }
    public bool InForeground(IntPtr owner) { return Foreground; }
    public bool ReadButtons(IntPtr input, out ushort flags, out int error)
    { Reads++; flags = Flags; error = ReadFail ? 6 : 0; return !ReadFail; }
    public object Context(IntPtr owner, IntPtr view) { Contexts++; return new { receiver = owner.ToInt64(), view = view.ToInt64(), pointerInWebView = InWeb, windowUnderPointer = new { inApp = true } }; }
    public object FocusContext(IntPtr owner,out string signature) { FocusCalls++;signature="focus:"+FocusRevision;return new{available=true,revision=FocusRevision}; }
    public int MessageTime() { return Tick ?? Environment.TickCount; }
    public void ReleaseBuffer() { Releases++; }
}

internal static class NativeInputTest
{
    private static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 16777216 };
    private static int passed;
    private static void Check(bool value, string label) { if (!value) throw new Exception(label); }
    private static void Pass(string label) { passed++; Console.WriteLine("PASS " + label); }
    private static Dictionary<string,object> Map(object value) { return Json.Deserialize<Dictionary<string,object>>(Json.Serialize(value)); }
    private static Dictionary<string,object> Raw(ClickRawMouseObserver observer) { return (Dictionary<string,object>)Map(observer.Snapshot())["rawInput"]; }
    private static object Get(object value, string name) { return value.GetType().GetField(name, BindingFlags.Instance | BindingFlags.NonPublic).GetValue(value); }
    private static void Set(object value, string name, object data) { value.GetType().GetField(name, BindingFlags.Instance | BindingFlags.NonPublic).SetValue(value,data); }
    private static Task Call(object value,string name) { return (Task)value.GetType().GetMethod(name,BindingFlags.Instance | BindingFlags.NonPublic).Invoke(value,null); }
    private static readonly IntPtr Window = new IntPtr(42);
    private sealed class Events
    {
        internal List<string> Kinds = new List<string>();
        internal List<object> Details = new List<object>();
        internal void Add(string kind, object detail) { Kinds.Add(kind); Details.Add(detail); }
    }
    private sealed class Fixture : IDisposable
    {
        internal readonly Form Owner = new Form();
        internal readonly FakeRawApi RawApi = new FakeRawApi();
        internal readonly ClickDiagnosticPanel Panel;
        internal bool Ready = true, Recording, HasRecording, HoldStart, HoldCoverage;
        internal string Session = "", StartScript;
        internal int PaddingLength, PointerDown, PointerUp, CoverageCalls, InFlight, MaximumInFlight;
        internal TaskCompletionSource<string> Pending, CoveragePending;
        internal string Coverage() { return Json.Serialize(new {diagnosticVersion="click-5",ready=Ready,sessionId=Session,hasRecording=HasRecording,recording=Recording,pointerDown=PointerDown,pointerUp=PointerUp,clicks=PointerUp,testHandlerCount=0,testFrameCount=0}); }
        internal string Snapshot() { return Json.Serialize(new { diagnosticVersion="click-5",ready=Ready,sessionId=Session,hasRecording=HasRecording,recording=Recording,events=new object[0],eventCount=0,testCount=0,stressPayload=new string('x',PaddingLength) }); }
        internal async Task<string> Execute(string script)
        {
            InFlight++;MaximumInFlight=Math.Max(MaximumInFlight,InFlight);
            try {
            if(script.Contains("d.coverage()")) {
                CoverageCalls++;
                if(HoldCoverage){CoveragePending=new TaskCompletionSource<string>();return await CoveragePending.Task;}
                return Coverage();
            }
            if (script.Contains("d.start("))
            {
                StartScript=script;
                Session=System.Text.RegularExpressions.Regex.Match(script,"d\\.start\\(\"([^\"]+)\"").Groups[1].Value;
                if (HoldStart) { Pending=new TaskCompletionSource<string>();return await Pending.Task; }
                Recording=HasRecording=true;
            }
            if (script.Contains("d.stop(")) Recording=false;
            return Snapshot();
            } finally {InFlight--;}
        }
        internal Fixture()
        {
            var unused=Owner.Handle;
            Panel=new ClickDiagnosticPanel(Owner,delegate{return null;},delegate{return "test";},Execute,RawApi);
            Owner.Controls.Add(Panel);
            Set(Panel,"startTimeoutMs",300);Set(Panel,"retryIntervalMs",5);Set(Panel,"scriptTimeoutMs",100);
        }
        public void Dispose() { Panel.Dispose();Owner.Dispose(); }
    }
    private static async Task Until(Func<bool> condition)
    {
        for(int i=0;i<150&&!condition();i++)await Task.Delay(5);
        Check(condition(),"condition timeout");
    }
    private static async Task Run()
    {
        {
            var api=new FakeRawApi();var events=new Events();var observer=new ClickRawMouseObserver(api,events.Add);
            observer.DetailedContext=false;Check(observer.Start(Window),"lightweight start");api.Flags=3;
            observer.Observe(new IntPtr(1),IntPtr.Zero,IntPtr.Zero);observer.SampleContext(IntPtr.Zero);
            var raw=Raw(observer);var cost=(Dictionary<string,object>)raw["observerCost"];
            Check(api.Contexts==0&&api.FocusCalls==0&&observer.Down==1&&observer.Up==1&&observer.WebDown==0,"lightweight queried context or lost raw counters");
            Check(Convert.ToInt64(cost["callbackCount"])==1&&Convert.ToInt64(cost["contextCount"])==0,"lightweight observer costs invalid");
            var detail=Map(events.Details[events.Kinds.IndexOf("raw_left_down")]);var timing=(Dictionary<string,object>)detail["callbackTiming"];
            Check((string)detail["contextStatus"]=="disabled_lightweight"&&detail["context"]==null,"lightweight context misrepresented");
            Check(Convert.ToInt64(timing["exitTimestamp"])>=Convert.ToInt64(timing["entryTimestamp"])&&Convert.ToDouble(timing["costMs"])>=0,"raw timing incomplete");
            observer.Stop("test");Pass("lightweight raw counts avoid context and record callback timing");
        }
        {
            var api=new FakeRawApi();var observer=new ClickRawMouseObserver(api,delegate{});observer.DetailedContext=false;observer.Start(Window);
            api.Foreground=false;api.Flags=3;observer.Observe(new IntPtr(1),IntPtr.Zero,IntPtr.Zero);
            Check(api.Reads==0,"lightweight privacy foreground filter bypass");api.Foreground=true;observer.ForegroundChanged(true);
            api.Tick=unchecked(Environment.TickCount-1000);observer.Observe(new IntPtr(1),IntPtr.Zero,IntPtr.Zero);
            Check(api.Reads==0,"lightweight activation epoch filter bypass");observer.Stop("test");Pass("lightweight retains foreground and activation privacy filters");
        }
        using(var f=new Fixture())
        {
            var mode=(ComboBox)Get(f.Panel,"observationMode");var rawChoice=(CheckBox)Get(f.Panel,"rawObservation");mode.SelectedIndex=1;rawChoice.Checked=false;
            await Call(f.Panel,"Start");Check(!mode.Enabled&&!rawChoice.Enabled,"session mode controls still editable");
            Check(f.StartScript.Contains("\"observationMode\":\"lightweight\""),"web mode not passed");
            f.Panel.ObserveRawInput(new IntPtr(1),IntPtr.Zero);Check(f.RawApi.Writes.Count==0&&f.RawApi.Reads==0,"raw off still registers or reads");
            mode.SelectedIndex=0;rawChoice.Checked=true;
            var report=Map(await (Task<object>)Call(f.Panel,"CreateReport"));var config=(Dictionary<string,object>)report["observationConfiguration"];
            Check((int)report["schemaVersion"]==5&&(string)config["webMode"]=="lightweight"&&!(bool)config["rawInputRequested"],"session mode changed mid recording");
            var coverage=Map(typeof(ClickDiagnosticPanel).GetMethod("NativeCoverage",BindingFlags.Instance|BindingFlags.NonPublic).Invoke(f.Panel,null));
            Check((string)coverage["verdict"]=="raw_disabled_by_user","raw off labeled unavailable");
            await Call(f.Panel,"Stop");Check(mode.Enabled&&rawChoice.Enabled,"stopped mode controls locked");
            await Call(f.Panel,"Start");Check(f.StartScript.Contains("\"observationMode\":\"detailed\"")&&f.RawApi.Writes.Count==1,"replacement mode not adopted");
            Pass("raw off and observation mode are session locked and reset on new start");
        }
        using(var f=new Fixture())
        {
            ((ComboBox)Get(f.Panel,"observationMode")).SelectedIndex=1;await Call(f.Panel,"Start");f.RawApi.Flags=3;f.Panel.ObserveRawInput(new IntPtr(1),IntPtr.Zero);
            var coverage=Map(typeof(ClickDiagnosticPanel).GetMethod("NativeCoverage",BindingFlags.Instance|BindingFlags.NonPublic).Invoke(f.Panel,null));
            Check((string)coverage["verdict"]=="raw_area_not_sampled_lightweight"&&(int)coverage["rawTotalDown"]==1&&(int)coverage["rawTotalUp"]==1&&!(bool)coverage["rawAreaSampled"],"lightweight missing-area misclassified");
            Pass("lightweight coverage exposes totals without pretending web area sampled");
        }
        {
            bool enabled=true;using(var probe=new ClickHostMessageProbe(delegate{return enabled;})) {
                var message=Message.Create(Window,0x0201,IntPtr.Zero,new IntPtr(3|(4<<16)));
                for(int i=0;i<150;i++)probe.Observe(message,"fixture_host");
                enabled=false;probe.Observe(message,"fixture_host");enabled=true;probe.Observe(Message.Create(Window,0x0100,IntPtr.Zero,IntPtr.Zero),"fixture_host");
                var state=Map(probe.Snapshot());var rows=(System.Collections.ArrayList)state["events"];
                Check((int)state["count"]==150&&(int)state["discarded"]==22&&rows.Count==128,"host scope or bound incorrect");
                var row=(Dictionary<string,object>)rows[0];Check((int)row["x"]==3&&(int)row["y"]==4&&(string)state["actualBrowserChildDelivery"]=="not_observed_cross_process","host message scope overstated");
                probe.Reset();Check((int)Map(probe.Snapshot())["count"]==0,"host trace not reset");
            }
            Pass("host trace whitelists messages and reports bounded host only coverage");
        }
        {
            using(var probe=new ClickHostMessageProbe(delegate{throw new Exception("fixture observer failure");})) {
                probe.Observe(Message.Create(Window,0x0201,IntPtr.Zero,IntPtr.Zero),"fixture_host");
                Check((int)Map(probe.Snapshot())["observerErrors"]==1,"observer failure escaped or was hidden");
            }
            Pass("host observer failure is contained before native message forwarding");
        }
        using(var control=new Control())
        using(var probe=new ClickHostMessageProbe(delegate{return true;}))
        {
            var handle=control.Handle;probe.Attach(control);Check((string)Map(probe.Snapshot())["managedControlStatus"]=="attached_own_managed_control","own thread attach failed");
            control.Dispose();Check((string)Map(probe.Snapshot())["managedControlStatus"]=="control_handle_destroyed","destroyed handle remains attached");
            Pass("own process control probe detaches when managed handle is destroyed");
        }
        {
            var navigation=new ClickComparisonNavigation();const string html="<!doctype html><p>고정 비교 화면</p>";
            string uri="data:text/html;charset=utf-8;base64,"+Convert.ToBase64String(System.Text.Encoding.UTF8.GetBytes(html));
            navigation.Prepare(html);Check(!navigation.Allow("https://example.invalid/")&&!navigation.Allow("data:text/html,other"),"comparison allows arbitrary navigation");
            Check(navigation.Allow(uri)&&!navigation.Allow(uri),"exact bootstrap not single use");
            Check(navigation.Allow("about:blank"),"blank invalidation route missing");
            navigation.Prepare(html);Check(navigation.Allow("about:blank")&&!navigation.Allow(uri),"blank bootstrap left data permit reusable");
            Pass("comparison permits only exact fixed initial data URI once");
        }
        {
            var api=new FakeRawApi();var events=new Events();var observer=new ClickRawMouseObserver(api,events.Add);
            Check(observer.Start(Window)&&observer.Start(Window),"duplicate start");
            Check(api.Writes.Count==1&&api.Writes[0].Flags==0x100&&api.Writes[0].UsagePage==1&&api.Writes[0].Usage==2,"must be INPUTSINK mouse only");
            observer.Stop("test");observer.Stop("test_again");observer.Dispose();
            Check(api.Writes.Count==2&&api.Writes[1].Flags==1&&api.Writes[1].Target==IntPtr.Zero,"remove target must null");
            Check((string)Raw(observer)["cleanupStatus"]=="removed_verified"&&!(bool)Raw(observer)["ownedRegistrationUnreleased"],"cleanup confirmation");
            Check(events.Kinds.FindAll(x=>x=="raw_input_stopped").Count==1,"duplicate stop events");Pass("registration idempotence and verified scoped cleanup");
        }
        foreach(var existing in new[]{new ClickRawRegistration{UsagePage=1,Usage=2,Target=new IntPtr(99)},new ClickRawRegistration{UsagePage=1,Usage=0,Flags=0x20,Target=new IntPtr(99)}})
        {
            var api=new FakeRawApi();api.Rows.Add(existing);var observer=new ClickRawMouseObserver(api,delegate{});
            Check(!observer.Start(Window),"overwrote existing raw registration");observer.Stop("test");
            Check(api.Writes.Count==0&&api.Rows[0].Target==new IntPtr(99),"existing registration preservation");Pass("existing mouse/page registration stays untouched");
        }
        {
            var api=new FakeRawApi();api.QueryFail=true;var observer=new ClickRawMouseObserver(api,delegate{});
            Check(!observer.Start(Window)&&(string)Raw(observer)["status"]=="unavailable_registration_query"&&api.Writes.Count==0,"query unavailable");
            api.QueryFail=false;api.RegisterFail=true;Check(!observer.Start(Window)&&(string)Raw(observer)["status"]=="unavailable_registration_failed","register unavailable");
            Check(!observer.Start(IntPtr.Zero)&&(string)Raw(observer)["status"]=="unavailable_no_window","no window unavailable");Pass("unsupported observation is explicit, never no input");
        }
        {
            var api=new FakeRawApi();var events=new Events();var observer=new ClickRawMouseObserver(api,events.Add);observer.Start(Window);
            api.Flags=3;api.Foreground=false;observer.Observe(IntPtr.Zero,IntPtr.Zero,IntPtr.Zero);
            observer.Observe(new IntPtr(1),IntPtr.Zero,IntPtr.Zero);Check(api.Reads==0,"read background input");
            api.Foreground=true;observer.Observe(new IntPtr(2),IntPtr.Zero,IntPtr.Zero);Check(api.Reads==0,"read invalid code");
            api.Flags=0;observer.Observe(IntPtr.Zero,IntPtr.Zero,IntPtr.Zero);Check(api.Contexts==0,"per-move context work");
            api.Flags=1;observer.Observe(new IntPtr(1),IntPtr.Zero,IntPtr.Zero);api.Flags=2;observer.Observe(new IntPtr(1),IntPtr.Zero,IntPtr.Zero);
            Check((int)Raw(observer)["leftDown"]==1&&(int)Raw(observer)["leftUp"]==1&&api.Contexts==2,"button counts");
            var row=Map(events.Details[events.Kinds.IndexOf("raw_left_up")]);Check((string)row["inputOrigin"]=="unknown_physical_or_synthetic"&&row.ContainsKey("messageAgeMs"),"timing/origin boundary");
            observer.Stop("test");int reads=api.Reads;observer.Observe(IntPtr.Zero,IntPtr.Zero,IntPtr.Zero);Check(api.Reads==reads,"off-capture read");Pass("foreground button-only capture, no move/off-capture work");
        }
        {
            var api=new FakeRawApi();var observer=new ClickRawMouseObserver(api,delegate{});observer.Start(Window);
            api.Flags=1;api.Foreground=false;observer.Observe(new IntPtr(1),IntPtr.Zero,IntPtr.Zero);
            api.Foreground=true;observer.ForegroundChanged(true);api.Tick=unchecked(Environment.TickCount-2000);
            observer.Observe(new IntPtr(1),IntPtr.Zero,IntPtr.Zero);Check(api.Reads==0,"queued pre-activation packet was read");
            api.Tick=null;observer.Observe(new IntPtr(1),IntPtr.Zero,IntPtr.Zero);
            var counts=(Dictionary<string,object>)Raw(observer)["receiptCounts"];
            Check((int)counts["ignoredNotOwnForeground"]==1&&(int)counts["ignoredBeforeCurrentActivation"]==1&&(int)counts["acceptedButtonPackets"]==1,"receipt exclusions not distinct");
            Check(observer.WebDown==1,"accepted web position count");api.InWeb=false;api.Flags=2;observer.Observe(IntPtr.Zero,IntPtr.Zero,IntPtr.Zero);
            Check(observer.ToolbarUp==1&&observer.WebUp==0,"web/toolbar sampled area not distinct");observer.Stop("test");Pass("sink acceptance with pre-read foreground and activation-epoch privacy guards");
        }
        {
            var api=new FakeRawApi();var events=new Events();var observer=new ClickRawMouseObserver(api,events.Add);observer.Start(Window);
            for(int i=0;i<5;i++){Set(observer,"lastFocusSample",(uint)0);observer.SampleContext(IntPtr.Zero);}
            Check(events.Kinds.FindAll(x=>x=="native_focus_capture_sample").Count==1,"unchanged focus flooded events");
            api.FocusRevision++;Set(observer,"lastFocusSample",(uint)0);observer.SampleContext(IntPtr.Zero);
            Check(events.Kinds.FindAll(x=>x=="native_focus_capture_sample").Count==2,"changed focus missed");
            int calls=api.FocusCalls;api.Foreground=false;Set(observer,"lastFocusSample",(uint)0);observer.SampleContext(IntPtr.Zero);Check(api.FocusCalls==calls,"background focus metadata read");observer.Stop("test");Pass("focus/capture samples only record bounded stable-state changes");
        }
        {
            var api=new FakeRawApi();var observer=new ClickRawMouseObserver(api,delegate{});observer.Start(Window);
            api.Rows.Clear();api.Rows.Add(new ClickRawRegistration{UsagePage=1,Usage=2,Target=new IntPtr(99)});observer.Stop("test");
            Check(api.Writes.Count==1&&(string)Raw(observer)["cleanupStatus"]=="registration_replaced_or_removed","removed replacement registration");Pass("registration replacement is never removed");
        }
        {
            var api=new FakeRawApi();var observer=new ClickRawMouseObserver(api,delegate{});observer.Start(Window);api.Flags=1;observer.Observe(IntPtr.Zero,IntPtr.Zero,IntPtr.Zero);api.RemoveFail=true;observer.Stop("test");
            Check((bool)Raw(observer)["ownedRegistrationUnreleased"]&&(string)Raw(observer)["cleanupStatus"]=="unconfirmed_remove_failed","cleanup false confirmation");
            Check(!observer.Start(Window)&&!(bool)Raw(observer)["active"],"started after cleanup failure");
            Check((int)Raw(observer)["leftDown"]==0&&!(bool)Raw(observer)["registeredDuringCapture"]&&(string)Raw(observer)["status"]=="unavailable_prior_cleanup","prior capture counts leaked into new capture");api.RemoveFail=false;observer.Stop("retry");
            Check(!(bool)Raw(observer)["ownedRegistrationUnreleased"],"retry cleanup");Pass("failed cleanup remains explicit and blocks registration restart");
        }
        {
            var api=new FakeRawApi();var observer=new ClickRawMouseObserver(api,delegate{});observer.Start(Window);api.QueryFail=true;observer.Stop("test");
            Check((string)Raw(observer)["cleanupStatus"]=="unconfirmed_query_failed"&&api.Writes.Count==1,"cleanup query failure");
            api.QueryFail=false;api.IgnoreRemove=true;observer.Stop("retry");Check((string)Raw(observer)["cleanupStatus"]=="unconfirmed_still_registered","missing verification");
            api.IgnoreRemove=false;observer.Stop("retry");Pass("cleanup query and post-remove verification failures are distinct");
        }
        {
            var api=new FakeRawApi();var observer=new ClickRawMouseObserver(api,delegate{});observer.Start(Window);api.ReadFail=true;
            for(int i=0;i<4;i++)observer.Observe(IntPtr.Zero,IntPtr.Zero,IntPtr.Zero);
            Check(api.Reads==3&&!(bool)Raw(observer)["active"]&&(int)Raw(observer)["readFailures"]==3,"bounded read failures");
            Check((string)Raw(observer)["cleanupStatus"]=="removed_verified","read failure cleanup");Pass("repeated native read failure disables and cleans observer");
        }
        using(var f=new Fixture())
        {
            f.HoldStart=true;var start=Call(f.Panel,"Start");await Until(()=>f.Pending!=null);Check(f.RawApi.Writes.Count==0,"registered before confirmed web start");
            var stop=Call(f.Panel,"Stop");f.Recording=f.HasRecording=true;f.Pending.SetResult(f.Snapshot());await start;await stop;await Task.Delay(30);
            Check(f.RawApi.Writes.Count==0,"late start registered native input");Pass("cancelled/pending web startup never registers native observation");
        }
        using(var f=new Fixture())
        {
            await Call(f.Panel,"Start");await Call(f.Panel,"Start");Check(f.RawApi.Writes.Count==1,"panel duplicate start registered twice");
            await Call(f.Panel,"Stop");Check(f.RawApi.Writes.Count==2,"panel stop raw cleanup");Pass("panel confirmed startup and duplicate start share one observer");
        }
        using(var f=new Fixture())
        {
            await Call(f.Panel,"Start");f.Panel.PageChanging();await Task.Delay(20);Check(f.RawApi.Writes.Count==2,"navigation cleanup");Pass("navigation invalidation removes native observation");
        }
        using(var f=new Fixture())
        {
            await Call(f.Panel,"Start");Set(f.Panel,"maximumSessionMs",1);
            typeof(ClickDiagnosticPanel).GetMethod("Sample",BindingFlags.Instance|BindingFlags.NonPublic).Invoke(f.Panel,new object[]{null,EventArgs.Empty});
            await Task.Delay(20);Check(f.RawApi.Writes.Count==2,"deadline cleanup");Pass("automatic deadline removes native observation");
        }
        {
            var f=new Fixture();await Call(f.Panel,"Start");f.Dispose();Check(f.RawApi.Writes.Count==2,"dispose cleanup");Pass("disposing panel removes native observation");
        }
        using(var f=new Fixture())
        {
            await Call(f.Panel,"Start");f.PointerDown=4;f.PointerUp=2;
            object full=Get(f.Panel,"lastWeb");typeof(ClickDiagnosticPanel).GetMethod("ProbeCoverage",BindingFlags.Instance|BindingFlags.NonPublic).Invoke(f.Panel,null);
            await Until(()=>(string)Get(f.Panel,"latestCoverageStatus")=="complete");
            var coverage=Map(typeof(ClickDiagnosticPanel).GetMethod("NativeCoverage",BindingFlags.Instance|BindingFlags.NonPublic).Invoke(f.Panel,null));
            Check((string)coverage["verdict"]=="raw_web_not_observed"&&(bool)Get(f.Panel,"recording"),"observation gap halted recording");
            Check(Object.ReferenceEquals(full,Get(f.Panel,"lastWeb")),"compact coverage overwrote full snapshot");
            f.RawApi.Flags=1;f.Panel.ObserveRawInput(new IntPtr(1),IntPtr.Zero);
            coverage=Map(typeof(ClickDiagnosticPanel).GetMethod("NativeCoverage",BindingFlags.Instance|BindingFlags.NonPublic).Invoke(f.Panel,null));
            Check((string)coverage["verdict"]=="raw_web_observed","web raw observation not reflected");Pass("compact coverage distinguishes missing raw observation without stopping capture");
        }
        using(var f=new Fixture())
        {
            await Call(f.Panel,"Start");f.HoldCoverage=true;
            typeof(ClickDiagnosticPanel).GetMethod("ProbeCoverage",BindingFlags.Instance|BindingFlags.NonPublic).Invoke(f.Panel,null);
            await Until(()=>f.CoveragePending!=null);var mark=Call(f.Panel,"Mark");await Task.Delay(10);
            Check(!mark.IsCompleted,"user mark bypassed active coverage flight");f.HoldCoverage=false;f.CoveragePending.SetResult(f.Coverage());await mark;
            Check((bool)Get(f.Panel,"recording")&&f.MaximumInFlight==1,"coverage/mark contention invalidated or ran parallel");Pass("user mark safely follows one in-flight coverage request");
        }
        using(var f=new Fixture())
        {
            await Call(f.Panel,"Start");f.HoldCoverage=true;f.PointerDown=77;
            typeof(ClickDiagnosticPanel).GetMethod("ProbeCoverage",BindingFlags.Instance|BindingFlags.NonPublic).Invoke(f.Panel,null);
            await Until(()=>f.CoveragePending!=null);await Call(f.Panel,"Stop");
            f.HoldCoverage=false;f.CoveragePending.SetResult(f.Coverage());await Until(()=>Get(f.Panel,"cleanupSessionId")==null);
            Check(Get(f.Panel,"latestCoverage")==null,"late coverage applied after stop");await Call(f.Panel,"Start");
            Check(Get(f.Panel,"latestCoverage")==null&&(string)Get(f.Panel,"latestCoverageStatus")=="not_checked","old coverage survived new session");Pass("late coverage never updates stopped or replacement session");
        }
        using(var f=new Fixture())
        {
            await Call(f.Panel,"Start");f.HoldCoverage=true;
            typeof(ClickDiagnosticPanel).GetMethod("ProbeCoverage",BindingFlags.Instance|BindingFlags.NonPublic).Invoke(f.Panel,null);
            await Until(()=>f.CoveragePending!=null);await Task.Delay(120);await Call(f.Panel,"Mark");
            Check((bool)Get(f.Panel,"recording"),"coverage timeout/busy stopped capture");
            f.HoldCoverage=false;f.CoveragePending.SetResult(f.Coverage());await Task.Delay(20);Pass("coverage timeout and busy user action remain observation uncertainty");
        }
        using(var f=new Fixture())
        {
            await Call(f.Panel,"Start");f.RawApi.Flags=1;f.Panel.ObserveRawInput(new IntPtr(1),IntPtr.Zero);await Call(f.Panel,"Stop");
            f.Ready=false;await Call(f.Panel,"Start");
            var raw=(ClickRawMouseObserver)Get(f.Panel,"rawMouse");Check(raw.WebDown==0&&!raw.RegisteredDuringCapture,"failed replacement startup inherited old raw counts");
            Pass("new capture clears old native observation even when web startup fails");
        }
        using(var f=new Fixture())
        {
            await Call(f.Panel,"Start");f.HoldCoverage=true;
            typeof(ClickDiagnosticPanel).GetMethod("ProbeCoverage",BindingFlags.Instance|BindingFlags.NonPublic).Invoke(f.Panel,null);
            await Until(()=>f.CoveragePending!=null);await Call(f.Panel,"Stop");int sequence=(int)Get(f.Panel,"sequence"),timeouts=(int)Get(f.Panel,"webTimeouts");
            await Task.Delay(150);Check((int)Get(f.Panel,"sequence")==sequence&&(int)Get(f.Panel,"webTimeouts")==timeouts,"coverage wrote after stop");
            f.HoldCoverage=false;f.CoveragePending.SetResult(f.Coverage());await Until(()=>Get(f.Panel,"cleanupSessionId")==null);
            Check(Get(f.Panel,"latestCoverage")==null,"late completion refreshed coverage");Pass("periodic coverage timeout produces no post-stop telemetry");
        }
        using(var f=new Fixture())
        {
            await Call(f.Panel,"Start");f.HoldCoverage=true;
            typeof(ClickDiagnosticPanel).GetMethod("ProbeCoverage",BindingFlags.Instance|BindingFlags.NonPublic).Invoke(f.Panel,null);
            await Until(()=>f.CoveragePending!=null);
            var export=(Task<object>)Call(f.Panel,"CreateReport");await Task.Delay(10);Check(!export.IsCompleted,"export did not await coverage");
            f.HoldCoverage=false;f.CoveragePending.SetResult(f.Coverage());var report=Map(await export);
            Check((string)((Dictionary<string,object>)report["collection"])["status"]=="recording"&&f.MaximumInFlight==1,"coverage contention broke save snapshot");Pass("save snapshot follows compact coverage without invalidating the session");
        }
        using(var f=new Fixture())
        {
            await Call(f.Panel,"Start");f.Panel.ProcessFailure("test","test",0);await Task.Delay(10);
            Check(f.RawApi.Writes.Count==2&&(string)Get(f.Panel,"captureState")=="incomplete","process failure did not stop observation");Pass("WebView process failure cleans scoped native observer");
        }
        using(var owner=new Form())
        {
            var handle=owner.Handle;var api=new ClickRawMouseApi();var observer=new ClickRawMouseObserver(api,delegate{});
            Check(observer.Start(handle),"real foreground raw registration unavailable: "+Json.Serialize(observer.Snapshot()));
            Check((bool)Raw(observer)["active"],"native registration not active");observer.Stop("integration_test");
            Check((string)Raw(observer)["cleanupStatus"]=="removed_verified","real raw registration cleanup: "+Json.Serialize(observer.Snapshot()));
            Pass("real user32 register/query/remove on isolated hidden window");
        }
        using(var f=new Fixture())
        {
            await Call(f.Panel,"Start");f.PaddingLength=2097152-1024;
            var create=typeof(ClickDiagnosticPanel).GetMethod("CreateReport",BindingFlags.Instance|BindingFlags.NonPublic);
            var first=await (Task<object>)create.Invoke(f.Panel,null);
            Check((string)Map(first)["webSnapshotStatus"]=="complete","maximum valid first snapshot rejected");
            var identity=new{inApp=true,hwnd=Int64.MaxValue,processId=UInt32.MaxValue,threadId=UInt32.MaxValue};
            var thread=new{available=true,threadId=UInt32.MaxValue,flags=UInt32.MaxValue,focus=identity,capture=identity,active=identity};
            var context=new{sampledAtUtcMs=Int64.MaxValue,foregroundApp=true,rawReceiver=identity,windowUnderPointer=identity,pointerInWebView=true,cursorScreenX=Int32.MaxValue,cursorScreenY=Int32.MaxValue,receiverThread=thread,pointerThread=thread,webControlThread=thread,
                interpretation="WindowFromPoint and GUI focus/capture are current samples, not a logged WM_MOUSE delivery target."};
            var detail=new{eventSource="WM_INPUT_RAWMOUSE_button_flag",messageTime32=UInt32.MaxValue,callbackTickCount32=UInt32.MaxValue,messageAgeMs=120000,
                timingMeaning="Message queue age at callback, not physical device time; null if outside the accepted 120 second range.",inputOrigin="unknown_physical_or_synthetic",context=context};
            var record=typeof(ClickDiagnosticPanel).GetMethod("Record",BindingFlags.Instance|BindingFlags.NonPublic);
            for(int i=0;i<520;i++)record.Invoke(f.Panel,new object[]{"raw_left_up",detail});
            f.Ready=false;
            var report=await (Task<object>)create.Invoke(f.Panel,null);
            var nativeJson=(JavaScriptSerializer)Get(f.Panel,"json");
            string serialized=nativeJson.Serialize(report);var parsed=(Dictionary<string,object>)nativeJson.DeserializeObject(serialized);
            Check(parsed["web"]!=null&&parsed["lastSuccessfulSnapshot"]!=null,"did not exercise two maximum snapshots");
            var native=(Dictionary<string,object>)parsed["native"];Check(((object[])native["events"]).Length==512&&(int)native["discarded"]>0,"native event cap not exercised");
            Check(serialized.Length>4194304&&serialized.Length<8388608,"export size coverage outside intended bound");
            Console.WriteLine("EXPORT_STRESS_CHARS "+serialized.Length);Pass("two near-limit snapshots and 512 rich native events save/deserialize within 8MiB");
        }
        Console.WriteLine("PASSED "+passed+" native input scenarios");
    }
    [STAThread] private static int Main()
    {
        try { SynchronizationContext.SetSynchronizationContext(new WindowsFormsSynchronizationContext());var task=Run();var until=DateTime.UtcNow.AddSeconds(40);
            while(!task.IsCompleted&&DateTime.UtcNow<until){Application.DoEvents();Thread.Sleep(1);}Check(task.IsCompleted,"harness deadline");task.GetAwaiter().GetResult();return 0; }
        catch(Exception error){Console.WriteLine("FAILED "+error);return 1;}
    }
}
