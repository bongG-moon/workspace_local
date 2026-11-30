// Dedicated Windows host. No browser profile, credentials, installer or generic
// web-to-native bridge. The parent owns its lifetime through private stdio pipes.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal static class DesktopProgram
{
    internal static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 16384 };
    private static readonly object OutputLock = new object();
    internal static void Emit(object value)
    {
        lock (OutputLock)
        {
            try { Console.Out.WriteLine(Json.Serialize(value)); Console.Out.Flush(); }
            catch (IOException) { /* Parent pipe has closed. EOF ends the host. */ }
        }
    }
    internal static string ReadLine()
    {
        var line = new StringBuilder();
        for (int n; (n = Console.In.Read()) != -1; )
        {
            if (n == '\n') return line.ToString().TrimEnd('\r');
            if (line.Length >= 16384) throw new InvalidDataException();
            line.Append((char)n);
        }
        return null;
    }
    [STAThread]
    private static int Main()
    {
        try
        {
            // A winexe has no console code page. Set stream encodings without
            // calling SetConsoleCP, which fails for redirected GUI processes.
            Console.SetIn(new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false)));
            Console.SetOut(new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true });
            WorkspaceTaskbar.SetProcessIdentity();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            var input = ReadLine();
            if (input == null) return 0;
            var config = Json.Deserialize<Dictionary<string, object>>(input);
            Application.Run(new DesktopWindow(config));
            return 0;
        }
        catch (Exception e)
        {
            // No exception text, URL, environment, auth fragment or file paths.
            Emit(new { type = "error", code = 47, hresult = e.HResult, stage = "host_startup" });
            return 47;
        }
    }
}


// One stable, version-independent identity for the entry EXE and visible host.
// Shell properties are written once per handle, with no process polling.
internal static class WorkspaceTaskbar
{
    internal const string AppId = "AX.Workspace.ClickDiagnostic";
    [System.Runtime.InteropServices.DllImport("shell32.dll", CharSet = System.Runtime.InteropServices.CharSet.Unicode)]
    private static extern int SetCurrentProcessExplicitAppUserModelID(string value);
    [System.Runtime.InteropServices.DllImport("shell32.dll")]
    private static extern int SHGetPropertyStoreForWindow(IntPtr hwnd, ref Guid iid,
        [System.Runtime.InteropServices.MarshalAs(System.Runtime.InteropServices.UnmanagedType.Interface)] out IPropertyStore store);
    [System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Sequential)]
    private struct PropertyKey
    {
        internal Guid format;
        internal uint id;
        internal PropertyKey(uint value) { format = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"); id = value; }
    }
    [System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Explicit, Size = 24)]
    private struct PropVariant
    {
        [System.Runtime.InteropServices.FieldOffset(0)] internal ushort type;
        [System.Runtime.InteropServices.FieldOffset(8)] internal IntPtr pointer;
        [System.Runtime.InteropServices.FieldOffset(8)] internal short boolean;
    }
    [System.Runtime.InteropServices.ComImport,
     System.Runtime.InteropServices.Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"),
     System.Runtime.InteropServices.InterfaceType(System.Runtime.InteropServices.ComInterfaceType.InterfaceIsIUnknown)]
    private interface IPropertyStore
    {
        void GetCount(out uint count);
        void GetAt(uint index, out PropertyKey key);
        void GetValue(ref PropertyKey key, out PropVariant value);
        void SetValue(ref PropertyKey key, ref PropVariant value);
        void Commit();
    }
    internal static void SetProcessIdentity()
    { SetCurrentProcessExplicitAppUserModelID(AppId); }
    private static void Set(IPropertyStore store, uint id, string text)
    {
        var key = new PropertyKey(id);
        var value = new PropVariant { type = 31, pointer = System.Runtime.InteropServices.Marshal.StringToCoTaskMemUni(text) };
        try { store.SetValue(ref key, ref value); }
        finally { System.Runtime.InteropServices.Marshal.FreeCoTaskMem(value.pointer); }
    }
    internal static void Apply(IntPtr hwnd)
    {
        IPropertyStore store = null;
        try
        {
            Guid iid = typeof(IPropertyStore).GUID;
            System.Runtime.InteropServices.Marshal.ThrowExceptionForHR(SHGetPropertyStoreForWindow(hwnd, ref iid, out store));
            string command = Environment.GetEnvironmentVariable("COMPANY_WORKSPACE_RELAUNCH_COMMAND");
            string icon = Environment.GetEnvironmentVariable("COMPANY_WORKSPACE_RELAUNCH_ICON");
            bool valid = !String.IsNullOrEmpty(icon) && Path.IsPathRooted(icon) && File.Exists(icon) &&
                String.Equals(Path.GetExtension(icon), ".exe", StringComparison.OrdinalIgnoreCase) &&
                !String.IsNullOrEmpty(command) && command.Length < 8192 &&
                command.StartsWith("\"" + icon + "\"", StringComparison.Ordinal) &&
                command.IndexOfAny(new char[] {'\r', '\n', '\0'}) < 0;
            if (valid)
            {
                Set(store, 2, command);
                Set(store, 3, "\"" + icon + "\",0");
                Set(store, 4, "AX Workspace");
            }
            else
            {
                // Direct development/VBS hosts need a parent pipe and cannot
                // relaunch standalone. Never create an unusable host-only pin.
                var key = new PropertyKey(9);
                var value = new PropVariant { type = 11, boolean = -1 };
                store.SetValue(ref key, ref value);
            }
            // Set ID after relaunch metadata, as required by the Shell contract.
            Set(store, 5, AppId);
            store.Commit();
        }
        catch (Exception) { /* Shell integration must never prevent opening work. */ }
        finally { if (store != null) System.Runtime.InteropServices.Marshal.ReleaseComObject(store); }
    }
}

internal static class WorkspaceAppearance
{
    internal static bool Valid(string theme)
    { return theme == "light" || theme == "dark" || theme == "system"; }
    internal static bool IsDark(string theme)
    {
        if (theme != "system") return theme == "dark";
        try
        {
            using (var key = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", false))
                return key != null && Convert.ToInt32(key.GetValue("AppsUseLightTheme", 1)) == 0;
        }
        catch { return false; }
    }
    internal static int ColorRef(Color color) { return color.R | color.G << 8 | color.B << 16; }
}

internal sealed class DesktopWindow : Form
{
    private readonly Uri home;
    private readonly string profile;
    private readonly bool background;
    private readonly bool adminApiBridge;
    // File/catalog reads and large uploads may take seconds. Keep a bounded
    // lane for interactive POSTs so those reads cannot queue a clicked control.
    private readonly SemaphoreSlim apiGate = new SemaphoreSlim(4, 4);
    private readonly SemaphoreSlim readGate = new SemaphoreSlim(4, 4);
    private readonly SemaphoreSlim uploadGate = new SemaphoreSlim(1, 1);
    // Event long-polls can last 20 seconds, including requests from a view
    // that was just switched. They must never occupy command/control slots.
    private readonly SemaphoreSlim eventGate = new SemaphoreSlim(4, 4);
    // Only the selected conversation owns a long-poll. WebView fetch aborts
    // do not propagate to HttpWebRequest, so a replacement must cancel it here.
    private CancellationTokenSource activeEventPoll;
    private WebView2 view;
    private Panel recovery;
    private bool exiting, started, initializing, controlReaderStarted;
    private string runtimeVersion;
    private ClickDiagnosticPanel clickDiagnostic;
    private WorkspaceNotificationCard notificationCard;
    private string appearance;
    private bool darkAppearance, highContrastAppearance;
    private bool zoomFeedbackPending, zoomFeedbackRunning, zoomFeedbackVisible;

    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern bool ShowWindow(IntPtr window, int command);
    [System.Runtime.InteropServices.DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);

    internal DesktopWindow(Dictionary<string, object> config)
    {
        home = new Uri((string)config["url"]);
        if (home.Scheme != "http" || home.Host != "127.0.0.1" || home.IsDefaultPort ||
            home.AbsolutePath != "/" || home.Query != "" || home.UserInfo != "" ||
            !Regex.IsMatch(home.Fragment, "^#token=[A-Za-z0-9_-]{40,100}$")) throw new InvalidDataException();
        profile = (string)config["profile"];
        if (!Path.IsPathRooted(profile) || profile != Path.GetFullPath(profile)) throw new InvalidDataException();
        background = config.ContainsKey("background") && (bool)config["background"];
        adminApiBridge = config.ContainsKey("adminApiBridge") && (bool)config["adminApiBridge"];
        object configuredTheme;
        appearance = config.TryGetValue("theme", out configuredTheme) ? configuredTheme as string : "light";
        if (!WorkspaceAppearance.Valid(appearance)) throw new InvalidDataException();
        // This title is also verified by WindowsAttention.owned/binding_title.
        // Edition information belongs in the diagnostic report, not this identity.
        Text = "AX Workspace 클릭 점검";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        AutoScaleMode = AutoScaleMode.Dpi;
        ApplyAppearance();
        Font = new Font("Segoe UI", 10);
        MinimumSize = new Size(720, 520);
        var area = Screen.PrimaryScreen.WorkingArea;
        Size = new Size(Math.Min(1440, area.Width - 32), Math.Min(940, area.Height - 32));
        StartPosition = FormStartPosition.CenterScreen;
        WindowState = FormWindowState.Maximized;
        Shown += async delegate { await InitializeView(); };
        FormClosing += delegate(object sender, FormClosingEventArgs e)
        {
            if (exiting || e.CloseReason != CloseReason.UserClosing) return;
            e.Cancel = true;
            if (background) { Hide(); DesktopProgram.Emit(new { type = "hidden" }); }
            else DesktopProgram.Emit(new { type = "close_requested" });
        };
        FormClosed += delegate
        {
            CancelEventPoll();
            SystemEvents.UserPreferenceChanged -= UserPreferenceChanged;
            if (notificationCard != null) notificationCard.Finish(false);
            if (view != null) view.Dispose();
        };
        HandleCreated += delegate
        {
            ApplyAppearance();
            WorkspaceTaskbar.Apply(Handle);
            if (controlReaderStarted) return;
            controlReaderStarted = true;
            var reader = new Thread(ReadCommands) { IsBackground = true, Name = "Workspace desktop control" };
            reader.Start();
        };
        SystemEvents.UserPreferenceChanged += UserPreferenceChanged;
        clickDiagnostic = new ClickDiagnosticPanel(this, delegate { return view; }, delegate { return runtimeVersion; });
        Controls.Add(clickDiagnostic);
    }

    private void UserPreferenceChanged(object sender, UserPreferenceChangedEventArgs e)
    {
        // Event driven only. Explicit light/dark choices ignore system theme
        // changes, while Windows high contrast always takes precedence.
        if (exiting || IsDisposed || !IsHandleCreated) return;
        if (appearance != "system" && highContrastAppearance == SystemInformation.HighContrast) return;
        try { BeginInvoke((Action)delegate { if (!exiting && !IsDisposed) ApplyAppearance(); }); }
        catch (InvalidOperationException) { }
    }

    private void ApplyAppearance()
    {
        highContrastAppearance = SystemInformation.HighContrast;
        darkAppearance = !highContrastAppearance && WorkspaceAppearance.IsDark(appearance);
        BackColor = highContrastAppearance ? SystemColors.Window : darkAppearance
            ? Color.FromArgb(29, 31, 42) : Color.FromArgb(240, 242, 248);
        ForeColor = highContrastAppearance ? SystemColors.WindowText : darkAppearance
            ? Color.FromArgb(236, 237, 245) : Color.FromArgb(44, 49, 67);
        if (view != null)
        {
            try
            {
                view.DefaultBackgroundColor = BackColor;
                if (view.CoreWebView2 != null)
                    view.CoreWebView2.Profile.PreferredColorScheme = highContrastAppearance || appearance == "system"
                        ? CoreWebView2PreferredColorScheme.Auto : darkAppearance
                        ? CoreWebView2PreferredColorScheme.Dark : CoreWebView2PreferredColorScheme.Light;
            }
            catch { /* A recovering WebView must not break the native theme command. */ }
        }
        if (IsHandleCreated)
        {
            try
            {
                int dark = darkAppearance ? 1 : 0;
                if (DwmSetWindowAttribute(Handle, 20, ref dark, 4) != 0)
                    DwmSetWindowAttribute(Handle, 19, ref dark, 4);
                int caption = highContrastAppearance ? -1 : WorkspaceAppearance.ColorRef(darkAppearance
                    ? Color.FromArgb(36, 38, 51) : Color.FromArgb(233, 231, 246));
                int text = highContrastAppearance ? -1 : WorkspaceAppearance.ColorRef(darkAppearance
                    ? ForeColor : Color.FromArgb(57, 50, 92));
                int border = highContrastAppearance ? -1 : WorkspaceAppearance.ColorRef(darkAppearance
                    ? Color.FromArgb(59, 61, 80) : Color.FromArgb(220, 216, 238));
                DwmSetWindowAttribute(Handle, 35, ref caption, 4);
                DwmSetWindowAttribute(Handle, 36, ref text, 4);
                DwmSetWindowAttribute(Handle, 34, ref border, 4);
            }
            catch { /* Windows 10 may not implement per-window caption colors. */ }
        }
        if (recovery != null)
        {
            recovery.BackColor = BackColor; recovery.ForeColor = ForeColor;
            foreach (Control child in recovery.Controls)
            {
                child.BackColor = BackColor; child.ForeColor = ForeColor;
                var button = child as Button;
                if (button != null) { button.UseVisualStyleBackColor = false; button.FlatStyle = FlatStyle.Flat; }
            }
        }
        if (notificationCard != null) notificationCard.SetAppearance(darkAppearance);
    }

    private void SetAppearance(Dictionary<string, object> input, int id)
    {
        object value;
        input.TryGetValue("theme", out value);
        string selected = value as string;
        if (!WorkspaceAppearance.Valid(selected))
        { DesktopProgram.Emit(new { type = "ack", id = id, ok = false }); return; }
        appearance = selected;
        ApplyAppearance();
        DesktopProgram.Emit(new { type = "ack", id = id, ok = true, theme = appearance });
    }

    private bool SameOrigin(string value)
    {
        Uri uri;
        return Uri.TryCreate(value, UriKind.Absolute, out uri) && uri.Scheme == home.Scheme &&
            uri.Host == home.Host && uri.Port == home.Port && uri.UserInfo == "";
    }

    internal static bool TryManualTarget(Uri home, string value, bool userInitiated, out Uri target)
    {
        target = null;
        if (!userInitiated || home == null || !home.IsAbsoluteUri ||
            home.Scheme != "http" || home.Host != "127.0.0.1" || home.IsDefaultPort || home.UserInfo != "") return false;
        // Only the two bundled public documents, with safe guide anchors.
        // Match raw text before parsing to reject queries/normalized traversal.
        string origin = home.GetLeftPart(UriPartial.Authority);
        string guide = origin + "/manual/guide";
        string story = origin + "/manual/AX_WORKSPACE_STORY.html";
        bool allowed = String.Equals(value, guide, StringComparison.Ordinal) ||
            String.Equals(value, story, StringComparison.Ordinal);
        if (!allowed && value != null && value.StartsWith(guide + "#", StringComparison.Ordinal))
            allowed = Regex.IsMatch(value.Substring(guide.Length + 1), "^[a-z][a-z0-9-]{0,63}$");
        if (!allowed) return false;
        target = new Uri(value, UriKind.Absolute);
        return true;
    }

    private void OpenManual(Uri target)
    {
        // Leave the WebView2 callback before opening a program or an owned
        // failure dialog. The existing app window and its navigation stay put.
        BeginInvoke(new Action(delegate
        {
            if (exiting || IsDisposed) return;
            try { Process.Start(new ProcessStartInfo(target.AbsoluteUri) { UseShellExecute = true }); }
            catch
            {
                DesktopProgram.Emit(new { type = "manual_link_failed" });
                MessageBox.Show(this, "도움말 자료를 열지 못했습니다. 기본 브라우저가 실행되는지 확인한 뒤 다시 눌러 주세요.",
                    "AX Workspace 도움말", MessageBoxButtons.OK, MessageBoxIcon.Information);
            }
        }));
    }

    // The WebView controller owns browser zoom, independently of Windows DPI.
    // Publish only its actual factor through this fixed, one-way page call.
    // No web-to-native bridge, devicePixelRatio guess, polling or extra process.
    private async void PublishZoomFeedback(bool visible)
    {
        zoomFeedbackPending = true;
        zoomFeedbackVisible = zoomFeedbackVisible || visible;
        if (zoomFeedbackRunning) return;
        zoomFeedbackRunning = true;
        try
        {
            while (zoomFeedbackPending && !exiting && !IsDisposed)
            {
                bool show = zoomFeedbackVisible;
                zoomFeedbackPending = zoomFeedbackVisible = false;
                var current = view;
                if (current == null || current.IsDisposed || current.CoreWebView2 == null) continue;
                var core = current.CoreWebView2;
                Uri source;
                if (!Uri.TryCreate(core.Source, UriKind.Absolute, out source) ||
                    !SameOrigin(core.Source) || source.AbsolutePath != "/") continue;
                var payload = new JavaScriptSerializer().Serialize(new { factor = current.ZoomFactor, visible = show });
                try
                {
                    await core.ExecuteScriptAsync("(function(){var feedback=globalThis.WorkspaceZoomFeedback;" +
                        "if(feedback&&typeof feedback.update==='function')feedback.update(" + payload + ");})()");
                }
                catch { /* Closing/recovering a WebView must never break zoom or input. */ }
            }
        }
        catch { /* Native recovery may invalidate the controller between events. */ }
        finally { zoomFeedbackRunning = false; }
    }

