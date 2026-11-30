using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class NativeLifecycleTest
{
    private static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    private static int passed;
    private static object Get(object target, string name) { return target.GetType().GetField(name, BindingFlags.Instance | BindingFlags.NonPublic).GetValue(target); }
    private static void Set(object target, string name, object value) { target.GetType().GetField(name, BindingFlags.Instance | BindingFlags.NonPublic).SetValue(target, value); }
    private static Task Call(object target, string name) { return (Task)target.GetType().GetMethod(name, BindingFlags.Instance | BindingFlags.NonPublic).Invoke(target, null); }
    private static void Check(bool value, string name) { if (!value) throw new Exception(name); }
    private static async Task<Dictionary<string, object>> Report(ClickDiagnosticPanel panel)
    {
        var task = (Task<object>)Call(panel, "CreateReport");
        return Json.Deserialize<Dictionary<string, object>>(Json.Serialize(await task));
    }
    private static Dictionary<string, object> Collection(Dictionary<string, object> report) { return (Dictionary<string, object>)report["collection"]; }
    private static void Pass(string name) { passed++; Console.WriteLine("PASS " + name); }

    private sealed class Web
    {
        internal bool Ready = true, Recording, HasRecording, HoldStart, NullStart, HoldSnapshot, HoldStop, RefuseStop;
        internal string Session = "";
        internal int Starts, Stops, Calls, InFlight, MaximumInFlight;
        internal TaskCompletionSource<string> Pending;
        internal string WaitingSession;
        internal string Snapshot() { return Json.Serialize(new { diagnosticVersion = "click-2", ready = Ready, sessionId = Session, hasRecording = HasRecording, recording = Recording, events = new object[0], eventCount = 0, testCount = 0 }); }
        internal async Task<string> Execute(string script)
        {
            Calls++; InFlight++; MaximumInFlight = Math.Max(MaximumInFlight, InFlight);
            try
            {
                if (script.Contains("d.start("))
                {
                    Starts++;
                    WaitingSession = Regex.Match(script, "d\\.start\\(\"([^\"]+)\"").Groups[1].Value;
                    if (NullStart) return "null";
                    if (HoldStart) { Pending = new TaskCompletionSource<string>(); return await Pending.Task; }
                    Session = WaitingSession; Recording = HasRecording = true;
                }
                else if (script.Contains("d.stop("))
                {
                    Stops++;
                    string target = Regex.Match(script, "d\\.stop\\('host_stop',\"([^\"]+)\"").Groups[1].Value;
                    if (HoldStop) { Pending = new TaskCompletionSource<string>(); return await Pending.Task; }
                    if (target == Session && !RefuseStop) Recording = false;
                }
                else if (HoldSnapshot) { Pending = new TaskCompletionSource<string>(); return await Pending.Task; }
                return Ready ? Snapshot() : "null";
            }
            finally { InFlight--; }
        }
        internal void ReleaseStart()
        {
            HoldStart = false; Session = WaitingSession; Recording = HasRecording = true;
            Pending.SetResult(Snapshot());
        }
    }

    private sealed class Fixture : IDisposable
    {
        internal readonly Form Owner = new Form();
        internal readonly Web Web = new Web();
        internal readonly ClickDiagnosticPanel Panel;
        internal Fixture()
        {
            IntPtr unused = Owner.Handle;
            Panel = new ClickDiagnosticPanel(Owner, delegate { return null; }, delegate { return "test"; }, Web.Execute);
            Owner.Controls.Add(Panel);
            Set(Panel, "startTimeoutMs", 220); Set(Panel, "retryIntervalMs", 5); Set(Panel, "scriptTimeoutMs", 35);
        }
        public void Dispose() { Panel.Dispose(); Owner.Dispose(); }
    }

    private static async Task Until(Func<bool> predicate)
    {
        for (int i = 0; i < 200 && !predicate(); i++) await Task.Delay(5);
        Check(predicate(), "condition did not become true");
    }

    private static async Task Run()
    {
        using (var f = new Fixture())
        {
            var report = await Report(f.Panel);
            Check((string)Collection(report)["status"] == "not_started", "empty snapshot was called captured");
            foreach (Control c in f.Panel.Controls)
                if (c is Button && (c.Text.StartsWith("창 버튼") || c.Text == "웹 처리 확인")) ((Button)c).PerformClick();
            Check((int)Get(f.Panel, "nativeCount") == 0 && (int)Get(f.Panel, "webTests") == 0, "prestart test counters changed");
            Pass("not-started evidence and prestart buttons");
        }
        using (var f = new Fixture())
        {
            f.Web.Ready = false;
            var start = Call(f.Panel, "Start");
            f.Panel.PageChanging();
            await Task.Delay(25);
            Check((bool)Get(f.Panel, "starting") && !(bool)Get(f.Panel, "recording"), "initial navigation cancelled readiness wait");
            f.Web.Ready = true; await start;
            Check((bool)Get(f.Panel, "recording"), "late-ready start was not confirmed");
            Check(f.Web.Starts == 1 && f.Web.MaximumInFlight == 1, "start reset or overlapping call");
            await Call(f.Panel, "Stop");
            var report = await Report(f.Panel);
            Check((string)Collection(report)["status"] == "captured", "valid zero-click stopped capture rejected");
            Check(!f.Web.Recording, "web recording survived stop");
            Pass("delayed readiness, first navigation, zero-click capture and stop");
        }
        using (var f = new Fixture())
        {
            f.Web.Ready = false; await Call(f.Panel, "Start");
            var report = await Report(f.Panel);
            Check((string)Collection(report)["status"] == "failed", "start deadline not failed");
            Check(!(bool)Get(f.Panel, "recording") && f.Web.Starts == 0, "started without readiness");
            Check(((System.Collections.ICollection)((Dictionary<string, object>)report["native"])["events"]).Count > 0, "failed attempt discarded");
            Pass("bounded unavailable start retains failure evidence");
        }
        using (var f = new Fixture())
        {
            f.Web.HoldStart = true;
            var start = Call(f.Panel, "Start"); await Until(() => f.Web.Pending != null);
            await Call(f.Panel, "Stop");
            Check(!(bool)Get(f.Panel, "recording"), "cancel reported recording");
            var report = await Report(f.Panel);
            Check((string)Collection(report)["status"] == "not_started", "cancelled startup claimed captured");
            f.Web.ReleaseStart(); await start; await Until(() => f.Web.Stops > 0);
            Check(!f.Web.Recording && f.Web.MaximumInFlight == 1, "late cancelled start leaked or concurrent calls");
            Pass("stop during pending start cleans late scoped recording");
        }
        using (var f = new Fixture())
        {
            f.Web.HoldStart = true; await Call(f.Panel, "Start");
            Check((string)Get(f.Panel, "captureState") == "failed", "pending start exceeded deadline without failure");
            int calls = f.Web.Calls; await Call(f.Panel, "Start");
            Check(f.Web.Calls == calls, "new start queued behind timed-out start");
            f.Web.ReleaseStart(); await Until(() => f.Web.Stops > 0);
            Check(!f.Web.Recording && !(bool)Get(f.Panel, "recording"), "expired late start adopted");
            Pass("late timeout result never adopted and no new start queued");
        }
        using (var f = new Fixture())
        {
            await Call(f.Panel, "Start");
            f.Panel.PageChanging(); await Until(() => f.Web.Stops > 0);
            var report = await Report(f.Panel);
            Check((string)Collection(report)["status"] == "incomplete", "reload called complete");
            Check((bool)Collection(report)["webStartConfirmed"], "reload erased earlier capture");
            Check(!f.Web.Recording, "page invalidation did not stop matching recorder");
            Pass("reload invalidation preserves earlier evidence");
        }
        using (var f = new Fixture())
        {
            await Call(f.Panel, "Start"); f.Web.Session = "different-document";
            var report = await Report(f.Panel);
            Check((string)Collection(report)["status"] == "incomplete", "mismatched session accepted");
            Check(f.Web.Recording, "scoped cleanup stopped another session");
            Check(report["lastSuccessfulSnapshot"] != null, "last matching snapshot discarded");
            Pass("session mismatch does not erase evidence or stop replacement session");
        }
        using (var f = new Fixture())
        {
            f.Web.Ready = false; var start = Call(f.Panel, "Start");
            var report = await Report(f.Panel);
            Check((string)Collection(report)["status"] == "incomplete", "startup export claimed capture");
            await Call(f.Panel, "Stop"); await start;
            Check(!(bool)Get(f.Panel, "recording"), "readiness cancellation lost");
            Pass("export during readiness is incomplete and can cancel");
        }
        using (var f = new Fixture())
        {
            await Call(f.Panel, "Start"); f.Web.HoldSnapshot = true;
            var report = await Report(f.Panel);
            Check((string)Collection(report)["status"] == "incomplete", "timeout called captured");
            Check(report["lastSuccessfulSnapshot"] != null, "timeout erased captured snapshot");
            f.Web.HoldSnapshot = false; f.Web.Pending.SetResult(f.Web.Snapshot());
            await Until(() => f.Web.Stops > 0);
            Check(!f.Web.Recording && f.Web.MaximumInFlight == 1, "late snapshot cleanup failed");
            Pass("snapshot timeout preserves capture and drains one in-flight call");
        }
        using (var f = new Fixture())
        {
            await Call(f.Panel, "Start");
            f.Web.HoldStop = true; await Call(f.Panel, "Stop");
            Check((string)Get(f.Panel, "captureState") == "incomplete", "unconfirmed stop looked complete");
            f.Web.HoldStop = false; f.Web.Recording = false; f.Web.Pending.SetResult(f.Web.Snapshot());
            await Until(() => Get(f.Panel, "cleanupSessionId") == null);
            Check(!(bool)Get(f.Panel, "cleanupBlocked"), "confirmed late stop stayed blocked");
            Pass("late stop cleanup clears only after confirmation");
        }
        using (var f = new Fixture())
        {
            f.Web.NullStart = true; await Call(f.Panel, "Start");
            Check((string)Get(f.Panel, "captureState") == "failed" && f.Web.Starts > 1, "null start not retried to bounded failure");
            f.Web.NullStart = false; await Call(f.Panel, "Start");
            Check((bool)Get(f.Panel, "recording"), "clean failed attempt prevented new capture");
            await Call(f.Panel, "Stop");
            Pass("null start retries are bounded and failed attempt can recover");
        }
        using (var f = new Fixture())
        {
            await Call(f.Panel, "Start");
            f.Web.RefuseStop = true; Set(f.Panel, "maximumSessionMs", 1);
            typeof(ClickDiagnosticPanel).GetMethod("Sample", BindingFlags.NonPublic | BindingFlags.Instance).Invoke(f.Panel, new object[] { null, EventArgs.Empty });
            var report = await Report(f.Panel);
            Check((string)Collection(report)["status"] == "incomplete" && (string)Collection(report)["reason"] == "cleanup_unconfirmed", "automatic stop did not flag continuing web recorder");
            f.Web.RefuseStop = false; await Call(f.Panel, "Stop");
            Check(!f.Web.Recording, "repeat stop did not clean owned session");
            Pass("automatic deadline with refused web stop is incomplete");
        }
        using (var f = new Fixture())
        {
            f.Web.HoldStart = true; var start = Call(f.Panel, "Start");
            await Until(() => f.Web.Pending != null); f.Panel.PageChanging();
            f.Web.ReleaseStart(); await start; await Until(() => f.Web.Stops > 0);
            Check((string)Get(f.Panel, "captureState") == "incomplete" && !f.Web.Recording, "navigation adopted pending start");
            Pass("page change after start dispatch cancels and cleans stale start");
        }
        Console.WriteLine("PASSED " + passed + " native lifecycle scenarios");
    }

    [STAThread]
    private static int Main()
    {
        try
        {
            SynchronizationContext.SetSynchronizationContext(new WindowsFormsSynchronizationContext());
            Task task = Run();
            var limit = DateTime.UtcNow.AddSeconds(30);
            while (!task.IsCompleted && DateTime.UtcNow < limit) { Application.DoEvents(); Thread.Sleep(1); }
            Check(task.IsCompleted, "harness deadline"); task.GetAwaiter().GetResult(); return 0;
        }
        catch (Exception error) { Console.WriteLine("FAILED " + error); return 1; }
    }
}
