// Isolated real WebView2 smoke. No application backend, Claude, user settings,
// installed app files, or physical-input assertions are involved.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed class ClickLiveSmoke : Form
{
    private readonly string modulePath, outputRoot;
    private readonly WebView2 view = new WebView2 { Dock = DockStyle.Fill };
    private readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 8388608, RecursionLimit = 60 };
    private readonly List<string> checks = new List<string>();
    private readonly Stopwatch elapsed = Stopwatch.StartNew();
    private ClickDiagnosticPanel panel;
    private string runtime;
    internal int ExitCode = 1;

    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length != 2) return 2;
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        using (var form = new ClickLiveSmoke(args[0], args[1]))
        {
            Application.Run(form);
            return form.ExitCode;
        }
    }

    private ClickLiveSmoke(string modulePath, string outputRoot)
    {
        this.modulePath = Path.GetFullPath(modulePath);
        this.outputRoot = Path.GetFullPath(outputRoot);
        Text = "AX isolated click diagnostic smoke";
        ClientSize = new Size(1000, 600);
        ShowInTaskbar = false;
        StartPosition = FormStartPosition.Manual;
        Location = new Point(-16000, -16000);
        Opacity = 0;
        Controls.Add(view);
        panel = new ClickDiagnosticPanel(this, delegate { return view; }, delegate { return runtime; });
        Controls.Add(panel);
        Shown += async delegate { await RunChecks(); };
    }

    protected override bool ShowWithoutActivation { get { return true; } }

    protected override void WndProc(ref Message message)
    {
        if (message.Msg == 0x00FF && panel != null) panel.ObserveRawInput(message.WParam, message.LParam);
        base.WndProc(ref message);
    }

    private object Field(string name)
    {
        var field = typeof(ClickDiagnosticPanel).GetField(name, BindingFlags.Instance | BindingFlags.NonPublic);
        if (field == null) throw new InvalidOperationException("Missing native field " + name);
        return field.GetValue(panel);
    }

    private Task Invoke(string name)
    {
        var method = typeof(ClickDiagnosticPanel).GetMethod(name, BindingFlags.Instance | BindingFlags.NonPublic, null, Type.EmptyTypes, null);
        if (method == null) throw new InvalidOperationException("Missing native method " + name);
        return (Task)method.Invoke(panel, null);
    }

    private async Task<object> Report()
    {
        return await (Task<object>)Invoke("CreateReport");
    }

    private Dictionary<string, object> Object(object value)
    {
        var result = value as Dictionary<string, object>;
        if (result == null) throw new InvalidOperationException("Expected structured diagnostic object");
        return result;
    }

    private async Task<Dictionary<string, object>> Snapshot()
    {
        return Object(json.DeserializeObject(await view.CoreWebView2.ExecuteScriptAsync("window.AXClickDiagnostic.snapshot()")));
    }

    private void Check(bool condition, string label)
    {
        if (!condition) throw new InvalidOperationException(label);
        checks.Add(label);
    }

    private async Task Within(Task operation, int milliseconds, string label)
    {
        if (await Task.WhenAny(operation, Task.Delay(milliseconds)) != operation)
            throw new TimeoutException(label);
        await operation;
    }

    private void Save(string filename, object value)
    {
        File.WriteAllText(Path.Combine(outputRoot, filename), json.Serialize(value), new UTF8Encoding(false));
    }

    [System.Runtime.InteropServices.DllImport("user32.dll", EntryPoint = "GetWindowLongW")]
    private static extern int GetWindowStyle(IntPtr hwnd, int index);
    [System.Runtime.InteropServices.DllImport("user32.dll", EntryPoint = "SetWindowLongW")]
    private static extern int SetWindowStyle(IntPtr hwnd, int index, int value);

    private async Task CompareWindow(CoreWebView2Environment environment, string sourceSession)
    {
        using (var comparison = new ClickComparisonWindow(environment, File.ReadAllText(modulePath, Encoding.UTF8), runtime, sourceSession,
            File.ReadAllText(Path.ChangeExtension(modulePath, ".css"), Encoding.UTF8)))
        {
            comparison.StartPosition = FormStartPosition.Manual;
            comparison.Location = new Point(-16000, -16000);
            comparison.Opacity = 0;
            comparison.ShowInTaskbar = false;
            // The owned test window must not activate the user's desktop.
            SetWindowStyle(comparison.Handle, -20, GetWindowStyle(comparison.Handle, -20) | 0x08000000);
            var flags = BindingFlags.Instance | BindingFlags.NonPublic;
            var compareView = (WebView2)typeof(ClickComparisonWindow).GetField("view", flags).GetValue(comparison);
            var comparePanel = (ClickDiagnosticPanel)typeof(ClickComparisonWindow).GetField("panel", flags).GetValue(comparison);
            var navigation = new List<object>();
            compareView.CoreWebView2InitializationCompleted += delegate(object sender, CoreWebView2InitializationCompletedEventArgs e) {
                navigation.Add(new { kind = "initialized", success = e.IsSuccess });
                if (e.IsSuccess)
                {
                    compareView.CoreWebView2.NavigationStarting += delegate(object sender2, CoreWebView2NavigationStartingEventArgs e2) { navigation.Add(new { kind = "starting", uriKind = e2.Uri.StartsWith("data:", StringComparison.Ordinal) ? "data" : e2.Uri == "about:blank" ? "about_blank" : "other", uriLength = e2.Uri.Length, cancelledAtObserver = e2.Cancel }); };
                    compareView.CoreWebView2.NavigationCompleted += delegate(object sender2, CoreWebView2NavigationCompletedEventArgs e2) { navigation.Add(new { kind = "completed", success = e2.IsSuccess, status = e2.WebErrorStatus.ToString() }); };
                }
            };
            Func<string, Task> invoke = name => (Task)typeof(ClickDiagnosticPanel).GetMethod(name, flags, null, Type.EmptyTypes, null).Invoke(comparePanel, null);
            comparison.Show();
            long deadline = elapsed.ElapsedMilliseconds + 12000;
            bool moduleReady = false;
            string lastState = null;
            var pageErrors = new List<string>();
            bool observingErrors = false;
            while (elapsed.ElapsedMilliseconds < deadline)
            {
                if (compareView.CoreWebView2 != null)
                {
                    if (!observingErrors)
                    {
                        observingErrors = true;
                        compareView.CoreWebView2.GetDevToolsProtocolEventReceiver("Runtime.exceptionThrown").DevToolsProtocolEventReceived += delegate(object sender, CoreWebView2DevToolsProtocolEventReceivedEventArgs e) {
                            if (pageErrors.Count < 8) pageErrors.Add(e.ParameterObjectAsJson);
                        };
                        await compareView.CoreWebView2.CallDevToolsProtocolMethodAsync("Runtime.enable", "{}");
                    }
                    string ready = await compareView.CoreWebView2.ExecuteScriptAsync("Boolean(window.AXClickDiagnostic && AXClickDiagnostic.coverage().ready && document.querySelector('#minimal-button'))");
                    if (ready == "true") { moduleReady = true; break; }
                    lastState = await compareView.CoreWebView2.ExecuteScriptAsync("({urlKind:location.href==='about:blank'?'about_blank':location.protocol==='data:'?'data':'other',readyState:document.readyState,body:!!document.body,module:typeof window.AXClickDiagnostic,ready:window.AXClickDiagnostic?AXClickDiagnostic.coverage().ready:null,button:!!document.querySelector('#minimal-button'),panel:!!document.querySelector('#click-diagnostic-panel')})");
                }
                await Task.Delay(50);
            }
            Save("comparison-startup-detail.json", new { ready = moduleReady, lastState = lastState, errors = pageErrors,
                coreCreated = compareView.CoreWebView2 != null, shown = comparison.Visible, handleCreated = comparison.IsHandleCreated, navigation = navigation });
            Check(moduleReady, "Actual comparison window loads its tiny page and independent diagnostic module");
            Check(compareView.CoreWebView2.Environment.UserDataFolder == environment.UserDataFolder,
                "Comparison uses the same isolated WebView2 environment");
            Check(await compareView.CoreWebView2.ExecuteScriptAsync("(location.href==='about:blank'||location.protocol==='data:') && document.querySelectorAll('script[src]').length===0") == "true",
                "Comparison loads no application URL or external scripts");
            await Within(invoke("Start"), 12000, "Comparison capture start deadline");
            await compareView.CoreWebView2.ExecuteScriptAsync("document.querySelector('#minimal-button').click();document.querySelector('#folder-mode-new').click();document.querySelector('#trust').click();document.querySelector('#click-diagnostic-test').click();");
            await Task.Delay(1300);
            string state = await compareView.CoreWebView2.ExecuteScriptAsync("({button:document.querySelector('#minimal-button').textContent,radio:document.querySelector('#folder-mode-new').checked,trust:document.querySelector('#trust').checked,coverage:AXClickDiagnostic.coverage()})");
            var observed = Object(json.DeserializeObject(state));
            var coverage = Object(observed["coverage"]);
            Check((string)observed["button"] == "버튼 1" && (bool)observed["radio"] && (bool)observed["trust"],
                "Comparison button, radio and checkbox retain their default behavior");
            Check((string)coverage["sessionId"] != sourceSession && (bool)coverage["recording"] && Convert.ToInt32(coverage["testHandlerCount"]) == 1,
                "Comparison capture is independent and preserves programmatic web-button evidence");
            Check(!coverage.ContainsKey("events") && !coverage.ContainsKey("clock"), "Real WebView2 coverage response is compact");
            await Within(invoke("Stop"), 5000, "Comparison stop deadline");
            object report = await (Task<object>)invoke("CreateReport");
            var decoded = Object(json.DeserializeObject(json.Serialize(report)));
            var metadata = Object(decoded["environment"]);
            Check((string)metadata["comparisonMode"] == "minimal_webview" && (string)metadata["sourceSessionId"] == sourceSession,
                "Comparison report retains its independent mode and originating session");
            Check((string)Object(decoded["collection"])["status"] == "captured" && !(bool)Object(decoded["web"])["recording"],
                "Comparison stop preserves a completed web recording");
            Save("comparison-report.json", report);
            var closed = new TaskCompletionSource<bool>();
            comparison.FormClosed += delegate { closed.TrySetResult(true); };
            comparison.Close();
            await Within(closed.Task, 5000, "Comparison disposal deadline");
            // FormClosed is raised before modeless Form.Close finishes Dispose.
            // Give that same UI message a chance to return before asserting.
            long disposalDeadline = elapsed.ElapsedMilliseconds + 1000;
            while (!comparison.IsDisposed && elapsed.ElapsedMilliseconds < disposalDeadline) await Task.Delay(20);
            Check(comparison.IsDisposed, "Comparison closes and disposes its own window");
        }
    }

    private async Task RunChecks()
    {
        object capturedReport = null;
        try
        {
            Directory.CreateDirectory(outputRoot);
            string profile = Path.Combine(outputRoot, "webview-user-data-" + Guid.NewGuid().ToString("N"));
            var environment = await CoreWebView2Environment.CreateAsync(null, profile);
            runtime = environment.BrowserVersionString;
            await Within(view.EnsureCoreWebView2Async(environment), 15000, "WebView2 initialization deadline");
            var navigated = new TaskCompletionSource<bool>();
            view.CoreWebView2.NavigationCompleted += delegate(object sender, CoreWebView2NavigationCompletedEventArgs e) {
                if (e.IsSuccess) navigated.TrySetResult(true);
                else navigated.TrySetException(new InvalidOperationException("Synthetic page navigation failed"));
            };
            view.NavigateToString("<!doctype html><html><head><meta charset=\"utf-8\"></head><body><main><h1>Isolated diagnostic fixture</h1><button id=\"fixture-button\">Synthetic button</button></main></body></html>");
            await Within(navigated.Task, 10000, "Synthetic page navigation deadline");
            Check(await view.CoreWebView2.ExecuteScriptAsync("typeof window.AXClickDiagnostic") == "\"undefined\"", "Navigation completes before diagnostic module injection");

            var startup = Invoke("Start");
            await Task.Delay(150);
            Check((bool)Field("starting") && !(bool)Field("recording"), "Native start remains pending while web module is absent");
            var pendingReport = Object(json.DeserializeObject(json.Serialize(await Report())));
            Check((string)Object(pendingReport["collection"])["status"] == "incomplete", "Pending-start save is incomplete, never captured");
            Save("pending-start-report.json", pendingReport);
            await Task.Delay(850);
            await view.CoreWebView2.ExecuteScriptAsync(File.ReadAllText(modulePath, Encoding.UTF8));
            await Within(startup, 12000, "Native start confirmation deadline");
            Check((bool)Field("recording") && !(bool)Field("starting"), "Delayed module receives a confirmed native start");
            var started = await Snapshot();
            Check((bool)started["recording"] && (bool)started["hasRecording"], "Web recorder is active after native confirmation");
            Check((string)started["sessionId"] == (string)Field("sessionId"), "Native and web share the same recording session");
            Check((string)started["diagnosticVersion"] == "click-5", "Final r5 web module is loaded");
            Check(started.ContainsKey("independentObserver") && started.ContainsKey("browserEventCounts") && started.ContainsKey("eventTiming") && started.ContainsKey("observerCosts"), "r5 independent browser evidence and measured observer costs are exported");
            Check(!((ComboBox)Field("observationMode")).Enabled && !((CheckBox)Field("rawObservation")).Enabled, "Observation switches are locked during capture");
            var clock = Object(started["clock"]);
            Check(clock["timeOriginMs"] != null && Convert.ToDouble(clock["sampleUtcMs"]) > Convert.ToDouble(clock["startedUtcMs"]), "Web snapshot exposes monotonic and UTC clock samples");

            await view.CoreWebView2.ExecuteScriptAsync("document.querySelector('#click-diagnostic-test').click()");
            await Task.Delay(300);
            var clicked = await Snapshot();
            Check(Convert.ToInt32(clicked["testCount"]) == 1, "Programmatic web button click increments the test counter once");
            Check(Convert.ToInt32(Object(clicked["counters"])["testHandler"]) == 1, "Programmatic web button handler is captured");
            Check(Convert.ToInt32(Object(clicked["counters"])["webTestHandler"]) == 1 && Convert.ToInt32(Object(clicked["counters"])["hostTestHandler"]) == 0, "Programmatic DOM button uses the web-button source counter");
            bool untrustedClick = false;
            foreach (object row in (object[])clicked["events"])
            {
                var entry = Object(row);
                if ((string)entry["kind"] == "click" && entry.ContainsKey("trusted") && !(bool)entry["trusted"])
                    untrustedClick = true;
            }
            Check(untrustedClick, "Programmatic click is explicitly untrusted, not physical-input proof");
            await view.CoreWebView2.ExecuteScriptAsync("const fixture=document.querySelector('#fixture-button');fixture.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,pointerId:71,pointerType:'mouse',buttons:1,isPrimary:true}));fixture.dispatchEvent(new PointerEvent('pointerup',{bubbles:true,pointerId:71,pointerType:'mouse',buttons:0,isPrimary:true}));");
            await Task.Delay(420);
            var tracked = await Snapshot();
            bool terminated = false, phasesObserved = false;
            foreach (object row in (object[])tracked["events"])
            {
                var entry = Object(row);
                if ((string)entry["kind"] == "press_checkpoint" && (string)entry["observation"] == "pointer_release_observed") terminated = true;
                if ((string)entry["kind"] == "pointerup")
                {
                    var phases = Object(entry["phases"]);
                    phasesObserved = phases["windowCapture"] != null && phases["documentCapture"] != null && phases["documentBubble"] != null && phases["windowBubble"] != null;
                }
            }
            Check(terminated && phasesObserved, "Real WebView2 records the synthetic pointer sequence and all propagation phases");
            foreach (Control control in panel.Controls)
            {
                var button = control as Button;
                if (button != null && button.Text.StartsWith("창 버튼 ", StringComparison.Ordinal)) { button.PerformClick(); break; }
            }
            Check(Convert.ToInt32(Field("nativeCount")) == 1, "Programmatic native button handler is captured");
            await Within(Invoke("Stop"), 5000, "Native stop confirmation deadline");
            var stopped = await Snapshot();
            Check(!(bool)Field("recording") && !(bool)stopped["recording"], "Stop ends both native and web recording");
            capturedReport = await Report();
            var decoded = Object(json.DeserializeObject(json.Serialize(capturedReport)));
            var collection = Object(decoded["collection"]);
            Check(Convert.ToInt32(decoded["schemaVersion"]) == 5 && (string)decoded["toolVersion"] == "click-diagnostic-5", "Saved report uses the r5 native schema");
            Check((string)collection["status"] == "captured", "Stopped report is captured after web collection was confirmed");
            Check((bool)collection["webStartConfirmed"] && (bool)collection["webSessionMatched"], "Stopped report retains matching session provenance");
            Check(!(bool)collection["cleanupPending"], "Stop cleanup has completed");
            Check(Convert.ToInt32(Object(decoded["web"])["testCount"]) == 1, "Saved native report contains the web test evidence");
            Save("captured-report.json", capturedReport);
            await CompareWindow(environment, (string)Field("sessionId"));
            var originalAfterComparison = await Snapshot();
            Check((string)originalAfterComparison["sessionId"] == (string)Field("sessionId") && Convert.ToInt32(originalAfterComparison["testCount"]) == 1 && !(bool)originalAfterComparison["recording"],
                "Comparison leaves the original stopped recording unchanged");
            foreach (string mode in new string[] { "lightweight", "detailed" })
            {
                var modeControl = (ComboBox)Field("observationMode");
                var rawControl = (CheckBox)Field("rawObservation");
                Check(modeControl.Enabled && rawControl.Enabled, "Observation switches unlock after stop: " + mode);
                modeControl.SelectedIndex = mode == "lightweight" ? 1 : 0;
                rawControl.Checked = false;
                await Within(Invoke("Start"), 12000, "Mode capture start: " + mode);
                var modeStart = await Snapshot();
                Check((string)modeStart["observationMode"] == mode && (string)modeStart["sessionId"] != (string)started["sessionId"], "Mode and fresh session reach the actual WebView: " + mode);
                await view.CoreWebView2.ExecuteScriptAsync("document.querySelector('#click-diagnostic-test').click()");
                await Task.Delay(100);
                var modeReport = Object(json.DeserializeObject(json.Serialize(await Report())));
                var config = Object(modeReport["observationConfiguration"]);
                Check((string)config["webMode"] == mode && !(bool)config["rawInputRequested"], "Saved mode configuration matches native controls: " + mode);
                var raw = Object(Object(modeReport["inputObservation"])["rawInput"]);
                Check(!(bool)raw["registrationAttempted"] && !(bool)raw["active"], "Raw-off capture does not register Raw Input: " + mode);
                Check(Convert.ToInt32(Object(modeReport["web"])["testCount"]) == 1, "Raw-off mode preserves the web test handler: " + mode);
                Check((string)Object(modeReport["supportMatrix"])["webViewBrowserChildMessages"] == "not_observed_cross_process", "Saved report exposes native delivery coverage boundaries: " + mode);
                Save("mode-" + mode + "-raw-off.json", modeReport);
                await Within(Invoke("Stop"), 5000, "Mode capture stop: " + mode);
            }
            ExitCode = 0;
            Save("result.json", new { passed = true, checks = checks, runtime = runtime, durationMs = elapsed.ElapsedMilliseconds,
                inputMode = "programmatic native PerformClick and DOM click; no physical pointer delivery tested",
                isolatedUserData = profile, applicationBackendStarted = false, installedAppModified = false });
        }
        catch (Exception error)
        {
            Save("result.json", new { passed = false, checks = checks, runtime = runtime, durationMs = elapsed.ElapsedMilliseconds,
                exception = error.GetType().Name, error = error.Message, applicationBackendStarted = false, installedAppModified = false });
        }
        finally { Close(); }
    }
}