    private async Task InitializeView()
    {
        if (initializing || exiting) return;
        initializing = true;
        string stage = "runtime_discovery";
        try
        {
            runtimeVersion = CoreWebView2Environment.GetAvailableBrowserVersionString();
            var options = new CoreWebView2EnvironmentOptions();
            options.ExclusiveUserDataFolderAccess = true;
            stage = "environment_creation";
            var environment = await CoreWebView2Environment.CreateAsync(null, profile, options);
            runtimeVersion = environment.BrowserVersionString;
            if (exiting) return;
            stage = "control_creation";
            CancelEventPoll();
            if (view != null) { Controls.Remove(view); view.Dispose(); }
            view = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = BackColor, AllowExternalDrop = true };
            Controls.Add(view);
            stage = "controller_creation";
            await view.EnsureCoreWebView2Async(environment);
            if (exiting) return;
            stage = "view_configuration";
            var core = view.CoreWebView2;
            view.ZoomFactorChanged += delegate { PublishZoomFeedback(true); };
            ApplyAppearance();
            core.Settings.IsStatusBarEnabled = false;
            core.Settings.AreDevToolsEnabled = false;
            core.Settings.AreHostObjectsAllowed = false;
            core.Settings.IsWebMessageEnabled = false;
            core.Settings.IsBuiltInErrorPageEnabled = false;
            core.Settings.IsPasswordAutosaveEnabled = false;
            core.Settings.IsGeneralAutofillEnabled = false;
            // Keep editing/IME/Tab/Shift+Tab shortcuts in the page; suppress
            // browser-specific refresh/devtools/navigation accelerators.
            core.Settings.AreBrowserAcceleratorKeysEnabled = false;
            core.PermissionRequested += delegate(object sender, CoreWebView2PermissionRequestedEventArgs e)
            { e.State = CoreWebView2PermissionState.Deny; };
            core.NavigationStarting += delegate(object sender, CoreWebView2NavigationStartingEventArgs e)
            {
                if (!SameOrigin(e.Uri) || new Uri(e.Uri).AbsolutePath != "/") e.Cancel = true;
                else if (clickDiagnostic != null) clickDiagnostic.PageChanging();
            };
            core.FrameNavigationStarting += delegate(object sender, CoreWebView2NavigationStartingEventArgs e)
            { if (!SameOrigin(e.Uri) && e.Uri != "about:blank" && e.Uri != "about:srcdoc") e.Cancel = true; };
            core.NewWindowRequested += delegate(object sender, CoreWebView2NewWindowRequestedEventArgs e)
            {
                e.Handled = true;
                Uri target;
                if (TryManualTarget(home, e.Uri, e.IsUserInitiated, out target))
                {
                    OpenManual(target);
                    return;
                }
                if (e.IsUserInitiated && Uri.TryCreate(e.Uri, UriKind.Absolute, out target) &&
                    (target.Scheme == "https" || target.Scheme == "http") && target.UserInfo == "" &&
                    !target.IsLoopback && !SameOrigin(e.Uri))
                {
                    try { Process.Start(new ProcessStartInfo(target.AbsoluteUri) { UseShellExecute = true }); }
                    catch { DesktopProgram.Emit(new { type = "external_link_failed" }); }
                }
            };
            core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All);
            core.WebResourceRequested += async delegate(object sender, CoreWebView2WebResourceRequestedEventArgs e)
            {
                var uri = e.Request.Uri;
                if (!SameOrigin(uri) && !uri.StartsWith("data:", StringComparison.Ordinal) &&
                    !uri.StartsWith("blob:" + home.GetLeftPart(UriPartial.Authority) + "/", StringComparison.Ordinal) &&
                    uri != "about:blank" && uri != "about:srcdoc")
                    e.Response = environment.CreateWebResourceResponse(null, 403, "Blocked", "");
                else if (adminApiBridge && SameOrigin(uri) && new Uri(uri).AbsolutePath.StartsWith("/api/", StringComparison.Ordinal))
                {
                    var deferral = e.GetDeferral();
                    try { await ProxyApi(environment, e); }
                    catch { /* Closing the owned view can invalidate its response. */ }
                    finally { try { deferral.Complete(); } catch { } }
                }
            };
            core.DownloadStarting += Download;
            core.ProcessFailed += delegate(object sender, CoreWebView2ProcessFailedEventArgs e)
            {
                if (clickDiagnostic != null) clickDiagnostic.ProcessFailure(e.ProcessFailedKind.ToString(), e.Reason.ToString(), e.ExitCode);
                DesktopProgram.Emit(new { type = "process_failed" }); ShowRecovery();
            };
            view.GotFocus += delegate { if (clickDiagnostic != null) clickDiagnostic.Record("webview_got_focus", null); };
            view.LostFocus += delegate { if (clickDiagnostic != null) clickDiagnostic.Record("webview_lost_focus", null); };
            core.NavigationCompleted += delegate(object sender, CoreWebView2NavigationCompletedEventArgs e)
            {
                if (!e.IsSuccess) { DesktopProgram.Emit(new { type = "navigation_failed", code = (int)e.WebErrorStatus }); ShowRecovery(); return; }
                if (recovery != null) { Controls.Remove(recovery); recovery.Dispose(); recovery = null; }
                view.BringToFront();
                PublishZoomFeedback(false);
                DesktopProgram.Emit(new { type = "loaded" });
            };
            // Ready is deliberately BEFORE navigation completes: Python starts
            // serving HTTP after the host is initialized. No startup deadlock.
            if (!started)
            {
                DesktopProgram.Emit(new { type = "ready", pid = Process.GetCurrentProcess().Id,
                    hwnd = Handle.ToInt64(), runtime = runtimeVersion, notificationCards = true });
                started = true;
            }
            stage = "navigation";
            core.Navigate(home.AbsoluteUri);
        }
        catch (WebView2RuntimeNotFoundException)
        { DesktopProgram.Emit(new { type = "error", code = 46, stage = stage }); if (!started) Exit(); else ShowRecovery(); }
        catch (Exception e)
        { DesktopProgram.Emit(new { type = "error", code = 47, hresult = e.HResult, stage = stage, runtime = runtimeVersion }); if (!started) Exit(); else ShowRecovery(); }
        finally { initializing = false; }
    }

    private void CancelEventPoll()
    {
        var previous = activeEventPoll;
        activeEventPoll = null;
        if (previous != null) previous.Cancel();
    }

    private async Task ProxyApi(CoreWebView2Environment environment, CoreWebView2WebResourceRequestedEventArgs e)
    {
        const int limit = 32 * 1024 * 1024;
        string expected = "Bearer " + home.Fragment.Substring(7);
        var headers = e.Request.Headers;
        if (!headers.Contains("Authorization") || headers.GetHeader("Authorization") != expected ||
            (headers.Contains("Origin") && headers.GetHeader("Origin") != home.GetLeftPart(UriPartial.Authority)) ||
            (headers.Contains("Sec-Fetch-Site") && headers.GetHeader("Sec-Fetch-Site") == "cross-site") ||
            (e.Request.Method != "GET" && e.Request.Method != "POST"))
        { e.Response = environment.CreateWebResourceResponse(null, 403, "Blocked", ""); return; }
        string path = new Uri(e.Request.Uri).AbsolutePath;
        bool isEventPoll = e.Request.Method == "GET" && path == "/api/events";
        var gate = e.Request.Method == "GET" ? (isEventPoll ? eventGate : readGate)
            : path == "/api/attachments/upload" ? uploadGate : apiGate;
        CancellationTokenSource poll = null;
        if (isEventPoll)
        {
            CancelEventPoll();
            activeEventPoll = poll = new CancellationTokenSource();
        }
        var cancellation = poll == null ? CancellationToken.None : poll.Token;
        CancellationTokenRegistration abort = default(CancellationTokenRegistration);
        bool acquired = false;
        MemoryStream content = null;
        Stream upload = null;
        int stage = 1;
        try
        {
            await gate.WaitAsync(cancellation);
            acquired = true;
            cancellation.ThrowIfCancellationRequested();
            if (exiting) return;
            var request = (HttpWebRequest)WebRequest.Create(e.Request.Uri);
            if (poll != null) abort = cancellation.Register(delegate { request.Abort(); });
            request.Method = e.Request.Method;
            request.Proxy = null;
            request.AllowAutoRedirect = false;
            request.AllowWriteStreamBuffering = false;
            request.Timeout = request.ReadWriteTimeout = 30000;
            // All bounded lanes share this origin. Reserve enough actual HTTP
            // connections as well, otherwise long reads still starve controls.
            request.ServicePoint.ConnectionLimit = 16;
            request.ServicePoint.Expect100Continue = false;
            request.Headers["Authorization"] = expected;
            stage = 2;
            foreach (var header in headers)
                if (!WebHeaderCollection.IsRestricted(header.Key) && header.Key != "Authorization") request.Headers[header.Key] = header.Value;
            if (headers.Contains("Content-Type")) request.ContentType = headers.GetHeader("Content-Type");
            if (request.Method == "POST")
            {
                stage = 3;
                var input = e.Request.Content;
                long length;
                if (headers.Contains("Content-Length") && Int64.TryParse(headers.GetHeader("Content-Length"), out length)) { }
                else if (input != null && input.CanSeek) length = input.Length;
                else
                {
                    // WebView may omit network-generated Content-Length and
                    // expose a non-seekable body. Spool large explicit uploads
                    // to an exclusive delete-on-close file instead of RAM.
                    upload = new MemoryStream();
                    var chunk = new byte[65536];
                    int read;
                    while (input != null && (read = await input.ReadAsync(chunk, 0, chunk.Length)) > 0)
                    {
                        if (upload.Length + read > 50L * 1024 * 1024) throw new InvalidDataException();
                        if (upload is MemoryStream && upload.Length + read > 256 * 1024)
                        {
                            string directory = Path.Combine(profile, "proxy-upload");
                            Directory.CreateDirectory(directory);
                            var file = new FileStream(Path.Combine(directory, Guid.NewGuid().ToString("N")),
                                FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None, 65536, FileOptions.DeleteOnClose);
                            upload.Position = 0;upload.CopyTo(file);upload.Dispose();upload = file;
                        }
                        upload.Write(chunk, 0, read);
                    }
                    upload.Position = 0;length = upload.Length;input = upload;
                }
                if (length < 0 || length > 256L * 1024 * 1024) throw new InvalidDataException();
                request.ContentLength = length;
                stage = 4;
                if (length > 0)
                    using (var output = await request.GetRequestStreamAsync()) { await input.CopyToAsync(output, 65536); }
            }
            HttpWebResponse response;
            stage = 5;
            try { response = (HttpWebResponse)await request.GetResponseAsync(); }
            catch (WebException error)
            { response = error.Response as HttpWebResponse; if (response == null) throw; }
            using (response)
            using (var input = response.GetResponseStream())
            {
                stage = 6;
                if (response.ContentLength > limit) throw new InvalidDataException();
                content = new MemoryStream();
                var buffer = new byte[32768];
                int count;
                while ((count = await input.ReadAsync(buffer, 0, buffer.Length)) > 0)
                {
                    if (content.Length + count > limit) throw new InvalidDataException();
                    content.Write(buffer, 0, count);
                }
                content.Position = 0;
                var outputHeaders = new StringBuilder();
                foreach (string name in response.Headers.AllKeys)
                    if (!String.Equals(name, "Content-Length", StringComparison.OrdinalIgnoreCase) &&
                        !String.Equals(name, "Transfer-Encoding", StringComparison.OrdinalIgnoreCase) &&
                        !String.Equals(name, "Connection", StringComparison.OrdinalIgnoreCase))
                        outputHeaders.Append(name).Append(": ").Append(response.Headers[name]).Append("\r\n");
                outputHeaders.Append("Content-Length: ").Append(content.Length).Append("\r\n");
                e.Response = environment.CreateWebResourceResponse(content, (int)response.StatusCode, response.StatusDescription, outputHeaders.ToString());
                content = null; // The WebView owns this finite response; no app cache retains it.
            }
        }
        catch
        {
            if (cancellation.IsCancellationRequested)
            {
                // The old fetch has normally already been aborted in the page.
                // Complete its native deferral without reporting a connection failure.
                if (!exiting) e.Response = environment.CreateWebResourceResponse(null, 204, "Superseded", "");
                return;
            }
            DesktopProgram.Emit(new { type = "api_proxy_failed", code = stage });
            if (!exiting)
            {
                var error = new MemoryStream(Encoding.UTF8.GetBytes("{\"error\":\"관리자 연결의 요청을 확인하지 못했습니다. 다시 연결해 주세요.\"}"));
                e.Response = environment.CreateWebResourceResponse(error, 502, "Gateway failure", "Content-Type: application/json; charset=utf-8\r\n");
            }
        }
        finally
        {
            abort.Dispose();
            if (poll != null)
            {
                if (activeEventPoll == poll) activeEventPoll = null;
                poll.Dispose();
            }
            if (upload != null) upload.Dispose();
            if (content != null) content.Dispose();
            if (acquired) gate.Release();
        }
    }

    private void Download(object sender, CoreWebView2DownloadStartingEventArgs e)
    {
        e.Handled = true;
        var uri = e.DownloadOperation.Uri;
        if (!SameOrigin(uri) && !uri.StartsWith("blob:" + home.GetLeftPart(UriPartial.Authority) + "/", StringComparison.Ordinal))
        { e.Cancel = true; return; }
        // Do not enter a modal message loop inside a WebView2 callback.
        // Defer completion, then open the owned save dialog on the UI context.
        var deferral = e.GetDeferral();
        SynchronizationContext.Current.Post(delegate
        {
            using (deferral)
            {
                if (exiting || IsDisposed) { e.Cancel = true; return; }
                try
                {
                    using (var dialog = new SaveFileDialog { FileName = Path.GetFileName(e.ResultFilePath), OverwritePrompt = true })
                    {
                        if (dialog.ShowDialog(this) != DialogResult.OK) e.Cancel = true;
                        else e.ResultFilePath = dialog.FileName;
                    }
                }
                catch { e.Cancel = true; }
            }
        }, null);
    }

    private void ShowRecovery()
    {
        if (exiting || recovery != null) return;
        CancelEventPoll();
        recovery = new Panel { Dock = DockStyle.Fill, BackColor = BackColor, Padding = new Padding(48) };
        var label = new Label { Dock = DockStyle.Top, Height = 100,
            Text = "화면 연결이 잠시 끊겼어요.\n진행 중인 업무를 다시 요청하지 않고 화면만 다시 열 수 있어요." };
        var retry = new Button { Dock = DockStyle.Top, Height = 48, Text = "화면 다시 열기" };
        retry.Click += async delegate { await InitializeView(); };
        recovery.Controls.Add(retry); recovery.Controls.Add(label);
        ApplyAppearance();
        Controls.Add(recovery); recovery.BringToFront();
        DesktopProgram.Emit(new { type = "recovery" });
    }

    private void Notify(Dictionary<string, object> input, int id)
    {
        object receiptValue, kindValue, titleValue, messageValue, summaryValue;
        input.TryGetValue("notificationId", out receiptValue);
        input.TryGetValue("kind", out kindValue);
        input.TryGetValue("title", out titleValue);
        input.TryGetValue("message", out messageValue);
        input.TryGetValue("summary", out summaryValue);
        var summary = summaryValue as string ?? "";
        var receipt = receiptValue as string;
        var kind = kindValue as string;
        string reason = null;
        if (receipt == null || !Regex.IsMatch(receipt, @"\A[a-f0-9]{64}\z") ||
            (kind != "completed" && kind != "attention" && kind != "error") ||
            !WorkspaceNotificationCard.ValidText(titleValue, 100) || !WorkspaceNotificationCard.ValidText(messageValue, 255) ||
            (summaryValue != null && !(summaryValue is string)) ||
            (summary.Length > 0 && !WorkspaceNotificationCard.ValidText(summary, 100))) reason = "invalid";
        else if (exiting || IsDisposed) reason = "unavailable";
        else if (notificationCard != null) reason = "busy";
        else if (!WorkspaceNotificationCard.NotificationsAllowed()) reason = "suppressed";
        if (reason == null)
        {
            WorkspaceNotificationCard card = null;
            try
            {
                card = new WorkspaceNotificationCard(receipt, kind, (string)titleValue, (string)messageValue,
                    kind == "attention" ? summary : "",
                    delegate(WorkspaceNotificationCard finished, bool opened)
                    {
                        if (ReferenceEquals(notificationCard, finished)) notificationCard = null;
                        DesktopProgram.Emit(new { type = opened ? "notification_opened" : "notification_dismissed",
                            notificationId = finished.Receipt });
                    }, darkAppearance);
                notificationCard = card;
                card.Present(Handle);
            }
            catch
            {
                if (ReferenceEquals(notificationCard, card)) notificationCard = null;
                if (card != null) { try { card.Dispose(); } catch { } }
                reason = "unavailable";
            }
        }
        DesktopProgram.Emit(new { type = "ack", id = id, ok = true,
            notificationAccepted = reason == null, notificationReason = reason });
    }

    private void ActivateWindow()
    {
        Show();
        // SW_RESTORE keeps Windows' normal/maximized state from before minimize.
        if (WindowState == FormWindowState.Minimized) ShowWindow(Handle, 9);
        Activate();
        if (view != null) view.Focus();
    }

    private async void ConfirmShutdown(Dictionary<string, object> input, int id)
    {
        object value;
        input.TryGetValue("confirmationId", out value);
        var confirmationId = value as string;
        string reason = null;
        if (confirmationId == null || !Regex.IsMatch(confirmationId, @"\A[a-f0-9]{32}\z")) reason = "invalid";
        else if (exiting || IsDisposed || initializing || recovery != null || view == null ||
            view.CoreWebView2 == null) reason = "unavailable";
        if (reason == null)
        {
            try
            {
                var core = view.CoreWebView2;
                Uri source;
                if (!Uri.TryCreate(core.Source, UriKind.Absolute, out source) ||
                    !SameOrigin(core.Source) || source.AbsolutePath != "/") reason = "unavailable";
                else
                {
                    ActivateWindow();
                    // This fixed, one-way host call only requests the existing
                    // themed dialog. User consent travels through the authenticated
                    // HTTP API with the one-use challenge, never this pipe ACK.
                    var argument = new JavaScriptSerializer().Serialize(confirmationId);
                    var result = await core.ExecuteScriptAsync("(function(){var desktop=globalThis.WorkspaceDesktop;" +
                        "return !!(desktop&&typeof desktop.confirmShutdown==='function'&&" +
                        "desktop.confirmShutdown(" + argument + ")===true);})()");
                    if (result != "true") reason = "unavailable";
                }
            }
            catch { reason = "unavailable"; }
        }
        DesktopProgram.Emit(new { type = "ack", id = id, ok = true,
            confirmationShown = reason == null, confirmationReason = reason });
    }

    private void ReadCommands()
    {
        try
        {
            string line;
            while ((line = DesktopProgram.ReadLine()) != null)
            {
                var input = new JavaScriptSerializer { MaxJsonLength = 16384 }.Deserialize<Dictionary<string, object>>(line);
                var command = (string)input["command"];
                var id = Convert.ToInt32(input["id"]);
                BeginInvoke((Action)delegate
                {
                    if (command == "close") { Exit(); return; }
                    if (command == "notify") { Notify(input, id); return; }
                    if (command == "confirm_shutdown") { ConfirmShutdown(input, id); return; }
                    if (command == "theme") { SetAppearance(input, id); return; }
                    if (command == "activate") ActivateWindow();
                    else if (command == "hide" && background) Hide();
                    else { DesktopProgram.Emit(new { type = "ack", id = id, ok = false }); return; }
                    DesktopProgram.Emit(new { type = "ack", id = id, ok = true, visible = Visible });
                });
            }
        }
        catch { /* A broken/invalid private parent pipe ends only this host. */ }
        try { BeginInvoke((Action)Exit); } catch { }
    }
    protected override void WndProc(ref Message message)
    {
        if (clickDiagnostic != null) clickDiagnostic.ObserveHostMessage(message, "host_form");
        // Observe only. The usual window procedure still receives WM_INPUT and
        // performs the required raw-input cleanup; no mouse message is replayed.
        if (message.Msg == 0x00FF && clickDiagnostic != null) clickDiagnostic.ObserveRawInput(message.WParam, message.LParam);
        if (message.Msg == 0x0312 && clickDiagnostic != null && clickDiagnostic.Hotkey(message.WParam.ToInt32())) return;
        base.WndProc(ref message);
    }
    private void Exit() { exiting = true; Close(); }
    protected override void Dispose(bool disposing)
    {
        if (disposing) { SystemEvents.UserPreferenceChanged -= UserPreferenceChanged; if (clickDiagnostic != null) clickDiagnostic.Dispose(); }
        base.Dispose(disposing);
    }
}

