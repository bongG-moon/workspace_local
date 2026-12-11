using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

// The runner compiles the actual DesktopProgram and DesktopOutputQueue classes.
// A harmless form stub isolates IPC behavior from WebView/runtime installation.
internal sealed class DesktopWindow : Form
{
    internal static Action<DesktopWindow> Configure;
    internal DesktopWindow(Dictionary<string, object> config)
    {
        ShowInTaskbar = false; Opacity = 0;
        if (Configure != null) Configure(this);
    }
}
internal static class WorkspaceTaskbar { internal static void SetProcessIdentity() { } }
// The dedicated confirmation process is outside this IPC fixture. Main's
// ordinary no-dialog branch must not invoke it during backpressure checks.
internal static class WorkspaceExitDialog
{ internal static int Run(string[] args) { throw new InvalidOperationException("Unexpected exit dialog"); } }

internal static class DesktopOutputTests
{
    private static readonly List<string> checks = new List<string>();
    private static void Check(bool value, string label)
    {
        if (!value) throw new Exception(label);
        checks.Add(label);
    }
    private sealed class BlockedWriter : StringWriter
    {
        internal readonly ManualResetEvent Entered = new ManualResetEvent(false);
        internal readonly ManualResetEvent Release = new ManualResetEvent(false);
        internal int ThreadId;
        internal bool FailAfterRelease;
        public override void WriteLine(string line)
        {
            ThreadId = Thread.CurrentThread.ManagedThreadId;
            Entered.Set();
            if (!Release.WaitOne(10000)) throw new IOException("fixture timeout");
            if (FailAfterRelease) throw new IOException("fixture drain failure");
            base.WriteLine(line);
        }
    }
    private sealed class FailedWriter : StringWriter
    {
        private readonly bool flush;
        internal FailedWriter(bool flush) { this.flush = flush; }
        public override void WriteLine(string line)
        {
            if (!flush) throw new IOException("fixture write failure");
            base.WriteLine(line);
        }
        public override void Flush() { if (flush) throw new IOException("fixture flush failure"); }
    }
    private static void Bind(DesktopOutputQueue output)
    {
        typeof(DesktopProgram).GetField("output", BindingFlags.Static | BindingFlags.NonPublic).SetValue(null, output);
    }
    private static Action ProgramFailure()
    {
        return (Action)Delegate.CreateDelegate(typeof(Action), typeof(DesktopProgram).GetMethod("OutputFailed", BindingFlags.Static | BindingFlags.NonPublic));
    }
    private static void DelayedParentDoesNotBlockUi()
    {
        var sink = new BlockedWriter(); int failures = 0;
        var output = new DesktopOutputQueue(sink, ProgramFailure()); Bind(output);
        DesktopProgram.OnOutputFailure(delegate { Interlocked.Increment(ref failures); });
        var watch = Stopwatch.StartNew();
        try
        {
            DesktopProgram.Emit(new { type = "ready", pid = 123 });
            Check(sink.Entered.WaitOne(2000), "writer entered blocked parent pipe");
            var context = new ApplicationContext();
            using (var timer = new System.Windows.Forms.Timer { Interval = 15 })
            {
                int ticks = 0;
                timer.Tick += delegate
                {
                    DesktopProgram.Emit(new { type = "ack", id = ++ticks, ok = true });
                    if (ticks == 10) context.ExitThread();
                };
                timer.Start(); Application.Run(context); timer.Stop();
                Check(ticks == 10 && !sink.Release.WaitOne(0), "ten UI ticks and acknowledgements continue while pipe remains blocked");
            }
            Check(watch.ElapsedMilliseconds < 3000, "UI work has bounded completion during parent backpressure");
            Check(sink.ThreadId != Thread.CurrentThread.ManagedThreadId, "stdout writes run away from the UI thread");
            Check(failures == 0 && output.PendingRows == 11, "delayed healthy reader retains every ordered reply");
            Check(!output.Complete(20), "shutdown wait is bounded while writer is blocked");
        }
        finally { sink.Release.Set(); }
        Check(output.Complete(2000), "normal shutdown drains accepted replies after reader resumes");
        var lines = sink.ToString().Split(new[] { Environment.NewLine }, StringSplitOptions.RemoveEmptyEntries);
        Check(lines.Length == 11, "all ready and acknowledgement records are delivered exactly once");
        var json = new JavaScriptSerializer();
        Check((string)json.Deserialize<Dictionary<string, object>>(lines[0])["type"] == "ready", "ready precedes every acknowledgement");
        for (int i = 1; i < lines.Length; i++)
            Check(Convert.ToInt32(json.Deserialize<Dictionary<string, object>>(lines[i])["id"]) == i, "FIFO acknowledgement " + i);
        Check(!output.TryWrite("after close") && failures == 0, "completed queue rejects further writes without false failure");
    }
    private static void BacklogFailsExplicitly(bool characterLimit)
    {
        var sink = new BlockedWriter(); int failures = 0;
        var output = new DesktopOutputQueue(sink, delegate { Interlocked.Increment(ref failures); });
        string row = characterLimit ? new string('x', 16384) : "ack";
        int accepted = 0;
        try
        {
            Check(output.TryWrite(row) && sink.Entered.WaitOne(2000), "backlog fixture is blocked"); accepted++;
            while (output.TryWrite(row)) accepted++;
            Check(output.Failed && failures == 1, "exhausted " + (characterLimit ? "character" : "row") + " budget reports failure once");
            Check(accepted == (characterLimit ? DesktopOutputQueue.MaximumCharacters / (row.Length + 1) : DesktopOutputQueue.MaximumRows), "capacity includes in-flight record");
            Check(output.PendingRows == accepted, "accepted backlog is bounded and is not silently coalesced");
            Check(!output.TryWrite("more") && failures == 1, "failed channel rejects later replies explicitly");
            Check(!output.Complete(20), "exhausted channel never waits indefinitely for reader");
        }
        finally { sink.Release.Set(); }
        Check(output.Complete(2000), "failed writer exits after in-flight IO returns");
    }
    private static void BrokenPipe(bool flush)
    {
        int failures = 0; var signalled = new ManualResetEvent(false);
        var output = new DesktopOutputQueue(new FailedWriter(flush), ProgramFailure()); Bind(output);
        DesktopProgram.OnOutputFailure(delegate { Interlocked.Increment(ref failures); signalled.Set(); });
        DesktopProgram.Emit(new { type = "ack", id = 1, ok = true });
        Check(signalled.WaitOne(2000) && output.Failed && failures == 1, "broken pipe " + (flush ? "flush" : "write") + " reaches owned-window failure handler");
        Check(output.Complete(2000) && !output.TryWrite("later"), "broken channel retires without queued follow-up output");
    }
    private static void InvalidRowAndLateHandler()
    {
        var output = new DesktopOutputQueue(new StringWriter(), ProgramFailure()); Bind(output);
        DesktopProgram.OnOutputFailure(delegate { });
        Check(!output.TryWrite(new string('x', 16385)), "oversize line cannot exceed private protocol limit");
        int called = 0;
        DesktopProgram.OnOutputFailure(delegate { called++; });
        Check(called == 1, "handler registered after early pipe failure is notified");
        Check(output.Complete(2000), "invalid record stops output worker");
    }
    private static int MainDrain(string mode)
    {
        var sink = new BlockedWriter { FailAfterRelease = mode == "drain-error" };
        DesktopOutputQueue injected = null;
        System.Threading.Timer release = null;
        DesktopWindow.Configure = delegate(DesktopWindow window)
        {
            var original = (DesktopOutputQueue)typeof(DesktopProgram).GetField("output", BindingFlags.Static | BindingFlags.NonPublic).GetValue(null);
            Check(original.Complete(2000), "initial unused stdout writer is retired");
            injected = new DesktopOutputQueue(sink, ProgramFailure()); Bind(injected);
            DesktopProgram.OnOutputFailure(delegate { });
            window.Shown += delegate
            {
                DesktopProgram.Emit(new { type = "ack", id = 42, ok = true });
                Check(sink.Entered.WaitOne(2000), "accepted acknowledgement is blocked before UI shutdown");
                if (mode != "drain-timeout")
                    release = new System.Threading.Timer(delegate { sink.Release.Set(); }, null, 100, Timeout.Infinite);
                window.Close();
            };
        };
        var watch = Stopwatch.StartNew();
        int code = (int)typeof(DesktopProgram).GetMethod("Main", BindingFlags.Static | BindingFlags.NonPublic).Invoke(null, null);
        Check(code == (mode == "drain-success" ? 0 : 47), "actual Main reports final drain outcome: " + mode);
        Check(watch.ElapsedMilliseconds < 3000, "actual Main preserves bounded shutdown deadline");
        if (mode == "drain-timeout") Check(injected.PendingRows == 1 && !sink.Release.WaitOne(0), "timeout cannot report successful delivery");
        if (mode == "drain-error") Check(injected.Failed, "failure raised during final drain is reflected in exit status");
        sink.Release.Set(); injected.Complete(2000);
        if (release != null) release.Dispose();
        Console.WriteLine(new JavaScriptSerializer().Serialize(new { passed = true, checks = checks, exitCode = code }));
        return 0;
    }
    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            if (args.Length == 1) return MainDrain(args[0]);
            DelayedParentDoesNotBlockUi(); BacklogFailsExplicitly(false); BacklogFailsExplicitly(true);
            BrokenPipe(false); BrokenPipe(true); InvalidRowAndLateHandler();
            Console.WriteLine(new JavaScriptSerializer().Serialize(new { passed = true, checks = checks }));
            return 0;
        }
        catch (Exception e)
        {
            Console.WriteLine(new JavaScriptSerializer().Serialize(new { passed = false, error = e.ToString(), checks = checks }));
            return 1;
        }
    }
}
