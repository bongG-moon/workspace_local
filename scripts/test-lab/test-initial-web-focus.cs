// Compiled together with the unchanged production DesktopWindow source.
// These are native focus/lifecycle guard checks, not a browser or DOM input test.
// Only owned fixture forms are activated. No keyboard/mouse input is injected.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.WinForms;

internal static class InitialWebFocusTests
{
    private static readonly BindingFlags Private = BindingFlags.Instance | BindingFlags.NonPublic;
    private static readonly Type Host = typeof(DesktopWindow);
    private static readonly List<object> Cases = new List<object>();
    private static Exception asynchronousFailure;
    [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] private static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32.dll")] private static extern IntPtr GetFocus();
    [DllImport("user32.dll")] private static extern IntPtr SetFocus(IntPtr window);
    [DllImport("user32.dll")] private static extern IntPtr GetCapture();
    [DllImport("user32.dll")] private static extern short GetAsyncKeyState(int key);

    private static void Check(bool condition, string message)
    { if (!condition) throw new InvalidOperationException(message); }
    private static void Set(DesktopWindow window, string name, object value)
    { Host.GetField(name, Private).SetValue(window, value); }
    private static bool Flag(DesktopWindow window, string name)
    { return (bool)Host.GetField(name, Private).GetValue(window); }
    private static void Queue(DesktopWindow window)
    { Host.GetMethod("QueueInitialWebFocus", Private).Invoke(window, null); }
    private static void Drain(DesktopWindow window)
    {
        var elapsed = Stopwatch.StartNew();
        do
        {
            Application.DoEvents(); // Test driver only: the product method remains unchanged.
            if (asynchronousFailure != null) throw asynchronousFailure;
            if (!Flag(window, "initialWebFocusQueued")) return;
            Thread.Sleep(1);
        } while (elapsed.ElapsedMilliseconds < 2000);
        throw new TimeoutException("The queued production focus callback did not finish.");
    }
    private static DesktopWindow NewWindow(string profile)
    {
        var window = new DesktopWindow(new Dictionary<string, object> {
            {"url", "http://127.0.0.1:49152/#token=" + new string('a', 48)},
            {"profile", Path.GetFullPath(profile)}, {"background", false}, {"theme", "dark"}
        });
        // Exclude parent stdin and real browser initialization only. All Form
        // activation and the reflected production focus method remain intact.
        Set(window, "controlReaderStarted", true);
        Set(window, "initializing", true);
        window.WindowState = FormWindowState.Normal;
        window.StartPosition = FormStartPosition.Manual;
        window.Bounds = new Rectangle(80, 80, 760, 540);
        window.Text = "AX initial-focus guard fixture";
        window.ShowInTaskbar = false;
        return window;
    }
    private static WebView2 NewView(DesktopWindow window)
    {
        var view = new WebView2 { Dock = DockStyle.Fill, TabStop = false };
        window.Controls.Add(view);
        Set(window, "view", view);
        return view;
    }
    private static void Prepare(DesktopWindow window, WebView2 view)
    {
        Set(window, "initialWebFocusPending", false);
        Set(window, "webNavigationReady", false);
        Set(window, "exiting", false);
        Set(window, "view", view);
        window.ActiveControl = null;
        window.Activate();
        SetForegroundWindow(window.Handle);
        SetFocus(window.Handle);
        Application.DoEvents();
        Check(GetForegroundWindow() == window.Handle, "Environment: fixture is not foreground; no input was sent.");
        Check(GetFocus() == window.Handle, "Environment: could not establish empty host focus.");
        Check(GetCapture() == IntPtr.Zero, "Environment: unexpected mouse capture before the case.");
        foreach (int button in new[] {1, 2, 4, 5, 6})
            Check((GetAsyncKeyState(button) & 0x8000) == 0, "Environment: a user mouse button is held; no input was sent.");
        Check(!Flag(window, "initialWebFocusQueued"), "A previous focus callback remained queued.");
        Set(window, "webNavigationReady", true);
        Set(window, "initialWebFocusPending", true);
    }
    private static void Case(string name, Action action)
    {
        var time = Stopwatch.StartNew();
        try { action(); Cases.Add(new {name=name, ok=true, elapsedMs=time.ElapsedMilliseconds}); }
        catch (Exception error)
        {
            Cases.Add(new {name=name, ok=false, elapsedMs=time.ElapsedMilliseconds, error=error.ToString()});
            throw;
        }
    }
    private static void Verify(DesktopWindow window, WebView2 initial, string profile)
    {
        Check(initial.CoreWebView2 == null, "This guard fixture unexpectedly initialized a browser.");
        WebView2 view = initial;
        int initialFocusEvents = 0;
        view.GotFocus += delegate { initialFocusEvents++; };
        using (var native = new Button {Text="Native focus fixture", TabStop=false, Size=new Size(160, 30)})
        using (var other = new Form {Text="Other foreground fixture", ShowInTaskbar=false,
            StartPosition=FormStartPosition.Manual, Bounds=new Rectangle(120, 120, 240, 160)})
        {
            window.Controls.Add(native); native.BringToFront();
            Case("no_host_handle_resets_queue_flag", delegate {
                using (var unshown = NewWindow(profile))
                {
                    var target = NewView(unshown);
                    Set(unshown, "initialWebFocusPending", true); Set(unshown, "webNavigationReady", true);
                    Check(!unshown.IsHandleCreated, "Fixture unexpectedly created a host HWND.");
                    Queue(unshown);
                    Check(!Flag(unshown, "initialWebFocusQueued") && Flag(unshown, "initialWebFocusPending"),
                        "Failed BeginInvoke left focus permanently queued or consumed the pending request.");
                    Check(!target.IsHandleCreated, "An unshown focus request created the view HWND.");
                }
            });
            Case("navigation_not_ready_does_not_queue", delegate {
                Prepare(window, view); Set(window, "webNavigationReady", false); Queue(window); Drain(window);
                Check(GetFocus() == window.Handle && Flag(window, "initialWebFocusPending"), "Focus moved before navigation was ready.");
            });
            Case("missing_view_does_not_queue", delegate {
                Prepare(window, view); Set(window, "view", null); Queue(window); Drain(window);
                Check(GetFocus() == window.Handle && Flag(window, "initialWebFocusPending"), "Missing view consumed initial focus.");
                Set(window, "view", view);
            });
            Case("disposed_view_does_not_queue", delegate {
                Prepare(window, view);
                using (var disposed = new WebView2())
                {
                    disposed.Dispose(); Set(window, "view", disposed); Queue(window); Drain(window);
                    Check(GetFocus() == window.Handle && Flag(window, "initialWebFocusPending"), "Disposed view changed focus state.");
                }
                Set(window, "view", view);
            });
            Case("foreground_host_focuses_once_and_coalesces_queue", delegate {
                Prepare(window, view); int before = initialFocusEvents;
                Queue(window); Queue(window);
                Check(Flag(window, "initialWebFocusQueued"), "Eligible initial focus was not queued.");
                Drain(window);
                Check(view.ContainsFocus && !Flag(window, "initialWebFocusPending"), "Eligible initial native focus did not complete.");
                Check(initialFocusEvents == before + 1, "Repeated queue requests produced extra focus transitions.");
                Queue(window); Drain(window);
                Check(initialFocusEvents == before + 1, "Completed initial focus ran again.");
            });
            Case("already_focused_view_consumes_pending_without_refocus", delegate {
                Set(window, "initialWebFocusPending", true); int before = initialFocusEvents;
                Check(view.ContainsFocus, "Previous native view focus was not retained."); Queue(window); Drain(window);
                Check(!Flag(window, "initialWebFocusPending") && initialFocusEvents == before, "Existing view focus was repeated.");
            });
            Case("native_control_focus_is_preserved_and_not_retried", delegate {
                Prepare(window, view); Check(native.Focus(), "Could not focus owned native button.");
                Queue(window); Drain(window);
                Check(native.ContainsFocus && !Flag(window, "initialWebFocusPending"), "Initial focus stole native-control focus.");
                window.ActiveControl = null; SetFocus(window.Handle); Queue(window); Drain(window);
                Check(GetFocus() == window.Handle, "Later queue retried after deliberate native-control focus.");
            });
            Case("focus_changed_after_queue_is_preserved", delegate {
                Prepare(window, view); Queue(window); Check(native.Focus(), "Could not change focus while callback was queued.");
                Drain(window);
                Check(native.ContainsFocus && !Flag(window, "initialWebFocusPending"), "Queued callback overwrote newer native focus.");
            });
            Case("capture_defers_focus_and_release_allows_retry", delegate {
                Prepare(window, view); native.Capture = true;
                try
                {
                    Check(GetCapture() == native.Handle, "Could not establish owned test capture."); Queue(window); Drain(window);
                    Check(GetFocus() == window.Handle && GetCapture() == native.Handle && Flag(window, "initialWebFocusPending"),
                        "Initial focus interrupted capture or consumed its retry.");
                }
                finally { native.Capture = false; }
                Queue(window); Drain(window);
                Check(view.ContainsFocus && !Flag(window, "initialWebFocusPending"), "Focus did not complete after capture ended.");
            });
            Case("other_foreground_window_is_not_activated_away", delegate {
                Prepare(window, view); other.Show(); other.Activate(); SetForegroundWindow(other.Handle); SetFocus(other.Handle);
                Application.DoEvents(); Check(GetForegroundWindow() == other.Handle, "Could not establish other owned foreground window.");
                Queue(window); Drain(window);
                Check(GetForegroundWindow() == other.Handle && !view.ContainsFocus && Flag(window, "initialWebFocusPending"),
                    "Queued focus activated a background host or consumed its retry.");
                // Production Activated event retries the pending focus.
                window.ActiveControl = null; window.Activate(); SetForegroundWindow(window.Handle); SetFocus(window.Handle);
                Drain(window);
                Check(view.ContainsFocus && !Flag(window, "initialWebFocusPending"), "Reactivation did not retry initial focus.");
                other.Hide();
            });
            Case("navigation_changes_after_queue_preserve_pending", delegate {
                Prepare(window, view); Queue(window); Set(window, "webNavigationReady", false); Drain(window);
                Check(GetFocus() == window.Handle && Flag(window, "initialWebFocusPending"), "Queued focus ignored navigation state change.");
            });
            Case("exit_after_queue_does_not_focus", delegate {
                Prepare(window, view); Queue(window); Set(window, "exiting", true); Drain(window);
                Check(GetFocus() == window.Handle && Flag(window, "initialWebFocusPending"), "Queued focus ran during exit.");
                Set(window, "exiting", false);
            });
            Case("replaced_queued_view_retries_current_view", delegate {
                Prepare(window, view); int oldEvents = initialFocusEvents; var old = view; Queue(window);
                view = NewView(window); int newEvents = 0; view.GotFocus += delegate { newEvents++; };
                window.ActiveControl = null; SetFocus(window.Handle); Drain(window);
                Check(view.ContainsFocus && !Flag(window, "initialWebFocusPending"), "Replacement view lost the pending initial focus request.");
                Check(initialFocusEvents == oldEvents && newEvents == 1, "Stale callback focused the old view or refocused the new view.");
                window.Controls.Remove(old); old.Dispose();
            });
            Case("disposed_host_cancels_queued_callback_without_async_error", delegate {
                using (var closing = NewWindow(profile))
                {
                    var target = NewView(closing); closing.Show(); Prepare(closing, target); Queue(closing);
                    closing.Dispose(); Application.DoEvents();
                    Check(closing.IsDisposed && target.IsDisposed, "Closing fixture leaked its owned view.");
                    Check(asynchronousFailure == null, "Disposed host left a failing queued focus callback.");
                }
            });
            Check(view.CoreWebView2 == null, "A native focus guard unexpectedly initialized a browser.");
        }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        Check(args.Length == 1, "Usage: TestInitialWebFocus.exe <report.json>");
        Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
        Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
        Application.ThreadException += delegate(object sender, ThreadExceptionEventArgs e) { asynchronousFailure = e.Exception; };
        string reportPath = Path.GetFullPath(args[0]);
        string unusedProfile = Path.Combine(Path.GetDirectoryName(reportPath), "unused-profile");
        Exception failure = null;
        using (var window = NewWindow(unusedProfile))
        {
            var view = NewView(window);
            window.Shown += delegate {
                window.BeginInvoke((Action)delegate {
                    try { Verify(window, view, unusedProfile); }
                    catch (Exception error) { failure = error; }
                    finally { Set(window, "exiting", true); window.Close(); }
                });
            };
            Application.Run(window);
        }
        var report = new {format=1, ok=failure == null, scope="native_initial_focus_guards_only",
            productionHostCompiledWithoutTestRewrite=true, browserInitialized=false,
            domFocusVerified=false, injectedInput=false, activatedWindows="owned_fixture_forms_only",
            cases=Cases, error=failure == null ? null : failure.ToString()};
        string json = new JavaScriptSerializer().Serialize(report);
        File.WriteAllText(reportPath, json); Console.WriteLine(json);
        return failure == null ? 0 : 1;
    }
}