// Two embedded static font faces, loaded only when the first card is arranged.
// GDI+ retains these private families directly: no installed font, registry entry,
// GDI font-name mapping or extra renderer is involved.
internal sealed class WorkspaceNotificationFonts : IDisposable
{
    private const int MaximumFontBytes = 32 * 1024 * 1024;
    private static readonly Lazy<WorkspaceNotificationFonts> Cache = new Lazy<WorkspaceNotificationFonts>(Create);
    private readonly Face regular, semibold;
    private readonly FontFamily fallback;
    private bool disposed;

    private static WorkspaceNotificationFonts Create()
    {
        var fonts = new WorkspaceNotificationFonts();
        Application.ApplicationExit += delegate { fonts.Dispose(); };
        return fonts;
    }
    private WorkspaceNotificationFonts()
    {
        regular = Load("Workspace.NotoSansKR.Regular.ttf.gz");
        semibold = Load("Workspace.NotoSansKR.SemiBold.ttf.gz");
        try { fallback = new FontFamily("Malgun Gothic"); }
        catch
        {
            try { fallback = new FontFamily("Segoe UI"); }
            catch { fallback = new FontFamily(FontFamily.GenericSansSerif.Name); }
        }
    }
    internal static Font CreateFont(float pixels, bool emphasized)
    {
        var fonts = Cache.Value;
        var face = emphasized ? fonts.semibold : fonts.regular;
        if (!fonts.disposed && face != null)
            return new Font(face.Family, Math.Max(1, pixels), FontStyle.Regular, GraphicsUnit.Pixel);
        return new Font(fonts.fallback, Math.Max(1, pixels), emphasized ? FontStyle.Bold : FontStyle.Regular, GraphicsUnit.Pixel);
    }
    internal static bool EmbeddedAvailable { get { return Cache.Value.regular != null && Cache.Value.semibold != null; } }

    private static Face Load(string resource)
    {
        Face face = null;
        try
        {
            using (var source = typeof(WorkspaceNotificationFonts).Assembly.GetManifestResourceStream(resource))
            {
                if (source == null) return null;
                using (var zip = new System.IO.Compression.GZipStream(source, System.IO.Compression.CompressionMode.Decompress))
                using (var bytes = new MemoryStream())
                {
                    var buffer = new byte[32768];
                    int count;
                    while ((count = zip.Read(buffer, 0, buffer.Length)) != 0)
                    {
                        if (bytes.Length + count > MaximumFontBytes) throw new InvalidDataException();
                        bytes.Write(buffer, 0, count);
                    }
                    if (bytes.Length == 0) throw new InvalidDataException();
                    face = new Face();
                    face.Memory = System.Runtime.InteropServices.Marshal.AllocHGlobal((int)bytes.Length);
                    System.Runtime.InteropServices.Marshal.Copy(bytes.GetBuffer(), 0, face.Memory, (int)bytes.Length);
                    face.Collection = new System.Drawing.Text.PrivateFontCollection();
                    face.Collection.AddMemoryFont(face.Memory, (int)bytes.Length);
                    var families = face.Collection.Families;
                    if (families.Length == 0) throw new InvalidDataException();
                    face.Family = families[0];
                    for (int index = 1; index < families.Length; index++) families[index].Dispose();
                    if (!face.Family.IsStyleAvailable(FontStyle.Regular)) throw new InvalidDataException();
                    return face;
                }
            }
        }
        catch
        {
            if (face != null) face.Dispose();
            return null;
        }
    }
    public void Dispose()
    {
        if (disposed) return;
        disposed = true;
        if (regular != null) regular.Dispose();
        if (semibold != null) semibold.Dispose();
        if (fallback != null) fallback.Dispose();
    }
    private sealed class Face : IDisposable
    {
        internal IntPtr Memory;
        internal System.Drawing.Text.PrivateFontCollection Collection;
        internal FontFamily Family;
        public void Dispose()
        {
            if (Family != null) { Family.Dispose(); Family = null; }
            if (Collection != null) { Collection.Dispose(); Collection = null; }
            if (Memory != IntPtr.Zero) { System.Runtime.InteropServices.Marshal.FreeHGlobal(Memory); Memory = IntPtr.Zero; }
        }
    }
}

// Lightweight notification surface: no renderer, profile or additional process.
// The private parent protocol supplies only a receipt and bounded display text.
internal sealed class WorkspaceNotificationCard : Form
{
    private readonly string receipt, kind;
    private readonly Action<WorkspaceNotificationCard, bool> completed;
    private readonly Label statusLabel, titleLabel, summaryLabel;
    private readonly NotificationButton openButton, closeButton;
    private readonly System.Windows.Forms.Timer lifetime;
    private readonly Stopwatch elapsed = Stopwatch.StartNew();
    private readonly List<Font> ownedFonts = new List<Font>();
    private long lastTick;
    private double remaining = 12000;
    private float scale = 1;
    private bool finished, arranging;
    private bool highContrast, darkAppearance;
    private Color surface, ink, muted, accent, border;

    [System.Runtime.InteropServices.DllImport("shell32.dll")]
    private static extern int SHQueryUserNotificationState(out int state);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern uint GetDpiForWindow(IntPtr hwnd);
    [System.Runtime.InteropServices.DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);

    internal string Receipt { get { return receipt; } }
    internal static bool NotificationsAllowed()
    {
        try { int state; return SHQueryUserNotificationState(out state) == 0 && state == 5; }
        catch { return false; }
    }
    internal static bool ValidText(object value, int maximum)
    {
        var text = value as string;
        if (String.IsNullOrWhiteSpace(text) || text.Length > maximum * 2) return false;
        int characters = 0;
        for (int index = 0; index < text.Length; index++)
        {
            char c = text[index];
            if (Char.IsControl(c) || Char.GetUnicodeCategory(c) == System.Globalization.UnicodeCategory.Format) return false;
            if (Char.IsHighSurrogate(c))
            {
                if (index + 1 >= text.Length || !Char.IsLowSurrogate(text[index + 1])) return false;
                index++;
            }
            else if (Char.IsLowSurrogate(c)) return false;
            if (++characters > maximum) return false;
        }
        return true;
    }

    internal WorkspaceNotificationCard(string notificationId, string notificationKind,
        string title, string message, string summary, Action<WorkspaceNotificationCard, bool> onCompleted)
        : this(notificationId, notificationKind, title, message, summary, onCompleted, false) { }

    internal WorkspaceNotificationCard(string notificationId, string notificationKind,
        string title, string message, string summary, Action<WorkspaceNotificationCard, bool> onCompleted, bool dark)
    {
        receipt = notificationId; kind = notificationKind; completed = onCompleted;
        // A legacy caller may omit the summary. Attention cards should still
        // explain the required action instead of showing only a task name.
        if (kind == "attention" && String.IsNullOrWhiteSpace(summary))
            summary = "승인 또는 답변 내용을 확인해 주세요";
        SetPalette(dark);
        AutoScaleMode = AutoScaleMode.None;
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        TopMost = true;
        StartPosition = FormStartPosition.Manual;
        BackColor = surface;
        Padding = Padding.Empty;
        DoubleBuffered = true;
        Text = "AX Workspace 알림";
        AccessibleName = kind == "completed" ? "작업 완료 알림" : kind == "attention" ? "응답 대기 알림" : "작업 확인 알림";
        AccessibleDescription = title + ". " + (summary.Length > 0 ? summary : message);
        statusLabel = MakeLabel(kind == "completed" ? "작업 완료" : kind == "attention" ? "응답 대기" : "확인 필요", muted);
        titleLabel = MakeLabel(title, ink);
        titleLabel.AutoEllipsis = true;
        titleLabel.AccessibleName = title;
        summaryLabel = MakeLabel(summary, SummaryInk);
        summaryLabel.AutoEllipsis = true;
        summaryLabel.TextAlign = ContentAlignment.TopLeft;
        summaryLabel.Visible = summary.Length > 0;
        summaryLabel.AccessibleName = summary;
        openButton = new NotificationButton(kind == "completed" ? "결과" : "열기", accent,
            ActionInk, false);
        closeButton = new NotificationButton("", surface, muted, true);
        openButton.AccessibleName = kind == "completed" ? "완료된 업무의 결과 보기" : "해당 업무 열기";
        closeButton.AccessibleName = "알림 닫기";
        openButton.Click += delegate { Finish(true); };
        closeButton.Click += delegate { Finish(false); };
        Controls.Add(openButton); Controls.Add(closeButton);
        lifetime = new System.Windows.Forms.Timer { Interval = 250 };
        lifetime.Tick += delegate
        {
            long now = elapsed.ElapsedMilliseconds;
            if (!Bounds.Contains(Cursor.Position)) remaining -= now - lastTick;
            lastTick = now;
            if (remaining <= 0 || now >= 60000 || !NotificationsAllowed()) Finish(false);
        };
        FormClosed += delegate { Complete(false); };
    }

    private Color SummaryInk { get { return highContrast ? SystemColors.WindowText : darkAppearance
        ? Color.FromArgb(203, 208, 224) : Color.FromArgb(75, 81, 98); } }
    private Color ActionInk { get { return highContrast ? SystemColors.HighlightText : darkAppearance
        ? Color.FromArgb(24, 25, 34) : Color.White; } }
    private void SetPalette(bool dark)
    {
        highContrast = SystemInformation.HighContrast;
        darkAppearance = dark && !highContrast;
        surface = highContrast ? SystemColors.Window : darkAppearance ? Color.FromArgb(37, 39, 53) : Color.FromArgb(248, 249, 253);
        ink = highContrast ? SystemColors.WindowText : darkAppearance ? Color.FromArgb(236, 237, 245) : Color.FromArgb(44, 49, 67);
        muted = highContrast ? SystemColors.GrayText : darkAppearance ? Color.FromArgb(173, 178, 199) : Color.FromArgb(111, 119, 141);
        accent = highContrast ? SystemColors.Highlight : darkAppearance ? Color.FromArgb(155, 146, 236) : Color.FromArgb(113, 105, 211);
        border = highContrast ? SystemColors.WindowText : darkAppearance ? Color.FromArgb(68, 71, 94) : Color.FromArgb(222, 225, 239);
    }
    internal void SetAppearance(bool dark)
    {
        if (finished || IsDisposed) return;
        bool contrastChanged = highContrast != SystemInformation.HighContrast;
        SetPalette(dark);
        BackColor = surface;
        statusLabel.ForeColor = muted; titleLabel.ForeColor = ink; summaryLabel.ForeColor = SummaryInk;
        statusLabel.BackColor = titleLabel.BackColor = summaryLabel.BackColor = surface;
        openButton.SetColors(accent, ActionInk); closeButton.SetColors(surface, muted);
        // Palette changes do not rebuild fonts, timers, windows or receipt state.
        if (contrastChanged && IsHandleCreated) Arrange(Screen.FromHandle(Handle).WorkingArea, (uint)Math.Round(scale * 96));
        Invalidate(true);
    }

