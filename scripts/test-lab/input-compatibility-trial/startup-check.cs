// Controller-creation validation only: no visible window and no input injection.
// Compiled alongside the exact prepared DesktopWindow source.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.WinForms;

internal static class InputTrialStartupCheck
{
    [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
    private static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 4 * 1024 * 1024 };
    private static readonly List<object> Results = new List<object>();
    private const BindingFlags Hidden = BindingFlags.Instance | BindingFlags.NonPublic;
    private static string output;
    private static bool running;
    private static int exitCode = 1;
    private static object Read(object target, string name) { return target.GetType().GetField(name, Hidden).GetValue(target); }
    [STAThread] private static int Main(string[] args)
    {
        if (args.Length != 1) return 2;
        output = Path.GetFullPath(args[0]); Directory.CreateDirectory(output);
        Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
        Application.Idle += async delegate { if (running) return; running = true; await Run(); };
        Application.Run(new ApplicationContext());
        return exitCode;
    }
    private static async Task Run()
    {
        string error = null;
        try {
            await Variant("unset", false, null, true);
            await Variant("explicit-false", false, false, true);
            await Variant("explicit-true", true, true, true);
            await Variant("invalid", false, null, false);
            await Variant("explicit-true", false, null, false);
            exitCode = 0;
        } catch (Exception exception) { error = exception.GetType().Name + ": " + exception.Message; }
        finally {
            File.WriteAllText(Path.Combine(output, "startup-result.json"), Json.Serialize(new {
                passed = exitCode == 0, cases = Results, error = error,
                scope = "Actual staged DesktopWindow controller creation with hidden windows and independent profiles. No mouse, keyboard, drag, real Claude or Windows 10 improvement test."
            }));
            Application.ExitThread();
        }
    }
    private static async Task Variant(string variant, bool hostRequest, bool? expectedReadback, bool expectedSuccess)
    {
        string directory = Path.Combine(output, (Results.Count + 1) + "-" + variant);
        Directory.CreateDirectory(directory);
        Environment.SetEnvironmentVariable("AX_CLICK_INPUT_VARIANT", variant);
        Environment.SetEnvironmentVariable("AX_CLICK_TRACE_MODE", "light");
        Environment.SetEnvironmentVariable("AX_CLICK_TRACE_DIR", directory);
        IntPtr foreground = GetForegroundWindow();
        var window = new DesktopWindow(new Dictionary<string, object> {
            {"url", "http://127.0.0.1:1/#token=" + new string('A', 40)},
            {"profile", Path.Combine(directory, "profile")}, {"background", false},
            {"hostInputProcessing", hostRequest}, {"theme", "light"}
        });
        try {
            // No stdio reader is needed for this owned test instance. Do not Show it.
            typeof(DesktopWindow).GetField("controlReaderStarted", Hidden).SetValue(window, true);
            IntPtr handle = window.Handle;
            var initialization = (Task)typeof(DesktopWindow).GetMethod("InitializeView", Hidden).Invoke(window, null);
            if (await Task.WhenAny(initialization, Task.Delay(45000)) != initialization) throw new TimeoutException("Controller initialization");
            await initialization;
            string status = (string)Read(window, "inputTrialCreationStatus");
            bool success = status == "created" && (bool)Read(window, "started");
            bool? readback = (bool?)Read(window, "inputTrialOptionReadback");
            bool foregroundUnchanged = GetForegroundWindow() == foreground;
            var view = (WebView2)Read(window, "view");
            string runtime = success ? view.CoreWebView2.Environment.BrowserVersionString : null;
            if (success != expectedSuccess || (success && readback != expectedReadback))
                throw new InvalidOperationException("Unexpected creation result for " + variant);
            if (!foregroundUnchanged || window.Visible) throw new InvalidOperationException("Hidden startup changed foreground/visibility");
            Results.Add(new { variant = variant, hostRequested = hostRequest, initialized = success,
                creationStatus = status, optionReadback = readback, runtime = runtime,
                foregroundUnchanged = foregroundUnchanged, visible = window.Visible });
            if (success) {
                var trace = (ClickTraceSession)Read(window, "clickTrace");
                await (Task)typeof(ClickTraceSession).GetMethod("StopAsync", Hidden).Invoke(trace, null);
            }
        } finally {
            typeof(DesktopWindow).GetMethod("Exit", Hidden).Invoke(window, null);
            window.Dispose();
        }
    }
}