    protected override bool ShowWithoutActivation { get { return true; } }
    protected override CreateParams CreateParams
    {
        get
        {
            var value = base.CreateParams;
            value.ExStyle |= 0x08000000 | 0x00000080; // WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
            value.ClassStyle &= ~0x00020000; // One app-owned contour, no legacy CS_DROPSHADOW.
            return value;
        }
    }

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        DisableSystemFrame();
    }
    private void DisableSystemFrame()
    {
        // Apply before the first visible frame. Region owns the only curve on
        // both Windows 10 and 11; unsupported DWM attributes are harmless.
        try
        {
            int disabled = 1, noBorder = unchecked((int)0xfffffffe);
            DwmSetWindowAttribute(Handle, 2, ref disabled, 4); // DWMNCRP_DISABLED
            DwmSetWindowAttribute(Handle, 33, ref disabled, 4); // DWMWCP_DONOTROUND
            DwmSetWindowAttribute(Handle, 34, ref noBorder, 4); // DWMWA_COLOR_NONE
        }
        catch { }
    }

    private Label MakeLabel(string text, Color color)
    {
        var label = new NotificationLabel { Text = text, ForeColor = color, BackColor = surface,
            AutoSize = false, UseMnemonic = false, TabStop = false, UseCompatibleTextRendering = true,
            TextAlign = ContentAlignment.MiddleLeft };
        Controls.Add(label);
        return label;
    }

    private int Px(float value) { return Math.Max(1, (int)Math.Round(value * scale)); }
    private void SetFont(Control control, float pixels, bool emphasized)
    {
        var font = WorkspaceNotificationFonts.CreateFont(Math.Max(1, pixels * scale), emphasized);
        ownedFonts.Add(font); control.Font = font;
    }
    private static System.Drawing.Drawing2D.GraphicsPath Rounded(RectangleF box, float radius)
    {
        var path = new System.Drawing.Drawing2D.GraphicsPath();
        float diameter = Math.Min(radius * 2, Math.Min(box.Width, box.Height));
        if (diameter < 1) { path.AddRectangle(box); return path; }
        path.AddArc(box.X, box.Y, diameter, diameter, 180, 90);
        path.AddArc(box.Right - diameter, box.Y, diameter, diameter, 270, 90);
        path.AddArc(box.Right - diameter, box.Bottom - diameter, diameter, diameter, 0, 90);
        path.AddArc(box.X, box.Bottom - diameter, diameter, diameter, 90, 90);
        path.CloseFigure(); return path;
    }

    internal void Present(IntPtr referenceWindow)
    {
        uint dpi = 96;
        try { dpi = GetDpiForWindow(referenceWindow); } catch { }
        Arrange(Screen.FromHandle(referenceWindow).WorkingArea, dpi == 0 ? 96 : dpi);
        // Do not assign an owner: a hidden/minimized main window must not hide
        // this notification. Its lifetime is explicitly owned by DesktopWindow.
        Show();
        elapsed.Restart(); lastTick = 0; lifetime.Start();
    }

    private void Arrange(Rectangle area, uint dpi)
    {
        if (arranging || IsDisposed) return;
        arranging = true;
        SuspendLayout();
        try
        {
            float intended = Math.Max(.25f, dpi / 96f);
            int gap = Math.Max(0, Math.Min((int)Math.Round(16 * intended), Math.Min(area.Width, area.Height) / 12));
            bool hasSummary = summaryLabel.Text.Length > 0;
            float cardHeight = hasSummary ? 120f : 96f;
            scale = Math.Max(.01f, Math.Min(intended, Math.Min((area.Width - gap * 2) / 340f, (area.Height - gap * 2) / cardHeight)));
            ClientSize = new Size(Math.Min(area.Width, Px(340)), Math.Min(area.Height, Px(cardHeight)));
            Location = new Point(Math.Max(area.Left, area.Right - Width - gap), Math.Max(area.Top, area.Bottom - Height - gap));
            var previousFonts = ownedFonts.ToArray(); ownedFonts.Clear();
            SetFont(statusLabel, 11, false); SetFont(titleLabel, 14, true); SetFont(openButton, 12, true);
            SetFont(summaryLabel, 12, false);
            foreach (var font in previousFonts) font.Dispose();
            statusLabel.SetBounds(Px(56), Px(hasSummary ? 13 : 20), Px(232), Px(18));
            titleLabel.SetBounds(Px(56), Px(hasSummary ? 36 : 44), Px(194), Px(26));
            summaryLabel.SetBounds(Px(56), Px(68), Px(264), Px(36));
            openButton.SetBounds(Px(260), Px(hasSummary ? 35 : 43), Px(64), Px(28));
            closeButton.SetBounds(Px(304), Px(10), Px(20), Px(20));
            openButton.CornerRadius = Px(7); closeButton.CornerRadius = Px(5);
            using (var path = Rounded(new RectangleF(0, 0, Width, Height), highContrast ? 0 : Px(10)))
            {
                var previousRegion = Region;
                Region = new Region(path);
                if (previousRegion != null) previousRegion.Dispose();
            }
            Invalidate();
        }
        finally { ResumeLayout(false); arranging = false; }
    }

    protected override void WndProc(ref Message message)
    {
        if (message.Msg == 0x0021) { message.Result = new IntPtr(3); return; } // MA_NOACTIVATE
        if (message.Msg == 0x02E0 && !arranging) // WM_DPICHANGED
        {
            uint dpi = unchecked((uint)message.WParam.ToInt64()) & 0xffff;
            var suggested = (NativeRect)System.Runtime.InteropServices.Marshal.PtrToStructure(message.LParam, typeof(NativeRect));
            var screen = Screen.FromRectangle(Rectangle.FromLTRB(suggested.Left, suggested.Top, suggested.Right, suggested.Bottom));
            Arrange(screen.WorkingArea, dpi == 0 ? 96 : dpi); message.Result = IntPtr.Zero; return;
        }
        base.WndProc(ref message);
        if (message.Msg == 0x031E && IsHandleCreated) DisableSystemFrame(); // DWM composition changed
        if ((message.Msg == 0x007E || message.Msg == 0x001A) && IsHandleCreated && !finished && !arranging)
        {
            uint dpi = (uint)Math.Round(scale * 96);
            try { dpi = GetDpiForWindow(Handle); } catch { }
            Arrange(Screen.FromHandle(Handle).WorkingArea, dpi == 0 ? 96 : dpi);
        }
    }
    [System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Sequential)]
    private struct NativeRect { internal int Left, Top, Right, Bottom; }

    protected override void OnPaint(PaintEventArgs e)
    {
        base.OnPaint(e);
        var g = e.Graphics;
        g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
        float stroke = Math.Max(1, (float)Math.Round(scale)), inset = stroke / 2;
        // Keep the stroke's arc centers identical to the single outer Region.
        using (var outline = Rounded(new RectangleF(inset, inset, Width - stroke, Height - stroke), highContrast ? 0 : Px(10) - inset))
        using (var pen = new Pen(border, stroke)) g.DrawPath(pen, outline);
        Color tone = highContrast ? accent : kind == "completed" ? (darkAppearance ? Color.FromArgb(139, 202, 173) : Color.FromArgb(87, 141, 121))
            : kind == "error" ? (darkAppearance ? Color.FromArgb(231, 175, 142) : Color.FromArgb(176, 116, 88)) : accent;
        using (var badge = Rounded(new RectangleF(Px(16), Px(32), Px(28), Px(28)), Px(8)))
        using (var brush = new SolidBrush(highContrast ? SystemColors.Window : darkAppearance ? Color.FromArgb(52, 50, 74) : Color.FromArgb(238, 237, 248))) g.FillPath(brush, badge);
        using (var pen = new Pen(tone, Math.Max(1, 1.8f * scale)))
        {
            pen.StartCap = pen.EndCap = System.Drawing.Drawing2D.LineCap.Round;
            if (kind == "completed") g.DrawLines(pen, new[] { new Point(Px(23), Px(46)), new Point(Px(28), Px(51)), new Point(Px(37), Px(41)) });
            else
            {
                g.DrawEllipse(pen, Px(22), Px(38), Px(16), Px(16));
                g.DrawLine(pen, Px(30), Px(42), Px(30), Px(46));
                g.DrawLine(pen, Px(30), Px(50), Px(30), Px(50.3f));
            }
        }
    }

    private void Complete(bool opened)
    {
        if (finished) return;
        finished = true;
        if (lifetime != null) lifetime.Stop();
        if (completed != null) completed(this, opened);
    }
    internal void Finish(bool opened)
    {
        if (finished) return;
        Complete(opened);
        Close();
    }
    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            Complete(false);
            if (lifetime != null) lifetime.Dispose();
            var previousRegion = Region;
            Region = null;
            if (previousRegion != null) previousRegion.Dispose();
        }
        base.Dispose(disposing);
        if (disposing)
        {
            foreach (var font in ownedFonts) font.Dispose();
            ownedFonts.Clear();
        }
    }

    private static void PrepareText(Graphics graphics)
    {
        // The opaque card is painted through off-screen WinForms buffers. LCD
        // subpixel (ClearType) masks acquire colored, broken-looking stems when
        // that surface is composed or captured. Grayscale antialiasing keeps the
        // private Korean outlines smooth at each monitor's actual pixel size.
        // This is local to the card and never changes Windows font preferences.
        graphics.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
    }

    private sealed class NotificationLabel : Label
    {
        protected override void OnPaint(PaintEventArgs e)
        {
            PrepareText(e.Graphics);
            base.OnPaint(e);
        }
    }

    private sealed class NotificationButton : Button
    {
        private Color fill, text;
        private readonly bool quiet;
        private bool hover, pressed;
        internal int CornerRadius = 10;
        internal NotificationButton(string label, Color background, Color foreground, bool isQuiet)
        {
            Text = label; fill = background; text = foreground; quiet = isQuiet;
            TabStop = false; Cursor = Cursors.Hand; UseMnemonic = false;
            FlatStyle = FlatStyle.Flat; FlatAppearance.BorderSize = 0;
            // A notification action must not move keyboard focus from the active app.
            SetStyle(ControlStyles.Selectable, false);
            SetStyle(ControlStyles.UserMouse, true);
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
            MouseEnter += delegate { hover = true; Invalidate(); };
            MouseLeave += delegate { hover = false; pressed = false; Invalidate(); };
            MouseDown += delegate { pressed = true; Invalidate(); };
            MouseUp += delegate { pressed = false; Invalidate(); };
        }
        internal void SetColors(Color background, Color foreground)
        { fill = background; text = foreground; Invalidate(); }
        protected override AccessibleObject CreateAccessibilityInstance()
        { return new NotificationButtonAccessibleObject(this); }
        private sealed class NotificationButtonAccessibleObject : Control.ControlAccessibleObject
        {
            private readonly NotificationButton button;
            internal NotificationButtonAccessibleObject(NotificationButton owner) : base(owner) { button = owner; }
            public override AccessibleRole Role { get { return AccessibleRole.PushButton; } }
            public override string DefaultAction { get { return button.AccessibleName; } }
            public override void DoDefaultAction()
            {
                // Button.PerformClick checks CanSelect. This surface is deliberately
                // non-selectable; accessibility still invokes the same click action.
                if (button.Enabled && !button.IsDisposed) button.OnClick(EventArgs.Empty);
            }
        }
        protected override void OnPaint(PaintEventArgs e)
        {
            e.Graphics.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            e.Graphics.Clear(Parent.BackColor);
            Color background = hover ? ControlPaint.Dark(fill, pressed ? .12f : .04f) : fill;
            if (!quiet || hover)
                using (var path = Rounded(new RectangleF(0, 0, Width - 1, Height - 1), CornerRadius))
                using (var brush = new SolidBrush(background)) e.Graphics.FillPath(brush, path);
            float unit = Height / (quiet ? 20f : 28f);
            if (quiet)
            {
                float centerX = Width / 2f, centerY = Height / 2f, half = 3.5f * unit;
                using (var pen = new Pen(text, Math.Max(1, 1.3f * unit)))
                {
                    pen.StartCap = pen.EndCap = System.Drawing.Drawing2D.LineCap.Round;
                    e.Graphics.DrawLine(pen, centerX - half, centerY - half, centerX + half, centerY + half);
                    e.Graphics.DrawLine(pen, centerX + half, centerY - half, centerX - half, centerY + half);
                }
                return;
            }
            PrepareText(e.Graphics);
            using (var format = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center,
                Trimming = StringTrimming.EllipsisCharacter, FormatFlags = StringFormatFlags.NoWrap })
            using (var brush = new SolidBrush(text))
                e.Graphics.DrawString(Text, Font, brush, new RectangleF(8 * unit, 0, Width - 29 * unit, Height), format);
            using (var pen = new Pen(text, Math.Max(1, 1.25f * unit)))
            {
                pen.StartCap = pen.EndCap = System.Drawing.Drawing2D.LineCap.Round;
                float right = Width - 10 * unit, middle = Height / 2f;
                e.Graphics.DrawLine(pen, right - 8 * unit, middle, right, middle);
                e.Graphics.DrawLines(pen, new[] { new PointF(right - 3.5f * unit, middle - 3.5f * unit),
                    new PointF(right, middle), new PointF(right - 3.5f * unit, middle + 3.5f * unit) });
            }
        }
    }
}

// Compiled only into the separately packaged click diagnostic edition.
internal sealed class ClickDiagnosticPanel : System.Windows.Forms.FlowLayoutPanel
{
    private readonly System.Windows.Forms.Form owner;
    private readonly System.Func<Microsoft.Web.WebView2.WinForms.WebView2> getView;
    private readonly System.Func<string> getRuntime;
    private readonly System.Collections.Generic.Queue<object> rows = new System.Collections.Generic.Queue<object>();
    private readonly System.Diagnostics.Stopwatch clock = new System.Diagnostics.Stopwatch();
    private readonly System.Windows.Forms.Timer sampler = new System.Windows.Forms.Timer { Interval = 50 };
    private const int MaximumWebSnapshotCharacters = 2097152;
    private const int MaximumReportCharacters = 8388608;
    private readonly System.Web.Script.Serialization.JavaScriptSerializer json = new System.Web.Script.Serialization.JavaScriptSerializer { MaxJsonLength = MaximumReportCharacters, RecursionLimit = 60 };
    private readonly System.Windows.Forms.Label status = new System.Windows.Forms.Label { AutoSize = true, Margin = new System.Windows.Forms.Padding(6, 9, 6, 6) };
    private readonly System.Windows.Forms.ComboBox observation = new System.Windows.Forms.ComboBox { DropDownStyle = System.Windows.Forms.ComboBoxStyle.DropDownList, Width = 205 };
    private readonly System.Windows.Forms.ComboBox observationMode = new System.Windows.Forms.ComboBox { DropDownStyle = System.Windows.Forms.ComboBoxStyle.DropDownList, Width = 132 };
    private readonly System.Windows.Forms.CheckBox rawObservation = new System.Windows.Forms.CheckBox { Text = "원시 입력 관찰", Checked = true, AutoSize = true, Margin = new System.Windows.Forms.Padding(6, 6, 3, 3) };
    private string sessionObservationMode = "detailed";
    private bool sessionRawObservation = true;
    private readonly ClickHostMessageProbe hostMessages;
    private readonly System.Windows.Forms.Label keyStatus = new System.Windows.Forms.Label { AutoSize = true, Margin = new System.Windows.Forms.Padding(6, 9, 6, 6) };
    private System.Threading.Tasks.Task<string> pending;
    private string pendingOperation;
    private bool coverageBusy, comparisonOpening;
    private long nextCoverageAt;
    private object latestCoverage;
    private string latestCoverageStatus = "not_checked";
    private readonly bool minimalComparison;
    private readonly string sourceSessionId;
    private object lastWeb;
    private string lastWebAt, startedUtc;
    private bool recording, saveBusy, leftDown, keyMark, keySave;
    private bool starting, cleanupBusy, cleanupBlocked, attemptHasRecording, webStartDispatched;
    private int generation;
    private string sessionId, cleanupSessionId, captureState = "not_started", captureReason = "not_started";
    private System.Threading.CancellationTokenSource startCancellation;
    // These bounded timings are fields so the isolated lifecycle harness can use
    // a shorter deadline without changing the production diagnostic defaults.
    private int startTimeoutMs = 10000, retryIntervalMs = 250, scriptTimeoutMs = 1500, maximumSessionMs = 300000;
    private readonly System.Func<string, System.Threading.Tasks.Task<string>> scriptOverride;
    private readonly ClickRawMouseObserver rawMouse;
    private long recordingStartTimestamp;
    private int sequence, dropped, nativeCount, webTests, webTimeouts;
    private long lastSample, nativeLongestGap;
    private const int MarkHotkey = 0x4158, SaveHotkey = 0x4159;

    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern short GetAsyncKeyState(int key);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern System.IntPtr GetForegroundWindow();
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern bool RegisterHotKey(System.IntPtr hwnd, int id, uint modifiers, uint key);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern bool UnregisterHotKey(System.IntPtr hwnd, int id);

    internal ClickDiagnosticPanel(System.Windows.Forms.Form owner,
        System.Func<Microsoft.Web.WebView2.WinForms.WebView2> getView, System.Func<string> getRuntime)
        : this(owner, getView, getRuntime, null) { }

    internal ClickDiagnosticPanel(System.Windows.Forms.Form owner,
        System.Func<Microsoft.Web.WebView2.WinForms.WebView2> getView, System.Func<string> getRuntime,
        System.Func<string, System.Threading.Tasks.Task<string>> scriptOverride)
        : this(owner, getView, getRuntime, scriptOverride, null) { }

    internal ClickDiagnosticPanel(System.Windows.Forms.Form owner,
        System.Func<Microsoft.Web.WebView2.WinForms.WebView2> getView, System.Func<string> getRuntime,
        System.Func<string, System.Threading.Tasks.Task<string>> scriptOverride, IClickRawMouseApi rawApi,
        bool minimalComparison = false, string sourceSessionId = null)
    {
        this.owner = owner; this.getView = getView; this.getRuntime = getRuntime;
        this.scriptOverride = scriptOverride;
        this.minimalComparison = minimalComparison; this.sourceSessionId = sourceSessionId;
        rawMouse = new ClickRawMouseObserver(rawApi ?? new ClickRawMouseApi(), Record);
        hostMessages = new ClickHostMessageProbe(delegate { return recording && !IsDisposed; });
        Dock = System.Windows.Forms.DockStyle.Top;
        AutoSize = true;
        AutoSizeMode = System.Windows.Forms.AutoSizeMode.GrowAndShrink;
        WrapContents = true;
        Padding = new System.Windows.Forms.Padding(6);
        BackColor = System.Drawing.Color.FromArgb(235, 238, 249);
        ForeColor = System.Drawing.Color.FromArgb(37, 45, 69);
        Font = new System.Drawing.Font("Segoe UI", 9);
        AddButton("점검 시작", async delegate { await Start(); });
        AddButton("점검 중지", async delegate { await Stop(); });
        AddButton("씹힘 표시 (F8)", async delegate { await Mark(); });
        AddButton("창 버튼 0", delegate(object sender, System.EventArgs e) {
            if (!recording) { UpdateStatus("웹과 창 기록 시작 확인 안내 후 테스트 버튼을 누르세요"); return; }
            nativeCount++;
            ((System.Windows.Forms.Button)sender).Text = "창 버튼 " + nativeCount;
            Record("native_test", new { count = nativeCount });
            UpdateStatus("창 버튼 처리 완료");
        });
        AddButton("웹 처리 확인", async delegate {
            if (!recording) { UpdateStatus("웹과 창 기록 시작 확인 안내 후 테스트 버튼을 누르세요"); return; }
            Record("web_test_requested", new { source = "native_script_call" });
            var result = await Script("test");
            CheckSession(result, "test");
            if (recording && result.status == "complete") webTests++;
            if (recording) UpdateStatus("웹 응답 " + result.status + " / " + SafeCount(result.value));
        });
        AddButton("결과 저장 (F9)", async delegate { await Save(); });
        if (!minimalComparison) AddButton("간단 화면과 비교", async delegate { await OpenComparison(); });
        observation.Items.AddRange(new object[] { "웹 숫자 변화 — 미확인", "웹 숫자 변화 — 보임", "웹 숫자 변화 — 안 보임" });
        observation.SelectedIndex = 0;
        observation.SelectedIndexChanged += delegate { Record("visual_observation", new { value = Observation() }); };
        observationMode.Items.AddRange(new object[] { "기록: 상세", "기록: 가볍게" });
        observationMode.SelectedIndex = 0;
        Controls.Add(observationMode); Controls.Add(rawObservation);
        Controls.Add(observation);
        SetFlowBreak(observation, true);
        Controls.Add(status);
        var help = new System.Windows.Forms.Label { AutoSize = true, Text = minimalComparison ? "웹 테스트를 직접 누르세요. F8 표시 / F9 저장" : "최대 5분 · 화면 안 웹 테스트 버튼을 직접 누르고 업무 버튼과 비교하세요. 씹히면 F8, 저장은 F9. 대화와 입력 내용은 기록하지 않아요.", Margin = new System.Windows.Forms.Padding(6, 9, 6, 6) };
        Controls.Add(help);
        Controls.Add(keyStatus);
        UpdateStatus("점검 대기");
        sampler.Tick += Sample;
        owner.Activated += Activated;
        owner.Deactivate += Deactivated;
        owner.HandleCreated += OwnerHandleCreated;
        owner.HandleDestroyed += OwnerHandleDestroyed;
        owner.ResizeEnd += WindowGeometryChanged;
    }

    private void AddButton(string text, System.EventHandler action)
    {
        var button = new System.Windows.Forms.Button { Text = text, AutoSize = true, Height = 32, MinimumSize = new System.Drawing.Size(88, 32), Margin = new System.Windows.Forms.Padding(3) };
        button.Click += action; Controls.Add(button);
    }

    private void WindowGeometryChanged(object sender, System.EventArgs e) { Record("window_geometry_changed", EnvironmentInfo()); }
    private void Activated(object sender, System.EventArgs e) { rawMouse.ForegroundChanged(true); RegisterKeys(); Record("window_activated", null); }
    private void Deactivated(object sender, System.EventArgs e) { rawMouse.ForegroundChanged(false); Record("window_deactivated", null); ReleaseKeys(); }
    private void OwnerHandleCreated(object sender, System.EventArgs e) { if (GetForegroundWindow() == owner.Handle) RegisterKeys(); }
    private void OwnerHandleDestroyed(object sender, System.EventArgs e) { rawMouse.Stop("handle_destroyed"); hostMessages.StopObservation(); ReleaseKeys(); }
    private void RegisterKeys()
    {
        if (!owner.IsHandleCreated) return;
        if (!keyMark) keyMark = RegisterHotKey(owner.Handle, MarkHotkey, 0x4000, 0x77);
        if (!keySave) keySave = RegisterHotKey(owner.Handle, SaveHotkey, 0x4000, 0x78);
        keyStatus.Text = keyMark && keySave ? "F8 표시 / F9 저장 사용 가능" : "단축키 등록 안 됨 — 위의 표시와 저장 버튼을 사용하세요";
    }
    private void ReleaseKeys()
    {
        if (owner.IsHandleCreated) { if (keyMark) UnregisterHotKey(owner.Handle, MarkHotkey); if (keySave) UnregisterHotKey(owner.Handle, SaveHotkey); }
        keyMark = false; keySave = false;
    }
    internal bool Hotkey(int id)
    {
        if (GetForegroundWindow() != owner.Handle) return false;
        if (id == MarkHotkey) { BeginInvoke((System.Action)(async delegate { await Mark(); })); return true; }
        if (id == SaveHotkey) { BeginInvoke((System.Action)(async delegate { await Save(); })); return true; }
        return false;
    }

    internal void Record(string kind, object detail)
    {
        // Keep startup failures and cancellation evidence as well as the valid
        // recording window. Empty web evidence must not erase the start attempt.
        if (startedUtc == null || IsDisposed) return;
        if (!starting && !recording && (kind.StartsWith("window_", System.StringComparison.Ordinal) ||
            kind.StartsWith("webview_", System.StringComparison.Ordinal) && kind != "webview_process_failure" ||
            kind == "native_test" || kind == "visual_observation")) return;
        if (rows.Count == 512) { rows.Dequeue(); dropped++; }
        rows.Enqueue(new { seq = ++sequence, ms = clock.ElapsedMilliseconds, utcMs = UtcMilliseconds(),
            timestamp = System.Diagnostics.Stopwatch.GetTimestamp(), kind = kind, phase = captureState, detail = detail });
    }
    internal void ObserveRawInput(System.IntPtr code, System.IntPtr handle)
    {
        if (IsDisposed) return;
        var view = getView();
        rawMouse.Observe(code, handle, view != null && !view.IsDisposed && view.IsHandleCreated ? view.Handle : System.IntPtr.Zero);
    }
    internal void ObserveHostMessage(System.Windows.Forms.Message message, string receiver)
    {
        if (recording && !IsDisposed) hostMessages.Observe(message, receiver);
    }
    internal void ProcessFailure(string kind, string reason, int exitCode)
    {
        Record("webview_process_failure", new { kind = kind, reason = reason, exitCode = exitCode });
        Invalidate("webview_process_failure");
    }

    internal void PageChanging()
    {
        if (!starting && !recording) return;
        // The native toolbar can appear before the first page is even loaded.
        // No web start was sent yet, so let readiness wait through that navigation.
        if (starting && !webStartDispatched) { Record("startup_page_navigation", null); return; }
        Record("page_changed", null);
        Invalidate("page_changed");
    }

    private void Invalidate(string reason)
    {
        if (!starting && !recording) return;
        ++generation;
        if (startCancellation != null) startCancellation.Cancel();
        starting = recording = false;
        rawMouse.Stop(reason);
        hostMessages.StopObservation();
        sampler.Stop();
        captureState = "incomplete"; captureReason = reason;
        Record("collection_incomplete", new { reason = reason });
        // Do not restart the recorder on the new page or replace old evidence.
        RequestCleanup(sessionId);
        UpdateStatus("기록이 중단됐어요 — 현재 결과를 저장한 뒤 새 점검을 시작하세요");
    }

    private static System.Collections.Generic.Dictionary<string, object> Data(object value)
    { return value as System.Collections.Generic.Dictionary<string, object>; }

    private static bool Flag(object value, string key)
    {
        var data = Data(value); object item;
        return data != null && data.TryGetValue(key, out item) && item is bool && (bool)item;
    }

    private static string ValueText(object value, string key)
    {
        var data = Data(value); object item;
        return data != null && data.TryGetValue(key, out item) ? item as string : null;
    }

    private bool SameSession(object value, string expected)
    {
        return !String.IsNullOrEmpty(expected) && ValueText(value, "diagnosticVersion") == "click-5" &&
            ValueText(value, "sessionId") == expected && Flag(value, "hasRecording");
    }

    private void KeepSnapshot(object value)
    {
        if (!SameSession(value, sessionId)) return;
        lastWeb = value; lastWebAt = System.DateTime.UtcNow.ToString("o");
    }

    private void CheckSession(WebResult result, string operation)
    {
        if (!recording) return;
        // A busy best-effort coverage probe is not evidence of page/session loss.
        if (result.status == "request_pending") return;
        if (result.status != "complete" || !SameSession(result.value, sessionId) || !Flag(result.value, "ready"))
        {
            Invalidate(result.status == "complete" ? "web_session_changed" : "web_response_" + result.status);
            return;
        }
        KeepSnapshot(result.value);
        if (!Flag(result.value, "recording"))
        {
            // An automatic web stop is a valid ending; it is not input loss.
            Record("web_recording_ended", new { operation = operation });
            rawMouse.Stop("web_stopped");
            hostMessages.StopObservation();
            recording = false; sampler.Stop(); captureState = "stopped"; captureReason = "web_stopped";
            UpdateStatus("웹 기록이 종료됐어요 — 결과를 저장할 수 있어요");
        }
    }

    private async System.Threading.Tasks.Task Start()
    {
        if (recording || starting) { UpdateStatus(starting ? "웹 기록 준비를 확인하고 있어요" : "이미 점검 중이에요 — 씹힘 표시는 F8"); return; }
        if (cleanupSessionId != null || cleanupBusy || cleanupBlocked) { UpdateStatus("이전 웹 기록을 정리 중이에요 — 응답이 돌아오지 않으면 진단 창을 다시 여세요"); return; }
        if (pending != null && !pending.IsCompleted) { UpdateStatus("웹 응답 대기 중 — 새 점검은 응답 후 시작할 수 있어요"); return; }
        rows.Clear(); sequence = 0; dropped = 0; nativeCount = 0; webTests = 0; webTimeouts = 0;
        sessionObservationMode = observationMode.SelectedIndex == 1 ? "lightweight" : "detailed";
        sessionRawObservation = rawObservation.Checked;
        observationMode.Enabled = rawObservation.Enabled = false;
        hostMessages.Reset();
        nativeLongestGap = 0; lastSample = 0; lastWeb = null; lastWebAt = null;
        latestCoverage = null; latestCoverageStatus = "not_checked"; nextCoverageAt = 1000;
        rawMouse.PrepareSession();
        rawMouse.DetailedContext = sessionObservationMode == "detailed";
        attemptHasRecording = webStartDispatched = false;
        if (startCancellation != null) startCancellation.Dispose();
        var cancellation = new System.Threading.CancellationTokenSource(); startCancellation = cancellation;
        var token = cancellation.Token;
        int attempt = ++generation;
        string currentSession = System.Guid.NewGuid().ToString("N"); sessionId = currentSession;
        captureState = "starting"; captureReason = "waiting_for_web";
        foreach (System.Windows.Forms.Control control in Controls)
            if (control is System.Windows.Forms.Button && control.Text.StartsWith("창 버튼 ", System.StringComparison.Ordinal)) control.Text = "창 버튼 0";
        observation.SelectedIndex = 0;
        startedUtc = System.DateTime.UtcNow.ToString("o");
        clock.Restart(); recordingStartTimestamp = System.Diagnostics.Stopwatch.GetTimestamp(); starting = true; recording = false;
        leftDown = (GetAsyncKeyState(1) & 0x8000) != 0;
        Record("start_attempt", EnvironmentInfo());
        sampler.Start();
        UpdateStatus("웹 기록 준비를 확인하고 있어요 — 최대 10초");
        long deadline = UtcMilliseconds() + startTimeoutMs;
        try
        {
            while (attempt == generation && !token.IsCancellationRequested && UtcMilliseconds() < deadline)
            {
                int remaining = (int)Math.Max(1, deadline - UtcMilliseconds());
                var ready = await Script("snapshot", currentSession, deadline, Math.Min(scriptTimeoutMs, remaining));
                if (attempt != generation || token.IsCancellationRequested) { RequestCleanup(currentSession); return; }
                if (ready.status == "complete" && ValueText(ready.value, "diagnosticVersion") != "click-5")
                { captureReason = "incompatible_web_diagnostic"; break; }
                if (ready.status != "complete" || !Flag(ready.value, "ready"))
                {
                    await System.Threading.Tasks.Task.Delay(Math.Min(retryIntervalMs, Math.Max(1, (int)(deadline - UtcMilliseconds()))), token);
                    continue;
                }
                if (UtcMilliseconds() >= deadline) break;
                remaining = (int)Math.Max(1, deadline - UtcMilliseconds());
                webStartDispatched = true;
                var result = await Script("start", currentSession, deadline, Math.Min(scriptTimeoutMs, remaining));
                if (attempt != generation || token.IsCancellationRequested)
                { RequestCleanup(currentSession); return; }
                if (result.status == "complete" && SameSession(result.value, currentSession) &&
                    Flag(result.value, "ready") && Flag(result.value, "recording") && UtcMilliseconds() <= deadline)
                {
                    KeepSnapshot(result.value); attemptHasRecording = true;
                    starting = false; recording = true; captureState = "recording"; captureReason = "start_confirmed";
                    Record("start_confirmed", new { sessionId = currentSession });
                    var observedView = getView();
                    hostMessages.Attach(observedView);
                    bool rawReady = sessionRawObservation && owner.IsHandleCreated && rawMouse.Start(owner.Handle);
                    if (!sessionRawObservation) rawMouse.DisableForSession();
                    UpdateStatus("점검 중 — " + (sessionObservationMode == "lightweight" ? "가벼운 기록" : "상세 기록") + (sessionRawObservation ? rawReady ? " / Windows 관찰" : " / Windows 관찰 제한" : " / Windows 관찰 끔"));
                    return;
                }
                if (result.status == "complete" && ValueText(result.value, "diagnosticVersion") != "click-5")
                { captureReason = "incompatible_web_diagnostic"; break; }
                await System.Threading.Tasks.Task.Delay(Math.Min(retryIntervalMs, Math.Max(1, (int)(deadline - UtcMilliseconds()))), token);
            }
            if (attempt != generation || token.IsCancellationRequested) return;
            starting = recording = false; sampler.Stop(); captureState = "failed";
            rawMouse.Stop("start_failed");
            if (captureReason == "waiting_for_web") captureReason = "web_start_not_confirmed";
            Record("start_failed", new { reason = captureReason });
            RequestCleanup(currentSession);
            UpdateStatus("웹 기록을 시작하지 못했어요 — 입력 누락 여부는 아직 판단할 수 없습니다");
        }
        catch (System.OperationCanceledException) { RequestCleanup(currentSession); }
    }

    private static long UtcMilliseconds()
    { return (long)(System.DateTime.UtcNow - new System.DateTime(1970, 1, 1, 0, 0, 0, System.DateTimeKind.Utc)).TotalMilliseconds; }

    private async System.Threading.Tasks.Task Stop()
    {
        bool wasStarting = starting, wasRecording = recording;
        ++generation;
        if (startCancellation != null) startCancellation.Cancel();
        Record("stop_requested", new { duringStartup = wasStarting });
        rawMouse.Stop("user_stopped");
        hostMessages.StopObservation();
        starting = recording = false; sampler.Stop();
        if (wasStarting) { captureState = "not_started"; captureReason = "cancelled_during_start"; }
        else if (wasRecording) { captureState = "stopped"; captureReason = "user_stopped"; }
        await Cleanup(sessionId);
        if (cleanupSessionId != null && attemptHasRecording) { captureState = "incomplete"; captureReason = "web_stop_unconfirmed"; }
        UpdateStatus(wasStarting ? "점검 준비를 취소했어요 — 결과를 저장할 수 있습니다" : "점검 중지 — 결과를 저장하세요");
    }

    private async System.Threading.Tasks.Task Mark()
    {
        if (!recording) { UpdateStatus("점검 시작 후 씹힘 표시를 사용하세요"); return; }
        Record("user_mark", new { nativeCount = nativeCount, observation = Observation() });
        var result = await Script("mark");
        CheckSession(result, "mark");
        if (recording) UpdateStatus("씹힘 시점 표시 — 웹 " + result.status);
    }

    private void Sample(object sender, System.EventArgs e)
    {
        if (!recording && !starting) return;
        long now = clock.ElapsedMilliseconds;
        long gap = now - lastSample;
        if (lastSample > 0 && gap > nativeLongestGap) nativeLongestGap = gap;
        if (lastSample > 0 && gap > 100) Record("native_ui_timer_gap", new { milliseconds = gap, expectedMilliseconds = 50 });
        lastSample = now;
        if (now >= maximumSessionMs) {
            Record("auto_stop", null); recording = false; sampler.Stop();
            rawMouse.Stop("time_limit");
            hostMessages.StopObservation();
            captureState = "stopped"; captureReason = "time_limit"; RequestCleanup(sessionId);
            UpdateStatus("5분 점검 완료 — 결과를 저장하세요"); return;
        }
        if (recording) {
            var activeView = getView();
            if (sessionObservationMode == "detailed") rawMouse.SampleContext(activeView != null && !activeView.IsDisposed && activeView.IsHandleCreated ? activeView.Handle : System.IntPtr.Zero);
            if (now >= nextCoverageAt) { nextCoverageAt = now + 1000; ProbeCoverage(); }
        }
        bool down = (GetAsyncKeyState(1) & 0x8000) != 0;
        if (down == leftDown) return;
        leftDown = down;
        if (!owner.IsHandleCreated || GetForegroundWindow() != owner.Handle) return;
        System.Drawing.Point location = owner.PointToClient(System.Windows.Forms.Cursor.Position);
        if (!owner.ClientRectangle.Contains(location)) return;
        var view = getView();
        bool inWeb = view != null && !view.IsDisposed && view.Bounds.Contains(location);
        Record(down ? "sampled_left_down" : "sampled_left_up", new { eventSource = "GetAsyncKeyState_50ms_sample", x = location.X, y = location.Y, inWebView = inWeb, webViewFocused = view != null && view.ContainsFocus });
    }

    private sealed class WebResult
    {
        public string status;
        public object value;
    }

    private async System.Threading.Tasks.Task<WebResult> Script(string operation, string targetSession = null,
        long deadline = 0, int waitMilliseconds = 0)
    {
        var view = getView();
        if (IsDisposed) return new WebResult { status = "disposed" };
        if (scriptOverride == null && (view == null || view.IsDisposed || view.CoreWebView2 == null))
            return new WebResult { status = "unavailable" };
        if (operation != "coverage" && pendingOperation == "coverage" && pending != null && !pending.IsCompleted)
            await System.Threading.Tasks.Task.WhenAny(pending, System.Threading.Tasks.Task.Delay(scriptTimeoutMs + 100));
        if (IsDisposed) return new WebResult { status = "disposed" };
        if (pending != null && !pending.IsCompleted)
            return new WebResult { status = "request_pending" };
        long began = clock.ElapsedMilliseconds;
        int requestGeneration = generation;
        long sentUtc = UtcMilliseconds(), sentTimestamp = System.Diagnostics.Stopwatch.GetTimestamp();
        System.Threading.Tasks.Task<string> task = null;
        try {
            bool capture = operation == "snapshot" || operation == "mark" || operation == "stop" || operation == "start";
            string script = "(() => { const d = window.AXClickDiagnostic; if (!d) return null; ";
            if (operation == "coverage") script += "if (typeof d.coverage !== 'function') return null; const current = d.coverage(); if (current && current.sessionId === " + json.Serialize(targetSession) + " && current.recording && typeof d.setNativeCoverage === 'function') d.setNativeCoverage(" + json.Serialize(NativeCoverage()) + "); const result = current; ";
            else if (operation == "start") script += "const result = d.start(" + json.Serialize(targetSession) + "," + deadline.ToString(System.Globalization.CultureInfo.InvariantCulture) + "," + json.Serialize(new { observationMode = sessionObservationMode }) + "); ";
            else if (operation == "stop") script += "const result = d.stop('host_stop'," + json.Serialize(targetSession) + "); ";
            else if (operation != "snapshot") script += "const result = d." + operation + "(); ";
            script += capture ? "return d.snapshot(); })()" : "return result; })()";
            task = scriptOverride == null ? view.CoreWebView2.ExecuteScriptAsync(script) : scriptOverride(script);
            pending = task; pendingOperation = operation;
            int timeout = waitMilliseconds > 0 ? waitMilliseconds : scriptTimeoutMs;
            if (await System.Threading.Tasks.Task.WhenAny(task, System.Threading.Tasks.Task.Delay(timeout)) != task) {
                if (operation != "coverage" || recording && generation == requestGeneration) {
                webTimeouts++;
                Record("web_command_timeout", new { operation = operation, milliseconds = timeout,
                    nativeSentUtcMs = sentUtc, nativeTimedOutUtcMs = UtcMilliseconds(), nativeSentTimestamp = sentTimestamp,
                    nativeTimedOutTimestamp = System.Diagnostics.Stopwatch.GetTimestamp() });
                }
                ObserveLate(task, operation, targetSession);
                return new WebResult { status = "timeout" };
            }
            string raw = await task;
            if (raw == null || raw.Length > (operation == "coverage" ? 16384 : MaximumWebSnapshotCharacters)) return new WebResult { status = "size_limit" };
            object value = json.DeserializeObject(raw);
            string result = value == null ? "unavailable" : "complete";
            if (operation != "coverage") Record("web_command_response", new { operation = operation, milliseconds = clock.ElapsedMilliseconds - began, status = result,
                nativeSentUtcMs = sentUtc, nativeReceivedUtcMs = UtcMilliseconds(), nativeSentTimestamp = sentTimestamp,
                nativeReceivedTimestamp = System.Diagnostics.Stopwatch.GetTimestamp(),
                correlation = "Web clock sample is observed within this call bracket; events are not automatically paired across clocks." });
            if (capture && value != null) KeepSnapshot(value);
            return new WebResult { status = result, value = value };
        }
        catch (System.Exception error) {
            if (operation != "coverage" || recording && generation == requestGeneration)
                Record("web_command_error", new { operation = operation, type = error.GetType().Name });
            return new WebResult { status = "error" };
        }
        finally
        {
            if (task != null && task.IsCompleted && pending == task)
            {
                pending = null; pendingOperation = null;
                if (cleanupSessionId != null && operation != "stop") RequestCleanup(cleanupSessionId);
            }
        }
    }

    // A timed out COM request cannot be cancelled. Keep just one in flight and
    // observe its eventual completion instead of queueing more script requests.
    private async void ObserveLate(System.Threading.Tasks.Task<string> task, string operation, string targetSession)
    {
        object value = null; bool finished = false;
        try
        {
            string raw = await task;
            if (operation != "coverage" && raw != null && raw.Length <= MaximumWebSnapshotCharacters) { value = json.DeserializeObject(raw); finished = true; }
            if (!IsDisposed && operation != "coverage") Record("web_command_late_completion", new { operation = operation });
        }
        catch { if (!IsDisposed && operation != "coverage") Record("web_command_late_error", new { operation = operation }); }
        finally { if (pending == task) { pending = null; pendingOperation = null; } }
        if (IsDisposed) return;
        if (operation == "stop" && cleanupSessionId == targetSession && finished && CleanupConfirmed(value, targetSession))
        {
            KeepSnapshot(value); cleanupSessionId = null; cleanupBlocked = false;
            Record("web_cleanup_confirmed", new { late = true });
        }
        // A start can finish after Stop, timeout, or navigation invalidates it.
        // Never adopt it. Stop that ID only, after the sole in-flight call ends.
        if (operation == "start" && (targetSession != sessionId || !starting))
            RequestCleanup(targetSession);
        else if (cleanupSessionId != null && operation != "stop") RequestCleanup(cleanupSessionId);
    }

    private bool CleanupConfirmed(object value, string targetSession)
    {
        // null means this page has no diagnostic object. A different session is
        // safe because stop is scoped and cannot stop a replacement recording.
        return value == null || ValueText(value, "diagnosticVersion") == "click-5" &&
            (ValueText(value, "sessionId") != targetSession || !Flag(value, "recording"));
    }

    private async void RequestCleanup(string targetSession)
    {
        try { await Cleanup(targetSession); }
        catch { cleanupBlocked = true; Record("web_cleanup_failed", null); }
    }

    private async System.Threading.Tasks.Task Cleanup(string targetSession)
    {
        if (IsDisposed || String.IsNullOrEmpty(targetSession)) return;
        // A delayed continuation from an already cleaned attempt must not
        // introduce a cleanup warning into a newer confirmed session.
        if (targetSession != sessionId && cleanupSessionId != targetSession) return;
        cleanupSessionId = targetSession;
        if (cleanupBusy || (pending != null && !pending.IsCompleted)) return;
        cleanupBusy = true;
        try
        {
            var result = await Script("stop", targetSession);
            if (cleanupSessionId != targetSession) return;
            if ((result.status == "complete" || result.status == "unavailable") && CleanupConfirmed(result.value, targetSession))
            {
                KeepSnapshot(result.value); cleanupSessionId = null; cleanupBlocked = false;
                Record("web_cleanup_confirmed", new { late = false });
            }
            else
            {
                cleanupBlocked = true;
                Record("web_cleanup_unconfirmed", new { status = result.status });
            }
        }
        finally { cleanupBusy = false; }
    }

    private static string SafeCount(object value)
    {
        var data = value as System.Collections.Generic.Dictionary<string, object>;
        object count;
        if (data != null && data.TryGetValue("testCount", out count) && (count is int || count is long)) return "웹 숫자 " + count.ToString();
        return "화면 안 숫자와 비교하세요";
    }

    private string Observation() { return observation.SelectedIndex == 1 ? "visible" : observation.SelectedIndex == 2 ? "not_visible" : "unknown"; }
    private void UpdateStatus(string text)
    {
        if (IsDisposed) return;
        observationMode.Enabled = rawObservation.Enabled = !starting && !recording;
        status.Text = text + " / 창 " + nativeCount + " / 기록 " + rows.Count;
    }
    private static uint? BrowserProcessId(Microsoft.Web.WebView2.WinForms.WebView2 view)
    {
        try { return view == null || view.IsDisposed || view.CoreWebView2 == null ? (uint?)null : view.CoreWebView2.BrowserProcessId; }
        catch { return null; }
    }

    private static int Counter(object value, string name)
    {
        var data = Data(value); object item;
        if (data == null || !data.TryGetValue(name, out item) || !(item is int || item is long)) return 0;
        long count = System.Convert.ToInt64(item);
        return count < 0 ? 0 : (int)System.Math.Min(count, Int32.MaxValue);
    }

    private object NativeCoverage()
    {
        bool observedWeb = Counter(latestCoverage, "pointerDown") > 0 || Counter(latestCoverage, "pointerUp") > 0;
        string finding = !attemptHasRecording ? "waiting_for_web_activity" :
            !sessionRawObservation ? "raw_disabled_by_user" :
            rawMouse.RegisteredDuringCapture && !rawMouse.DetailedContext ? "raw_area_not_sampled_lightweight" :
            !rawMouse.RegisteredDuringCapture ? "raw_unavailable" : rawMouse.WebDown > 0 || rawMouse.WebUp > 0 ? "raw_web_observed" :
            observedWeb ? "raw_web_not_observed" : latestCoverageStatus != "complete" && latestCoverageStatus != "not_checked" ? "web_check_unavailable" : "waiting_for_web_activity";
        return new { sessionId = sessionId, verdict = attemptHasRecording && !recording ? "stopped" : finding, observationVerdict = finding,
            rawWebDown = rawMouse.WebDown, rawWebUp = rawMouse.WebUp,
            rawTotalDown = rawMouse.Down, rawTotalUp = rawMouse.Up, rawAreaSampled = rawMouse.DetailedContext,
            rawToolbarDown = rawMouse.ToolbarDown, rawToolbarUp = rawMouse.ToolbarUp, rawReceived = rawMouse.Received,
            rawReadFailures = rawMouse.ReadFailures, rawStatus = rawMouse.State, sampledAtUtcMs = UtcMilliseconds(),
            webCheckStatus = latestCoverageStatus };
    }

    private async void ProbeCoverage()
    {
        if (!recording || coverageBusy || IsDisposed || pending != null && !pending.IsCompleted) return;
        coverageBusy = true; int epoch = generation; string id = sessionId;
        try {
            var result = await Script("coverage", id);
            if (IsDisposed || !recording || epoch != generation || sessionId != id) return;
            latestCoverageStatus = result.status;
            if (result.status == "complete" && SameSession(result.value, id) && Flag(result.value, "ready") && Flag(result.value, "recording")) {
                // Explicit fixed fields only. Never replace the full event snapshot.
                latestCoverage = new { pointerDown = Counter(result.value,"pointerDown"), pointerUp = Counter(result.value,"pointerUp"),
                    clicks = Counter(result.value,"clicks"), testHandlerCount = Counter(result.value,"testHandlerCount"), testFrameCount = Counter(result.value,"testFrameCount"),
                    checkedAtUtcMs = UtcMilliseconds(), sessionId = id };
                latestCoverage = json.DeserializeObject(json.Serialize(latestCoverage));
            } else if (result.status == "complete") latestCoverageStatus = "session_not_matched";
            // Coverage absence is not a reason to stop the actual recording.
        } catch { if (!IsDisposed && recording && epoch == generation && id == sessionId) latestCoverageStatus = "unavailable"; }
        finally { coverageBusy = false; }
    }

    internal System.Threading.Tasks.Task FinishRecording() { return Stop(); }

    private async System.Threading.Tasks.Task OpenComparison()
    {
        if (minimalComparison || comparisonOpening) return;
        comparisonOpening = true;
        try {
            var view = getView();
            if (view == null || view.IsDisposed || view.CoreWebView2 == null) { UpdateStatus("웹 화면 준비 후 비교할 수 있어요"); return; }
            string module = ClickComparisonWindow.ReadDiagnosticModule();
            if (module == null) { UpdateStatus("비교 화면 파일을 찾지 못했어요 — 원래 점검은 계속 사용할 수 있어요"); return; }
            await Stop();
            if (cleanupSessionId != null || cleanupBusy || cleanupBlocked || rawMouse.HasOwnedRegistration) {
                UpdateStatus("원래 점검의 중지를 확인한 뒤 비교할 수 있어요 — 결과는 그대로 보관됩니다"); return;
            }
            UpdateStatus("원래 기록을 유지합니다 — 비교 창 결과는 별도로 저장하세요");
            using (var comparison = new ClickComparisonWindow(view.CoreWebView2.Environment, module, getRuntime(), sessionId, ClickComparisonWindow.ReadDiagnosticStyles())) comparison.ShowDialog(owner);
        } catch (System.Exception) { UpdateStatus("비교 화면을 열지 못했어요 — 원래 기록은 그대로 보관됩니다"); }
        finally { comparisonOpening = false; }
    }

    private object EnvironmentInfo()
    {
        var view = getView();
        float? dpi = null;
        double? zoom = null;
        var bounds = System.Drawing.Rectangle.Empty;
        try { using (var graphics = owner.CreateGraphics()) dpi = graphics.DpiX; } catch { }
        try { if (view != null && !view.IsDisposed) { zoom = view.ZoomFactor; bounds = view.Bounds; } } catch { }
        return new { appVersion = "0.23.49", baseCommit = "eddd06b2d083c1e80928df70ffa2bc34779c8d3a", edition = "click-diagnostic-5", runtime = getRuntime(),
            packageRevision = "r5", comparisonMode = minimalComparison ? "minimal_webview" : "app", sourceSessionId = sourceSessionId,
            observationMode = sessionObservationMode, rawObservationRequested = sessionRawObservation,
            runtimeSelection = String.IsNullOrEmpty(System.Environment.GetEnvironmentVariable("WEBVIEW2_BROWSER_EXECUTABLE_FOLDER")) ? "installed_or_policy" : "external_folder_override",
            additionalBrowserArgumentsPresent = !String.IsNullOrEmpty(System.Environment.GetEnvironmentVariable("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS")),
            runtimeComparisonRequested = System.Environment.GetEnvironmentVariable("AX_CLICK_DIAGNOSTIC_RUNTIME_COMPARISON") == "1",
            userDataFolderOverridePresent = !String.IsNullOrEmpty(System.Environment.GetEnvironmentVariable("WEBVIEW2_USER_DATA_FOLDER")),
            runtimePolicyOverrides = "not_enumerated", processId = System.Diagnostics.Process.GetCurrentProcess().Id,
            browserProcessId = BrowserProcessId(view),
            profileIsolation = System.Environment.GetEnvironmentVariable("AX_CLICK_DIAGNOSTIC_RUNTIME_COMPARISON") == "1" ? "launcher_isolated_profile_requested" :
                String.IsNullOrEmpty(System.Environment.GetEnvironmentVariable("WEBVIEW2_USER_DATA_FOLDER")) ? "diagnostic_default_profile_requested" : "external_override_not_verified",
            effectiveRuntimePolicy = "not_enumerated_profile_and_runtime_overrides_may_apply",
            sdk = typeof(Microsoft.Web.WebView2.Core.CoreWebView2).Assembly.GetName().Version.ToString(),
            windows = System.Environment.OSVersion.Version.ToString(), dpi = dpi,
            zoom = zoom, viewLeft = bounds.Left, viewTop = bounds.Top, viewWidth = bounds.Width, viewHeight = bounds.Height,
            coordinateSpace = "Native samples use WinForms client pixels; web samples use DOM CSS pixels. Native DPI, view bounds and WebView zoom are separate context, not an exact physical pointer measurement.",
            width = owner.ClientSize.Width, height = owner.ClientSize.Height,
            markHotkeyRegistered = keyMark, saveHotkeyRegistered = keySave };
    }

    private async System.Threading.Tasks.Task<object> CreateReport()
    {
        Record("export_requested", null);
        var result = await Script("snapshot");
        CheckSession(result, "snapshot");
        bool matched = result.status == "complete" && SameSession(result.value, sessionId) && Flag(result.value, "ready");
        bool cleanupUnconfirmed = attemptHasRecording && (cleanupSessionId != null || cleanupBlocked ||
            (!recording && matched && Flag(result.value, "recording")));
        string collectionStatus = captureState == "failed" ? "failed" :
            captureState == "incomplete" || starting || cleanupUnconfirmed ? "incomplete" :
            !attemptHasRecording ? "not_started" :
            !matched ? "incomplete" : recording ? "recording" : "captured";
        string reason = starting ? "start_pending" : cleanupUnconfirmed ? "cleanup_unconfirmed" :
            attemptHasRecording && !matched ? "web_snapshot_not_matched" : captureReason;
        Record("export_snapshot", new { status = result.status, collectionStatus = collectionStatus });
        return new {
            schemaVersion = 5, toolVersion = "click-diagnostic-5", savedUtc = System.DateTime.UtcNow.ToString("o"), startedUtc = startedUtc,
            environment = EnvironmentInfo(),
            clock = new { nativeFrequency = System.Diagnostics.Stopwatch.Frequency, nativeStartTimestamp = recordingStartTimestamp,
                nativeSnapshotTimestamp = System.Diagnostics.Stopwatch.GetTimestamp(), nativeSnapshotUtcMs = UtcMilliseconds(),
                interpretation = "Use web command send/receive brackets and the web clock sample; wall clocks and native/web relative times are not assumed identical." },
            inputObservation = rawMouse.Snapshot(),
            observationConfiguration = new { webMode = sessionObservationMode, rawInputRequested = sessionRawObservation,
                nativeContext = !sessionRawObservation ? "disabled_raw_off" : sessionObservationMode == "detailed" ? "synchronous_timed_samples" : "disabled_lightweight",
                hostMessages = "host_form_and_own_webview_control_only", immutableDuringSession = true,
                sampledButtonState = "foreground_only_50ms_in_all_modes",
                interpretation = "모드를 바꾼 뒤 새 점검을 시작해 비교합니다. 원시 입력 관찰을 꺼도 웹 기록, 호스트 메시지, 50ms 상태 표본은 유지합니다. 가벼운 기록도 계측 비용이 0은 아닙니다." },
            nativeMessageObservation = hostMessages.Snapshot(),
            supportMatrix = new { rawButtons = sessionRawObservation ? rawMouse.State : "disabled_by_user",
                hostWindowMessages = "observed_when_dispatched_to_own_managed_windows",
                webViewBrowserChildMessages = "not_observed_cross_process",
                operatingSystemCapture = sessionObservationMode == "detailed" && sessionRawObservation ? "sampled_current_state_not_transition_trace" : "disabled",
                browserNativeEventCounts = "see_web_browserEventCounts", independentWebListener = "see_web_independentObserver",
                inputReplay = false, processInjection = false, globalHooks = false,
                interpretation = "부모 창과 자체 WebView 컨트롤의 메시지는 실제 WndProc 호출만 기록합니다. 별도 프로세스 WebView 내부 창의 WM_LBUTTONUP 전달 여부는 이 기록으로 확인할 수 없습니다." },
            coverage = new { native = NativeCoverage(), web = latestCoverage, webCheckStatus = latestCoverageStatus,
                interpretation = "Coverage compares observation channels, not matched clicks. Missing records can be input loss or an observation gap; no device or WebView fault is inferred." },
            limits = new { nativeEventCapacity = 512, webEventCapacity = 1200, maximumSessionSeconds = maximumSessionMs / 1000, mouseSamplingMilliseconds = 50,
                maximumWebSnapshotCharacters = MaximumWebSnapshotCharacters, maximumReportCharacters = MaximumReportCharacters,
                webStartDeadlineMilliseconds = startTimeoutMs, webStartRetryMilliseconds = retryIntervalMs },
            collection = new { status = collectionStatus, reason = reason, hostState = captureState, sessionId = sessionId,
                webStartConfirmed = attemptHasRecording, webSessionMatched = matched, cleanupPending = cleanupSessionId != null,
                interpretation = "기록 미시작·불완전 상태의 빈 이벤트는 입력 유실 증거가 아닙니다. 수집이 확인된 구간만 비교하세요." },
            native = new { recording = recording, starting = starting, nativeTestCount = nativeCount, webTestResponses = webTests, webTimeouts = webTimeouts,
                longestUiTimerGapMs = nativeLongestGap, uiTimerGapRecordThresholdMs = 100, discarded = dropped, events = rows.ToArray() },
            webSnapshotStatus = result.status,
            webSnapshotUtc = matched ? lastWebAt : null,
            web = result.status == "complete" ? result.value : null,
            lastSuccessfulSnapshotUtc = lastWebAt,
            lastSuccessfulSnapshot = matched ? null : lastWeb,
            userObservedWebNumber = Observation(),
            interpretation = new string[] {
                "원시 마우스 down/up은 이 앱이 앞에 있을 때 Windows Raw Input에서 관찰한 버튼 변화입니다. WebView 하위 창의 WM_MOUSE 또는 DOM 전달 성공을 증명하지 않습니다.",
                "원시 입력 등록 실패, 기존 등록 존재 또는 관찰 미수신은 마우스 입력이 없었다는 뜻이 아닙니다. inputObservation의 지원 상태와 해제 결과를 확인하세요.",
                "마우스 상태 표본은 이 진단 창이 앞에 있을 때만 수집합니다. 50ms보다 짧은 누름은 빠질 수 있고 Windows 메시지 전달을 증명하지 않습니다.",
                "웹 처리 응답과 requestAnimationFrame 기록은 실제 모니터에 그림이 표시됐다는 증거가 아닙니다. 사용자가 본 숫자 변화와 함께 확인하세요.",
                "웹 snapshot timeout은 해당 요청의 응답이 제한 시간 안에 오지 않았다는 뜻입니다. 입력 손실의 원인을 확정하지 않습니다.",
                "창의 웹 처리 확인은 자바스크립트 호출 시험이며 실제 마우스 전달 시험은 화면 안 웹 테스트 버튼을 직접 눌러 확인합니다.",
                "웹 기록 준비 전의 테스트 클릭은 점검 기록에 포함하지 않습니다. 점검 중 — 웹과 창 기록 시작 확인 안내 후 비교하세요." }
        };
    }

    private async System.Threading.Tasks.Task Save()
    {
        if (saveBusy) return;
        saveBusy = true;
        try {
            var report = await CreateReport();
            string text = json.Serialize(report);
            var savedReport = Data(json.DeserializeObject(text));
            string savedState = ValueText(savedReport["collection"], "status");
            string savedStateLabel = savedState == "captured" || savedState == "recording" ? "기록 확인" :
                savedState == "failed" ? "시작 실패" : savedState == "not_started" ? "기록 미시작" : "기록 불완전";
            using (var dialog = new System.Windows.Forms.SaveFileDialog { Title = "클릭 점검 결과 저장", Filter = "진단 결과 (*.json)|*.json", FileName = "AX-click-diagnostic-" + System.DateTime.Now.ToString("yyyyMMdd-HHmmss") + ".json", AddExtension = true, DefaultExt = "json", OverwritePrompt = true }) {
                if (dialog.ShowDialog(owner) != System.Windows.Forms.DialogResult.OK) return;
                string path = dialog.FileName;
                await System.Threading.Tasks.Task.Run(delegate { System.IO.File.WriteAllText(path, text, new System.Text.UTF8Encoding(false)); });
            }
            UpdateStatus("진단 결과 저장 완료 — " + savedStateLabel);
        }
        catch (System.Exception error) {
            UpdateStatus("저장 실패 — " + error.GetType().Name + ". 저장 위치를 확인하세요");
        }
        finally { saveBusy = false; }
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing) {
            ++generation;
            if (startCancellation != null) { startCancellation.Cancel(); startCancellation.Dispose(); startCancellation = null; }
            starting = recording = false; ReleaseKeys(); sampler.Stop(); sampler.Dispose();
            if (rawMouse != null) { rawMouse.Stop("disposed"); rawMouse.Dispose(); }
            hostMessages.Dispose();
            owner.Activated -= Activated; owner.Deactivate -= Deactivated;
            owner.HandleCreated -= OwnerHandleCreated; owner.HandleDestroyed -= OwnerHandleDestroyed;
            owner.ResizeEnd -= WindowGeometryChanged;
        }
        base.Dispose(disposing);
    }
}

// Managed, own-process windows only. This is a scoped NativeWindow subclass,
// not an OS hook and never an injection into the WebView browser process.
internal sealed class ClickHostMessageProbe : System.Windows.Forms.NativeWindow, System.IDisposable
{
    private readonly System.Func<bool> recording;
    private readonly System.Collections.Generic.Queue<object> events = new System.Collections.Generic.Queue<object>();
    private System.Windows.Forms.Control control;
    private int sequence, discarded, observerErrors;
    private long callbackTicks, longestCallbackTicks;
    private string controlStatus = "not_attached";
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern int GetMessageTime();
    [System.Runtime.InteropServices.DllImport("kernel32.dll")]
    private static extern uint GetCurrentThreadId();
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(System.IntPtr hwnd, out uint pid);
    internal ClickHostMessageProbe(System.Func<bool> recording) { this.recording = recording; }
    internal void Reset() { Detach(); events.Clear(); sequence = discarded = observerErrors = 0; callbackTicks = longestCallbackTicks = 0; }
    internal void StopObservation()
    {
        if (control == null && Handle == System.IntPtr.Zero) return;
        Detach(); controlStatus = "detached_after_recording";
    }
    internal void Attach(System.Windows.Forms.Control value)
    {
        Detach();
        if (value == null || value.IsDisposed || !value.IsHandleCreated) { controlStatus = "unavailable_no_control"; return; }
        uint pid;
        if (GetWindowThreadProcessId(value.Handle, out pid) != GetCurrentThreadId() || pid != (uint)System.Diagnostics.Process.GetCurrentProcess().Id)
        { controlStatus = "unavailable_not_own_thread"; return; }
        try {
            AssignHandle(value.Handle); control = value;
            control.HandleDestroyed += HandleGone; controlStatus = "attached_own_managed_control";
        } catch { controlStatus = "unavailable_attach_failed"; }
    }
    private void HandleGone(object sender, System.EventArgs e) { Detach(); controlStatus = "control_handle_destroyed"; }
    private void Detach()
    {
        if (control != null) { control.HandleDestroyed -= HandleGone; control = null; }
        if (Handle != System.IntPtr.Zero) ReleaseHandle();
        controlStatus = "not_attached";
    }
    internal void Observe(System.Windows.Forms.Message message, string receiver)
    {
        try { ObserveCore(message, receiver); }
        catch { if (observerErrors < Int32.MaxValue) observerErrors++; }
    }
    private void ObserveCore(System.Windows.Forms.Message message, string receiver)
    {
        if (!recording()) return;
        string name;
        switch (message.Msg) {
            case 0x0201: name = "WM_LBUTTONDOWN"; break;
            case 0x0202: name = "WM_LBUTTONUP"; break;
            case 0x0203: name = "WM_LBUTTONDBLCLK"; break;
            case 0x0246: name = "WM_POINTERDOWN"; break;
            case 0x0247: name = "WM_POINTERUP"; break;
            case 0x024C: name = "WM_POINTERCAPTURECHANGED"; break;
            case 0x0215: name = "WM_CAPTURECHANGED"; break;
            case 0x001F: name = "WM_CANCELMODE"; break;
            default: return;
        }
        long entered = System.Diagnostics.Stopwatch.GetTimestamp();
        uint tick = unchecked((uint)System.Environment.TickCount), messageTime = unchecked((uint)GetMessageTime());
        bool mouse = message.Msg >= 0x0201 && message.Msg <= 0x0203;
        bool pointer = message.Msg == 0x0246 || message.Msg == 0x0247;
        long position = message.LParam.ToInt64();
        if (events.Count == 128) { events.Dequeue(); discarded++; }
        events.Enqueue(new { sequence = ++sequence, timestamp = entered, tickCount32 = tick, messageTime32 = messageTime,
            message = name, messageId = message.Msg, receiver = receiver, hwnd = message.HWnd.ToInt64(), threadId = GetCurrentThreadId(),
            x = mouse || pointer ? (int?)unchecked((short)(position & 0xffff)) : null,
            y = mouse || pointer ? (int?)unchecked((short)((position >> 16) & 0xffff)) : null,
            coordinateSpace = mouse ? "receiving_HWND_client_pixels" : pointer ? "screen_pixels" : "not_applicable",
            pointerId = pointer ? (int?)(message.WParam.ToInt64() & 0xffff) : null,
            messageTimeMeaning = "GetMessageTime is the last dequeued message time; for sent messages it may not identify this message. timestamp is the actual WndProc observation." });
        long cost = System.Diagnostics.Stopwatch.GetTimestamp() - entered;
        callbackTicks += cost; if (cost > longestCallbackTicks) longestCallbackTicks = cost;
    }
    protected override void WndProc(ref System.Windows.Forms.Message message)
    {
        Observe(message, "own_managed_webview_control");
        base.WndProc(ref message);
    }
    internal object Snapshot()
    {
        return new { status = "host_only", managedControlStatus = controlStatus, count = sequence, capacity = 128, discarded = discarded, observerErrors = observerErrors,
            actualBrowserChildDelivery = "not_observed_cross_process", events = events.ToArray(),
            observerCost = new { totalMs = Math.Round(callbackTicks * 1000.0 / System.Diagnostics.Stopwatch.Frequency, 4), maxMs = Math.Round(longestCallbackTicks * 1000.0 / System.Diagnostics.Stopwatch.Frequency, 4) },
            interpretation = "Actual message procedure observations on the host form and its own managed WebView control only. The browser process HWND is not subclassed. Zero events do not mean WebView lost input." };
    }
    public void Dispose() { Detach(); }
}

// Raw Input is a separate OS observation channel. It is NOT evidence that a
// WebView child HWND received a legacy message, nor a global input hook.
[System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Sequential)]
internal struct ClickRawRegistration
{
    internal ushort UsagePage, Usage;
    internal uint Flags;
    internal System.IntPtr Target;
}

internal interface IClickRawMouseApi
{
    bool Registrations(out ClickRawRegistration[] devices, out int error);
    bool Register(ClickRawRegistration device, out int error);
    bool InForeground(System.IntPtr owner);
    bool ReadButtons(System.IntPtr input, out ushort flags, out int error);
    object Context(System.IntPtr owner, System.IntPtr view);
    int MessageTime();
    void ReleaseBuffer();
}

internal interface IClickFocusSampleApi
{
    object FocusContext(System.IntPtr owner, out string signature);
}

internal sealed class ClickRawMouseObserver : System.IDisposable
{
    private sealed class CallbackTiming
    {
        public long entryTimestamp;
        public long? exitTimestamp;
        public double? costMs;
    }
    private readonly IClickRawMouseApi api;
    private readonly System.Action<string, object> emit;
    private System.IntPtr target;
    private bool active, owned, attempted, registeredEver;
    internal bool DetailedContext = true;
    private long callbackCount, callbackTicks, longestCallbackTicks, contextCount, contextTicks, longestContextTicks;
    private string state = "not_started", cleanup = "not_needed";
    private int error, readsFailed, downs, ups, received, inactive, invalidCode, foreignForeground, priorFocus, reads, nonButtons, accepted;
    private int webDown, webUp, toolbarDown, toolbarUp, outsideDown, outsideUp;
    private bool foregroundKnown, foreground;
    private uint foregroundSince, lastFocusSample;
    private string focusSignature;
    internal bool Active { get { return active; } }
    internal bool RegisteredDuringCapture { get { return registeredEver; } }
    internal bool HasOwnedRegistration { get { return owned; } }
    internal string State { get { return state; } }
    internal int WebDown { get { return webDown; } }
    internal int WebUp { get { return webUp; } }
    internal int Down { get { return downs; } }
    internal int Up { get { return ups; } }
    internal int ToolbarDown { get { return toolbarDown; } }
    internal int ToolbarUp { get { return toolbarUp; } }
    internal int Received { get { return received; } }
    internal int ReadFailures { get { return readsFailed; } }
    private static void Increment(ref int value) { if (value < Int32.MaxValue) value++; }
    private void ResetCounts()
    {
        downs = ups = readsFailed = received = inactive = invalidCode = foreignForeground = priorFocus = reads = nonButtons = accepted = 0;
        webDown = webUp = toolbarDown = toolbarUp = outsideDown = outsideUp = 0;
        foregroundKnown = false; focusSignature = null; lastFocusSample = 0;
        callbackCount = callbackTicks = longestCallbackTicks = contextCount = contextTicks = longestContextTicks = 0;
    }
    internal void PrepareSession()
    {
        if (active) Stop("prepare_new_session");
        ResetCounts(); attempted = registeredEver = false;
        state = owned ? "unavailable_prior_cleanup" : "not_started";
        if (!owned) { cleanup = "not_needed"; error = 0; }
    }
    internal ClickRawMouseObserver(IClickRawMouseApi api, System.Action<string, object> emit)
    { this.api = api; this.emit = emit; }
    internal void DisableForSession()
    {
        if (active || owned) Stop("disabled_by_user");
        state = owned ? "unavailable_prior_cleanup" : "disabled_by_user";
        EmitState();
    }
    private static bool CoversMouse(ClickRawRegistration row)
    { return row.UsagePage == 1 && (row.Usage == 2 || row.Usage == 0 && (row.Flags & 0x20) != 0); }
    private bool IsOurs(ClickRawRegistration row)
    { return row.UsagePage == 1 && row.Usage == 2 && row.Flags == 0x100 && row.Target == target; }
    internal bool Start(System.IntPtr hwnd)
    {
        if (active && target == hwnd) return true;
        if (owned) {
            Stop("before_restart");
            if (owned) {
                // A preceding capture's unremoved registration must not make its
                // old counts look like observations from the new capture.
                attempted = true; registeredEver = false; ResetCounts();
                state = "unavailable_prior_cleanup"; EmitState(); return false;
            }
        }
        attempted = true; registeredEver = false; ResetCounts(); error = 0;
        cleanup = "not_needed"; target = hwnd;
        if (hwnd == System.IntPtr.Zero) { state = "unavailable_no_window"; EmitState(); return false; }
        try
        {
            ClickRawRegistration[] rows;
            if (!api.Registrations(out rows, out error)) { state = "unavailable_registration_query"; EmitState(); return false; }
            foreach (var row in rows) if (CoversMouse(row))
            { state = "unavailable_existing_registration"; EmitState(); return false; }
            // INPUTSINK covers a focused WebView child in another process.
            // Foreground ownership and activation epoch are checked before any
            // packet read. Never NOLEGACY, CAPTUREMOUSE, hooks or keyboard.
            if (!api.Register(new ClickRawRegistration { UsagePage = 1, Usage = 2, Flags = 0x100, Target = target }, out error))
            { state = "unavailable_registration_failed"; EmitState(); return false; }
            active = owned = registeredEver = true; state = "active"; cleanup = "pending";
            ForegroundChanged(api.InForeground(target));
            EmitState(); return true;
        }
        catch (System.Exception) { state = "unavailable_api"; EmitState(); return false; }
    }
    private void EmitState() { emit("raw_input_status", Snapshot()); }
    internal void Stop(string reason)
    {
        active = false;
        if (!owned) { api.ReleaseBuffer(); return; }
        try
        {
            ClickRawRegistration[] rows;
            if (!api.Registrations(out rows, out error)) { cleanup = "unconfirmed_query_failed"; state = "stopped"; return; }
            bool current = false;
            foreach (var row in rows) if (IsOurs(row)) current = true;
            if (!current) { owned = false; cleanup = "registration_replaced_or_removed"; state = "stopped"; return; }
            if (!api.Register(new ClickRawRegistration { UsagePage = 1, Usage = 2, Flags = 1, Target = System.IntPtr.Zero }, out error))
            { cleanup = "unconfirmed_remove_failed"; state = "stopped"; return; }
            if (!api.Registrations(out rows, out error)) { cleanup = "unconfirmed_verify_failed"; state = "stopped"; return; }
            foreach (var row in rows) if (IsOurs(row))
            { cleanup = "unconfirmed_still_registered"; state = "stopped"; return; }
            owned = false; cleanup = "removed_verified"; state = "stopped";
        }
        catch (System.Exception) { cleanup = "unconfirmed_api"; state = "stopped"; }
        finally
        {
            api.ReleaseBuffer();
            if (attempted) emit("raw_input_stopped", new { reason = reason, observation = Snapshot() });
        }
    }
    internal void Observe(System.IntPtr code, System.IntPtr input, System.IntPtr view)
    {
        long enteredTimestamp = System.Diagnostics.Stopwatch.GetTimestamp();
        uint enteredTick = unchecked((uint)System.Environment.TickCount);
        long tickSampleCompleted = System.Diagnostics.Stopwatch.GetTimestamp();
        CallbackTiming callbackTiming = null;
        if (!attempted) return;
        Increment(ref received);
        if (!active) { Increment(ref inactive); return; }
        if (code.ToInt64() != 0 && code.ToInt64() != 1) { Increment(ref invalidCode); return; }
        try
        {
            bool eligible = api.InForeground(target); ForegroundChanged(eligible);
            if (!eligible) { Increment(ref foreignForeground); return; }
            uint messageTime = unchecked((uint)api.MessageTime());
            // Discard queued packets from before the most recent activation.
            if (unchecked((int)(messageTime - foregroundSince)) < 0) { Increment(ref priorFocus); return; }
            ushort flags;
            if (!api.ReadButtons(input, out flags, out error))
            {
                if (++readsFailed == 1) emit("raw_input_read_unavailable", new { nativeError = error });
                if (readsFailed >= 3) Stop("read_failed");
                return;
            }
            Increment(ref reads);
            // No move, wheel, device identity or raw coordinate payload is saved.
            if ((flags & 3) == 0) { Increment(ref nonButtons); return; }
            Increment(ref accepted);
            callbackTiming = new CallbackTiming { entryTimestamp = enteredTimestamp };
            object context = null;
            long contextStarted = System.Diagnostics.Stopwatch.GetTimestamp();
            if (DetailedContext) context = api.Context(target, view);
            long contextEnded = System.Diagnostics.Stopwatch.GetTimestamp();
            if (DetailedContext) {
                contextCount++; contextTicks += contextEnded - contextStarted;
                if (contextEnded - contextStarted > longestContextTicks) longestContextTicks = contextEnded - contextStarted;
            }
            string area = Area(context);
            uint callbackTick = unchecked((uint)System.Environment.TickCount);
            uint age = unchecked(callbackTick - messageTime);
            var detail = new { eventSource = "WM_INPUT_RAWMOUSE_button_flag", messageTime32 = messageTime,
                rawInputCode = code.ToInt64(), area = area,
                callbackTickCount32 = callbackTick, messageAgeMs = age <= 120000 ? (uint?)age : null,
                callbackEntryTimestamp = enteredTimestamp, callbackEntryTickCount32 = enteredTick,
                callbackEntryTickSampleEndTimestamp = tickSampleCompleted, callbackTiming = callbackTiming,
                entryMessageAgeMs = unchecked(enteredTick - messageTime) <= 120000 ? (uint?)unchecked(enteredTick - messageTime) : null,
                timingSampleTimestamp = System.Diagnostics.Stopwatch.GetTimestamp(), contextStartTimestamp = DetailedContext ? (long?)contextStarted : null,
                contextEndTimestamp = DetailedContext ? (long?)contextEnded : null, contextCostMs = DetailedContext ? (double?)Milliseconds(contextEnded - contextStarted) : null,
                contextStatus = DetailedContext ? "sampled_in_callback" : "disabled_lightweight",
                timingMeaning = "Message queue age at callback, not physical device time; null if outside the accepted 120 second range.",
                inputOrigin = "unknown_physical_or_synthetic", context = context };
            if ((flags & 1) != 0) { Increment(ref downs); if (area == "web") Increment(ref webDown); else if (area == "toolbar") Increment(ref toolbarDown); else Increment(ref outsideDown); emit("raw_left_down", detail); }
            if ((flags & 2) != 0) { Increment(ref ups); if (area == "web") Increment(ref webUp); else if (area == "toolbar") Increment(ref toolbarUp); else Increment(ref outsideUp); emit("raw_left_up", detail); }
        }
        catch (System.Exception)
        {
            readsFailed++; if (readsFailed == 1) emit("raw_input_read_unavailable", new { reason = "api_unavailable" });
            if (readsFailed >= 3) Stop("read_failed");
        }
        finally {
            long endedTimestamp = System.Diagnostics.Stopwatch.GetTimestamp();
            long cost = endedTimestamp - enteredTimestamp;
            if (callbackTiming != null) { callbackTiming.exitTimestamp = endedTimestamp; callbackTiming.costMs = Milliseconds(cost); }
            callbackCount++; callbackTicks += cost;
            if (cost > longestCallbackTicks) longestCallbackTicks = cost;
        }
    }
    private static double Milliseconds(long ticks)
    { return Math.Round(ticks * 1000.0 / System.Diagnostics.Stopwatch.Frequency, 4); }
    private static bool PropertyFlag(object value, string name)
    {
        if (value == null) return false;
        var property = value.GetType().GetProperty(name);
        return property != null && property.GetValue(value, null) is bool && (bool)property.GetValue(value, null);
    }
    private static string Area(object context)
    {
        if (PropertyFlag(context, "pointerInWebView")) return "web";
        var property = context == null ? null : context.GetType().GetProperty("windowUnderPointer");
        return property != null && PropertyFlag(property.GetValue(context, null), "inApp") ? "toolbar" : "outside_or_unknown";
    }
    internal void ForegroundChanged(bool value)
    {
        if (!active) return;
        if (!foregroundKnown || value != foreground) {
            foreground = value; foregroundKnown = true;
            if (value) foregroundSince = unchecked((uint)System.Environment.TickCount);
            emit("raw_foreground_eligibility", new { eligible = value, sinceTickCount32 = value ? (uint?)foregroundSince : null });
        }
    }
    internal void SampleContext(System.IntPtr view)
    {
        if (!active || !DetailedContext) return;
        bool eligible = api.InForeground(target); ForegroundChanged(eligible);
        if (!eligible) return;
        uint now = unchecked((uint)System.Environment.TickCount);
        if (lastFocusSample != 0 && unchecked(now - lastFocusSample) < 250) return;
        lastFocusSample = now;
        var focusApi = api as IClickFocusSampleApi;
        if (focusApi == null) return;
        try {
            string signature; object context = focusApi.FocusContext(target, out signature);
            if (signature != focusSignature) { focusSignature = signature; emit("native_focus_capture_sample", context); }
        } catch { if (focusSignature != "unavailable") { focusSignature = "unavailable"; emit("native_focus_capture_unavailable", null); } }
    }
    internal object Snapshot()
    {
        return new { rawInput = new { active = active, status = state, registrationAttempted = attempted,
                registeredDuringCapture = registeredEver, cleanupStatus = cleanup, ownedRegistrationUnreleased = owned,
                nativeError = error == 0 ? (int?)null : error, readFailures = readsFailed, leftDown = downs, leftUp = ups,
                webLeftDown = webDown, webLeftUp = webUp, toolbarLeftDown = toolbarDown, toolbarLeftUp = toolbarUp,
                outsideOrUnknownLeftDown = outsideDown, outsideOrUnknownLeftUp = outsideUp,
                receiptCounts = new { total = received, ignoredInactive = inactive, ignoredCode = invalidCode, ignoredNotOwnForeground = foreignForeground,
                    ignoredBeforeCurrentActivation = priorFocus, packetsRead = reads, packetsWithoutLeftButton = nonButtons, acceptedButtonPackets = accepted },
                deliveryObserved = downs > 0 || ups > 0, flags = "INPUTSINK_0x100_filtered_before_read", receiver = "diagnostic_host_HWND",
                contextMode = DetailedContext ? "detailed_synchronous" : "disabled_lightweight",
                observerCost = new { callbackCount = callbackCount, totalCallbackMs = Milliseconds(callbackTicks), maxCallbackMs = Milliseconds(longestCallbackTicks),
                    contextCount = contextCount, totalContextMs = Milliseconds(contextTicks), maxContextMs = Milliseconds(longestContextTicks),
                    interpretation = "Accepted-code active callback cost includes filtering, packet read, optional context and record append. It is observer cost, not OS-to-DOM input latency." },
                scope = "Confirmed recording only; accept RIM_INPUT and RIM_INPUTSINK only while own app is foreground. Before reading packet data reject other apps and pre-activation queued packets. Receipt counts are message callbacks, not clicks." },
            meaning = "Raw mouse button changes observed by the diagnostic receiver. Does not prove delivery to the WebView child HWND or DOM.",
            limitation = "No observed raw input can also mean unsupported delivery, remote-input differences or unavailable instrumentation. Window/capture metadata is sampled when the callback runs, not the historical release target." };
    }
    public void Dispose() { Stop("disposed"); }
}

internal sealed class ClickRawMouseApi : IClickRawMouseApi, IClickFocusSampleApi
{
    [System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Sequential)]
    private struct NativePoint { internal int X, Y; }
    [System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Sequential)]
    private struct NativeRect { internal int Left, Top, Right, Bottom; }
    [System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Sequential)]
    private struct GuiInfo
    {
        internal uint Size, Flags;
        internal System.IntPtr Active, Focus, Capture, MenuOwner, MoveSize, Caret;
        internal NativeRect CaretRect;
    }
    [System.Runtime.InteropServices.DllImport("user32.dll", SetLastError = true)]
    private static extern uint GetRegisteredRawInputDevices(System.IntPtr data, ref uint count, uint size);
    [System.Runtime.InteropServices.DllImport("user32.dll", SetLastError = true)]
    private static extern bool RegisterRawInputDevices([System.Runtime.InteropServices.In] ClickRawRegistration[] devices, uint count, uint size);
    [System.Runtime.InteropServices.DllImport("user32.dll", SetLastError = true)]
    private static extern uint GetRawInputData(System.IntPtr input, uint command, System.IntPtr data, ref uint size, uint headerSize);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern System.IntPtr GetForegroundWindow();
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern System.IntPtr GetAncestor(System.IntPtr window, uint flags);
    [System.Runtime.InteropServices.DllImport("user32.dll", SetLastError = true)]
    private static extern uint GetWindowThreadProcessId(System.IntPtr window, out uint process);
    [System.Runtime.InteropServices.DllImport("user32.dll", SetLastError = true)]
    private static extern bool GetGUIThreadInfo(uint thread, ref GuiInfo info);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern bool GetCursorPos(out NativePoint point);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern System.IntPtr WindowFromPoint(NativePoint point);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern bool IsChild(System.IntPtr parent, System.IntPtr child);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern int GetMessageTime();
    [System.Runtime.InteropServices.DllImport("user32.dll", CharSet = System.Runtime.InteropServices.CharSet.Unicode)]
    private static extern int GetClassName(System.IntPtr window, System.Text.StringBuilder text, int maximum);
    private System.IntPtr buffer;
    private const int BufferSize = 256;
    private static uint RegistrationSize { get { return (uint)System.Runtime.InteropServices.Marshal.SizeOf(typeof(ClickRawRegistration)); } }
    public bool Registrations(out ClickRawRegistration[] devices, out int error)
    {
        devices = new ClickRawRegistration[0]; error = 0; uint count = 0;
        if (GetRegisteredRawInputDevices(System.IntPtr.Zero, ref count, RegistrationSize) == UInt32.MaxValue)
        { error = System.Runtime.InteropServices.Marshal.GetLastWin32Error(); return false; }
        if (count > 64) { error = 122; return false; }
        if (count == 0) return true;
        uint capacity = count;
        var memory = System.Runtime.InteropServices.Marshal.AllocHGlobal(checked((int)(capacity * RegistrationSize)));
        try
        {
            uint result = GetRegisteredRawInputDevices(memory, ref count, RegistrationSize);
            if (result == UInt32.MaxValue || result > capacity) { error = System.Runtime.InteropServices.Marshal.GetLastWin32Error(); return false; }
            devices = new ClickRawRegistration[result];
            for (int i = 0; i < result; i++) devices[i] = (ClickRawRegistration)System.Runtime.InteropServices.Marshal.PtrToStructure(
                System.IntPtr.Add(memory, checked(i * (int)RegistrationSize)), typeof(ClickRawRegistration));
            return true;
        }
        finally { System.Runtime.InteropServices.Marshal.FreeHGlobal(memory); }
    }
    public bool Register(ClickRawRegistration device, out int error)
    {
        bool result = RegisterRawInputDevices(new[] { device }, 1, RegistrationSize);
        error = result ? 0 : System.Runtime.InteropServices.Marshal.GetLastWin32Error(); return result;
    }
    public bool InForeground(System.IntPtr owner)
    { var foreground = GetForegroundWindow(); return foreground == owner || foreground != System.IntPtr.Zero && GetAncestor(foreground, 2) == owner; }
    public bool ReadButtons(System.IntPtr input, out ushort flags, out int error)
    {
        flags = 0; error = 0;
        if (buffer == System.IntPtr.Zero) buffer = System.Runtime.InteropServices.Marshal.AllocHGlobal(BufferSize);
        uint size = BufferSize, header = (uint)(8 + 2 * System.IntPtr.Size);
        uint length = GetRawInputData(input, 0x10000003, buffer, ref size, header);
        if (length == UInt32.MaxValue || length > BufferSize || length < header + 24)
        { error = System.Runtime.InteropServices.Marshal.GetLastWin32Error(); return false; }
        if (System.Runtime.InteropServices.Marshal.ReadInt32(buffer) != 0) return true;
        flags = unchecked((ushort)System.Runtime.InteropServices.Marshal.ReadInt16(buffer, (int)header + 4));
        return true;
    }
    private static bool InApp(System.IntPtr window, System.IntPtr owner)
    { return window != System.IntPtr.Zero && (window == owner || GetAncestor(window, 2) == owner); }
    private static object WindowInfo(System.IntPtr window, System.IntPtr owner)
    {
        bool inApp = InApp(window, owner); uint process = 0;
        uint thread = inApp ? GetWindowThreadProcessId(window, out process) : 0;
        string className = null;
        if (inApp) { var text = new System.Text.StringBuilder(128); if (GetClassName(window, text, text.Capacity) > 0) className = text.ToString(); }
        // Do not include other apps' handles, process IDs, titles or names.
        return new { inApp = inApp, hwnd = inApp ? window.ToInt64() : (long?)null,
            processId = inApp ? process : (uint?)null, threadId = inApp ? thread : (uint?)null, className = className };
    }
    private static object[] ParentChain(System.IntPtr window, System.IntPtr owner)
    {
        var chain = new System.Collections.Generic.List<object>();
        for (int index = 0; index < 6 && InApp(window, owner); index++) {
            chain.Add(WindowInfo(window, owner)); if (window == owner) break;
            var parent = GetAncestor(window, 1); if (parent == window) break; window = parent;
        }
        return chain.ToArray();
    }
    private static object ThreadInfo(uint thread, System.IntPtr owner)
    {
        if (thread == 0) return new { available = false, nativeError = 0 };
        var info = new GuiInfo { Size = (uint)System.Runtime.InteropServices.Marshal.SizeOf(typeof(GuiInfo)) };
        if (!GetGUIThreadInfo(thread, ref info)) return new { available = false, nativeError = System.Runtime.InteropServices.Marshal.GetLastWin32Error() };
        return new { available = true, threadId = thread, flags = info.Flags,
            focus = WindowInfo(info.Focus, owner), capture = WindowInfo(info.Capture, owner), active = WindowInfo(info.Active, owner) };
    }
    public object Context(System.IntPtr owner, System.IntPtr view)
    {
        NativePoint point; bool located = GetCursorPos(out point);
        var hit = located ? WindowFromPoint(point) : System.IntPtr.Zero;
        uint ignored, receiverThread = GetWindowThreadProcessId(owner, out ignored);
        uint hitThread = InApp(hit, owner) ? GetWindowThreadProcessId(hit, out ignored) : 0;
        uint viewThread = InApp(view, owner) ? GetWindowThreadProcessId(view, out ignored) : 0;
        return new { sampledAtUtcMs = (long)(System.DateTime.UtcNow - new System.DateTime(1970, 1, 1, 0, 0, 0, System.DateTimeKind.Utc)).TotalMilliseconds,
            foregroundApp = InForeground(owner), rawReceiver = WindowInfo(owner, owner), windowUnderPointer = WindowInfo(hit, owner),
            pointerWindowParents = ParentChain(hit, owner), parentChainLimit = 6,
            pointerInWebView = view != System.IntPtr.Zero && (view == hit || IsChild(view, hit)),
            cursorScreenX = located ? point.X : (int?)null, cursorScreenY = located ? point.Y : (int?)null,
            receiverThread = ThreadInfo(receiverThread, owner),
            pointerThread = hitThread != receiverThread ? ThreadInfo(hitThread, owner) : null,
            webControlThread = viewThread != receiverThread && viewThread != hitThread ? ThreadInfo(viewThread, owner) : null,
            interpretation = "WindowFromPoint and GUI focus/capture are current samples, not a logged WM_MOUSE delivery target." };
    }
    public object FocusContext(System.IntPtr owner, out string signature)
    {
        var info = new GuiInfo { Size = (uint)System.Runtime.InteropServices.Marshal.SizeOf(typeof(GuiInfo)) };
        bool available = GetGUIThreadInfo(0, ref info);
        System.IntPtr focus = available && InApp(info.Focus, owner) ? info.Focus : System.IntPtr.Zero;
        System.IntPtr capture = available && InApp(info.Capture, owner) ? info.Capture : System.IntPtr.Zero;
        System.IntPtr active = available && InApp(info.Active, owner) ? info.Active : System.IntPtr.Zero;
        signature = available + ":" + focus.ToInt64() + ":" + capture.ToInt64() + ":" + active.ToInt64();
        return new { source = "GetGUIThreadInfo_foreground_250ms_change_sample", available = available,
            focus = WindowInfo(focus, owner), capture = WindowInfo(capture, owner), active = WindowInfo(active, owner),
            interpretation = "Current foreground thread focus/capture sample. Shorter changes may be missed; this is not a mouse-message delivery trace." };
    }
    public int MessageTime() { return GetMessageTime(); }
    public void ReleaseBuffer()
    {
        if (buffer == System.IntPtr.Zero) return;
        System.Runtime.InteropServices.Marshal.FreeHGlobal(buffer); buffer = System.IntPtr.Zero;
    }
}

// A separate own-window comparison: same installed WebView runtime/environment,
// fixed tiny HTML, diagnostic module only. No app routes, tokens or native bridge.
internal sealed class ClickComparisonWindow : System.Windows.Forms.Form
{
    private readonly Microsoft.Web.WebView2.WinForms.WebView2 view = new Microsoft.Web.WebView2.WinForms.WebView2();
    private readonly ClickDiagnosticPanel panel;
    private bool closing;
    private readonly ClickComparisonNavigation navigation = new ClickComparisonNavigation();
    internal ClickComparisonWindow(Microsoft.Web.WebView2.Core.CoreWebView2Environment environment, string module, string runtime, string sourceSession, string diagnosticStyles = null)
    {
        Text = "AX Workspace 간단 화면 비교";
        Width = 1000; Height = 740; MinimumSize = new System.Drawing.Size(780, 560);
        StartPosition = System.Windows.Forms.FormStartPosition.CenterParent;
        view.Dock = System.Windows.Forms.DockStyle.Fill;
        panel = new ClickDiagnosticPanel(this, delegate { return view; }, delegate { return runtime; }, null, null, true, sourceSession);
        // Docking runs in reverse z-order: reserve the toolbar before filling
        // the remaining area with WebView, so neither surface covers the other.
        Controls.Add(view); Controls.Add(panel); view.BringToFront();
        Shown += async delegate {
            try {
                await view.EnsureCoreWebView2Async(environment);
                if (IsDisposed) return;
                view.CoreWebView2.Settings.AreHostObjectsAllowed = false;
                view.CoreWebView2.Settings.IsWebMessageEnabled = false;
                view.CoreWebView2.Settings.AreDevToolsEnabled = false;
                view.CoreWebView2.Settings.AreDefaultContextMenusEnabled = false;
                view.CoreWebView2.Settings.AreBrowserAcceleratorKeysEnabled = false;
                view.CoreWebView2.NewWindowRequested += delegate(object sender, Microsoft.Web.WebView2.Core.CoreWebView2NewWindowRequestedEventArgs e) { e.Handled = true; };
                view.CoreWebView2.NavigationStarting += delegate(object sender, Microsoft.Web.WebView2.Core.CoreWebView2NavigationStartingEventArgs e) { if (!navigation.Allow(e.Uri)) e.Cancel = true; else panel.PageChanging(); };
                view.CoreWebView2.PermissionRequested += delegate(object sender, Microsoft.Web.WebView2.Core.CoreWebView2PermissionRequestedEventArgs e) { e.State = Microsoft.Web.WebView2.Core.CoreWebView2PermissionState.Deny; };
                view.CoreWebView2.DownloadStarting += delegate(object sender, Microsoft.Web.WebView2.Core.CoreWebView2DownloadStartingEventArgs e) { e.Cancel = true; };
                view.CoreWebView2.ProcessFailed += delegate(object sender, Microsoft.Web.WebView2.Core.CoreWebView2ProcessFailedEventArgs e) { panel.ProcessFailure(e.ProcessFailedKind.ToString(), "comparison_process_failed", 0); };
                if (!String.IsNullOrEmpty(diagnosticStyles)) {
                    string styleJson = new System.Web.Script.Serialization.JavaScriptSerializer().Serialize(diagnosticStyles);
                    await view.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync("document.addEventListener('DOMContentLoaded',()=>{const s=document.createElement('style');s.textContent=" + styleJson + ";document.head.append(s);},{once:true});");
                }
                await view.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync(module);
                if (IsDisposed) return;
                // The diagnostic module prepends its panel to main. Without
                // main it remains at the end of body and can start offscreen.
                // Scope sample-control styling so diagnostic labels stay small.
                string fixedHtml = "<!doctype html><html lang='ko'><meta charset='utf-8'><meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:\"><title>간단 화면 비교</title><style>html{overflow-y:auto}body{font:14px/1.45 'Segoe UI',sans-serif;padding:4px;margin:0;background:#f5f6fa;color:#26314b}main{min-width:0}.comparison-controls{margin:12px 8px}.comparison-controls h1{font-size:18px;margin:0 0 6px}.comparison-controls p{margin:6px 0}.comparison-controls button,.comparison-controls label{display:inline-flex;align-items:center;gap:8px;padding:8px;margin:4px 8px 4px 0;border:1px solid #b8bfd2;border-radius:8px;background:white;font:inherit}.comparison-controls input{width:18px;height:18px;margin:0}</style><main><section class='comparison-controls'><h1>간단 화면에서 비교</h1><p>위에서 점검 시작 후 웹 테스트와 아래 항목을 직접 누르세요. 이 창의 결과는 별도로 저장하세요.</p><button id='minimal-button' type='button'>버튼 0</button><p><label><input id='folder-mode-existing' name='mode' type='radio'>기존 폴더 사용하기</label><label><input id='folder-mode-new' name='mode' type='radio'>새 폴더 만들기</label></p><label><input id='trust' type='checkbox'>이 폴더를 신뢰합니다</label></section></main><script>let count=0;document.getElementById('minimal-button').addEventListener('click',event=>{event.currentTarget.textContent='버튼 '+(++count)});</script></html>";
                navigation.Prepare(fixedHtml);
                view.CoreWebView2.NavigateToString(fixedHtml);
            } catch (System.Exception) {
                if (!IsDisposed) System.Windows.Forms.MessageBox.Show(this, "간단 비교 화면을 열지 못했어요. 원래 점검 기록은 유지됩니다.", "비교 화면");
            }
        };
        FormClosing += async delegate(object sender, System.Windows.Forms.FormClosingEventArgs e) {
            if (closing) return;
            e.Cancel = true;
            await panel.FinishRecording(); closing = true;
            if (!IsDisposed) Close();
        };
        FormClosed += delegate { panel.Dispose(); view.Dispose(); };
    }
    protected override void WndProc(ref System.Windows.Forms.Message message)
    {
        if (panel != null) panel.ObserveHostMessage(message, "comparison_form");
        if (message.Msg == 0x00FF && panel != null) panel.ObserveRawInput(message.WParam, message.LParam);
        if (message.Msg == 0x0312 && panel != null && panel.Hotkey(message.WParam.ToInt32())) return;
        base.WndProc(ref message);
    }
    internal static string ReadDiagnosticModule()
    {
        string module = ReadAsset("click-diagnostic.js");
        return module != null && module.Contains("AXClickDiagnostic") && module.Contains("diagnosticVersion: 'click-5'") ? module : null;
    }
    internal static string ReadDiagnosticStyles() { return ReadAsset("click-diagnostic.css"); }
    private static string ReadAsset(string name)
    {
        var folder = new System.IO.DirectoryInfo(System.AppDomain.CurrentDomain.BaseDirectory);
        System.IO.DirectoryInfo root = folder.Name == "desktop" ? folder.Parent :
            folder.Name == "desktop-host" && folder.Parent != null && folder.Parent.Name == "build" ? folder.Parent.Parent : null;
        if (root == null) return null;
        var file = new System.IO.FileInfo(System.IO.Path.Combine(root.FullName, "local_app", "web", name));
        return !file.Exists || file.Length <= 0 || file.Length > 262144 ? null : System.IO.File.ReadAllText(file.FullName, System.Text.Encoding.UTF8);
    }
}

// NavigateToString can expose its internal data URI in NavigationStarting even
// though the document origin is about:blank. Only our exact fixed HTML is allowed
// once; this is deliberately not a data: scheme allowlist.
internal sealed class ClickComparisonNavigation
{
    private string initialUri;
    private bool pending;
    internal void Prepare(string fixedHtml)
    {
        initialUri = "data:text/html;charset=utf-8;base64," + System.Convert.ToBase64String(System.Text.Encoding.UTF8.GetBytes(fixedHtml));
        pending = true;
    }
    internal bool Allow(string uri)
    {
        if (pending && (uri == "about:blank" || System.String.Equals(uri, initialUri, System.StringComparison.Ordinal))) {
            pending = false; initialUri = null; return true;
        }
        // Blank navigation contains no external content; the owner invalidates
        // any current capture before permitting it.
        return uri == "about:blank";
    }
}
