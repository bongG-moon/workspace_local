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
    private static DesktopOutputQueue output;
    private static Action outputFailure;
    internal static void Emit(object value)
    {
        lock (OutputLock)
        {
            // Only bounded serialization/enqueue runs on the UI thread. A slow
            // parent pipe must not hold up Windows/WebView input processing.
            if (output != null) output.TryWrite(Json.Serialize(value));
        }
    }
    internal static void OnOutputFailure(Action closeOwnedWindow)
    {
        bool failed;
        lock (OutputLock) { outputFailure = closeOwnedWindow; failed = output != null && output.Failed; }
        if (failed) closeOwnedWindow();
    }
    private static void OutputFailed()
    {
        Action handler;
        lock (OutputLock) { handler = outputFailure; }
        if (handler != null) handler();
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
        var arguments = Environment.GetCommandLineArgs();
        if (arguments.Length > 1 && arguments[1] == "--exit-dialog")
            return WorkspaceExitDialog.Run(arguments);
        int exitCode = 0;
        try
        {
            // A winexe has no console code page. Set stream encodings without
            // calling SetConsoleCP, which fails for redirected GUI processes.
            Console.SetIn(new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false)));
            Console.SetOut(new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true });
            output = new DesktopOutputQueue(Console.Out, OutputFailed);
            WorkspaceTaskbar.SetProcessIdentity();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            var input = ReadLine();
            if (input != null)
            {
                var config = Json.Deserialize<Dictionary<string, object>>(input);
                Application.Run(new DesktopWindow(config));
            }
        }
        catch (Exception e)
        {
            // No exception text, URL, environment, auth fragment or file paths.
            Emit(new { type = "error", code = 47, hresult = e.HResult, stage = "host_startup" });
            exitCode = 47;
        }
        finally
        {
            // This is after the UI loop has ended. Preserve queued ready/error/
            // acknowledgement order without hanging shutdown on a broken reader.
            if (output != null && (!output.Complete(500) || output.Failed)) exitCode = 47;
        }
        return exitCode;
    }
}


// One FIFO writer owns stdout. A full/failed private channel is reported once,
// never repaired by silently dropping acknowledgements or blocking the UI.
internal sealed class DesktopOutputQueue
{
    internal const int MaximumRows = 128, MaximumCharacters = 256 * 1024;
    private readonly object gate = new object();
    private readonly Queue<string> rows = new Queue<string>();
    private readonly TextWriter sink;
    private readonly Action onFailure;
    private readonly Thread worker;
    private int characters;
    private bool accepting = true, failed;

    internal DesktopOutputQueue(TextWriter sink, Action onFailure)
    {
        if (sink == null) throw new ArgumentNullException("sink");
        this.sink = sink; this.onFailure = onFailure;
        worker = new Thread(WriteRows) { IsBackground = true, Name = "Workspace desktop output" };
        worker.Start();
    }
    internal bool Failed { get { lock (gate) return failed; } }
    internal int PendingRows { get { lock (gate) return rows.Count; } }
    internal bool TryWrite(string line)
    {
        bool notify = false;
        lock (gate)
        {
            if (!accepting) return false;
            if (line == null || line.Length > 16384 || rows.Count >= MaximumRows ||
                characters + line.Length + 1 > MaximumCharacters)
            {
                failed = true; accepting = false; notify = true;
                Monitor.PulseAll(gate);
            }
            else
            {
                rows.Enqueue(line); characters += line.Length + 1;
                Monitor.Pulse(gate); return true;
            }
        }
        if (notify && onFailure != null) onFailure();
        return false;
    }
    private void WriteRows()
    {
        while (true)
        {
            string line;
            lock (gate)
            {
                while (rows.Count == 0 && accepting) Monitor.Wait(gate);
                if (failed || rows.Count == 0) return;
                // Include the in-flight write in both capacity limits.
                line = rows.Peek();
            }
            try { sink.WriteLine(line); sink.Flush(); }
            catch (Exception e)
            {
                if (!(e is IOException) && !(e is ObjectDisposedException)) throw;
                bool notify;
                lock (gate) { notify = !failed; failed = true; accepting = false; Monitor.PulseAll(gate); }
                if (notify && onFailure != null) onFailure();
                return;
            }
            lock (gate) { rows.Dequeue(); characters -= line.Length + 1; }
        }
    }
    internal bool Complete(int milliseconds)
    {
        lock (gate) { accepting = false; Monitor.PulseAll(gate); }
        return worker.Join(Math.Max(0, milliseconds));
    }
}

// One stable, version-independent identity for the entry EXE and visible host.
// Shell properties are written once per handle, with no process polling.
internal static class WorkspaceTaskbar
{
    internal const string AppId = "AX.Workspace.Desktop";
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

internal sealed class WorkspaceTextLabel : Label
{
    internal bool StrongerEdges;
    internal WorkspaceTextLabel() { UseCompatibleTextRendering = true; }
    protected override void OnPaint(PaintEventArgs e)
    {
        WorkspaceNotificationFonts.PrepareText(e.Graphics);
        // Increase coverage of fine light strokes, retaining grayscale antialiasing.
        if (StrongerEdges) e.Graphics.TextContrast = 0;
        base.OnPaint(e);
    }
}

// A standalone native confirmation surface. No owner window, WebView controller,
// app URL, input replay or app shutdown API is available in this process.
internal sealed class WorkspaceExitDialog : Form
{
    private readonly List<Font> fonts = new List<Font>();
    private readonly List<Action> placements = new List<Action>();
    private readonly Color surface, outline;
    private readonly bool confirm, darkTextSurface;
    private float scale;
    private bool arranging;
    private const int WM_DPICHANGED = 0x02E0;
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern uint GetDpiForWindow(IntPtr window);
    private readonly Process parent;
    private readonly Stopwatch elapsed = Stopwatch.StartNew();
    private readonly System.Windows.Forms.Timer lifetime = new System.Windows.Forms.Timer { Interval = 1000 };
    private bool accepted;
    internal const int ApprovedExitCode = 10;
    internal const int MaximumLifetimeSeconds = 300;
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern uint GetDpiForSystem();
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern bool ReleaseCapture();
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern IntPtr SendMessage(IntPtr hwnd, uint message, IntPtr wparam, IntPtr lparam);

    internal static int Run(string[] args)
    {
        try
        {
            if (args.Length != 4 || (args[2] != "confirm" && args[2] != "notice") || !WorkspaceAppearance.Valid(args[3]))
                return 47;
            Console.SetIn(new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false)));
            var config = DesktopProgram.Json.Deserialize<Dictionary<string, object>>(DesktopProgram.ReadLine());
            object pidValue, messageValue;
            if (!config.TryGetValue("parentPid", out pidValue) || !(pidValue is int) || (int)pidValue <= 0)
                return 47;
            if (!config.TryGetValue("message", out messageValue) || !(messageValue is string) || ((string)messageValue).Length > 2048)
                return 47;
            using (var parent = Process.GetProcessById((int)pidValue))
            {
                if (parent.HasExited) return 0;
                // Only the independent tray dialog opts into per-monitor V2. The
                // System-aware WebView2 host must keep its Windows 10 compatibility.
                IntPtr previous = IntPtr.Zero;
                try { previous = SetThreadDpiAwarenessContext(new IntPtr(-4)); }
                catch (EntryPointNotFoundException) { }
                try
                {
                    WorkspaceTaskbar.SetProcessIdentity();
                    Application.EnableVisualStyles();
                    Application.SetCompatibleTextRenderingDefault(false);
                    float scale = 1;
                    try { scale = Math.Max(1, Math.Min(4, GetDpiForSystem() / 96f)); } catch { }
                    using (var dialog = new WorkspaceExitDialog(args[2] == "confirm", args[3], (string)messageValue, parent, scale))
                    {
                        if (previous != IntPtr.Zero) dialog.MatchMonitor();
                        // Ownerless so a stalled WebView cannot disable it.
                        dialog.ShowDialog();
                        return dialog.accepted ? ApprovedExitCode : 0;
                    }
                }
                finally { if (previous != IntPtr.Zero) SetThreadDpiAwarenessContext(previous); }
            }
        }
        catch { return 47; }
    }

    internal WorkspaceExitDialog(bool confirm, string theme, string message, Process parent, float scale)
    {
        this.parent = parent; this.confirm = confirm;
        var dark = WorkspaceAppearance.IsDark(theme);
        var contrast = SystemInformation.HighContrast;
        surface = contrast ? SystemColors.Window : dark ? Color.FromArgb(39, 44, 59) : Color.White;
        outline = contrast ? SystemColors.WindowText : dark ? Color.FromArgb(58, 67, 88) : Color.FromArgb(222, 224, 232);
        var primary = contrast ? SystemColors.WindowText : dark ? Color.FromArgb(232, 235, 243) : Color.FromArgb(35, 39, 51);
        darkTextSurface = dark && !contrast;
        var secondary = contrast ? SystemColors.WindowText : dark ? Color.FromArgb(209, 216, 230) : Color.FromArgb(57, 63, 80);
        var note = contrast ? SystemColors.WindowText : dark ? Color.FromArgb(195, 202, 218) : Color.FromArgb(72, 80, 100);
        var muted = contrast ? SystemColors.WindowText : dark ? Color.FromArgb(164, 175, 195) : Color.FromArgb(96, 104, 124);
        var accent = contrast ? SystemColors.Highlight : Color.FromArgb(112, 102, 195);
        Text = confirm ? "AX Workspace 완전 종료" : "AX Workspace 종료 안내";
        AccessibleName = Text; BackColor = surface; ForeColor = primary;
        FormBorderStyle = FormBorderStyle.None; AutoScaleMode = AutoScaleMode.None;
        StartPosition = FormStartPosition.Manual;
        ShowInTaskbar = true; MinimizeBox = MaximizeBox = false; KeyPreview = true;
        try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }
        DoubleBuffered = true;
        var brand = LabelAt("AX Workspace", 28, 24, 365, 25, 12, false, muted);
        brand.MouseDown += delegate(object sender, MouseEventArgs e) { if (e.Button == MouseButtons.Left) { ReleaseCapture(); SendMessage(Handle, 0x00A1, new IntPtr(2), IntPtr.Zero); } };
        LabelAt(confirm ? "앱을 완전히 종료할까요?" : "아직 종료하지 못했어요", 28, 66, 404, 36, 21, true, primary);
        string body = confirm ? "작성 중인 초안을 저장한 뒤\n진행 중인 작업과 연결을 종료합니다." : message;
        var details = LabelAt(body, 28, 114, 404, confirm ? 58 : 100, 14, false, secondary);
        details.AutoEllipsis = !confirm;
        if (confirm) LabelAt("저장된 대화와 파일은 유지됩니다.\n앱이 꺼져 있는 동안 예약은 실행되지 않습니다.", 28, 179, 404, 43, 12, false, note);
        var close = new ExitButton(false, surface, outline, muted, accent) { Text = "×", AccessibleName = "닫기", TabIndex = 2, TabStop = false };
        close.Borderless = true; Place(close, 399, 16, 40, 36, 21, false);
        close.Click += delegate { Close(); }; Controls.Add(close);
        var cancel = new ExitButton(false, surface, outline, primary, accent) { Text = confirm ? "취소" : "확인", AccessibleName = confirm ? "종료 취소" : "안내 닫기", TabIndex = 0 };
        Place(cancel, confirm ? 216 : 322, -62, 110, 38, 13, true);
        cancel.DialogResult = DialogResult.Cancel; Controls.Add(cancel);
        CancelButton = cancel; AcceptButton = cancel; ActiveControl = cancel;
        if (confirm)
        {
            var approve = new ExitButton(true, surface, outline, Color.White, accent) { Text = "완전 종료", AccessibleName = "AX Workspace 완전 종료", TabIndex = 1 };
            Place(approve, 336, -62, 96, 38, 13, true);
            approve.Click += delegate { accepted = true; Close(); }; Controls.Add(approve);
        }
        Arrange(scale, null);
        lifetime.Tick += delegate { try { if (parent.HasExited || elapsed.Elapsed.TotalSeconds >= MaximumLifetimeSeconds) Close(); } catch { Close(); } };
        Shown += delegate { cancel.Focus(); lifetime.Start(); Activate(); };
        FormClosing += delegate(object sender, FormClosingEventArgs e) { if (e.CloseReason == CloseReason.WindowsShutDown || e.CloseReason == CloseReason.TaskManagerClosing) accepted = false; };
    }
    private int S(float value) { return (int)Math.Round(value * scale); }
    // Keep original logical dimensions. Repeated moves must never scale an
    // already rounded position or rasterize an old bitmap at the new size.
    private void Place(Control control, int x, int y, int width, int height, float size, bool bold)
    {
        placements.Add(delegate {
            control.SetBounds(S(x), y < 0 ? Height + S(y) : S(y), S(width), S(height));
            var font = WorkspaceNotificationFonts.CreateFont(size * scale, bold);
            fonts.Add(font);
            control.Font = font;
        });
    }
    private void MatchMonitor()
    {
        // The hidden handle is already centered on the screen under the cursor.
        uint dpi = GetDpiForWindow(Handle);
        if (dpi != 0 && dpi != Math.Round(96 * scale)) Arrange(dpi / 96f, null);
    }
    private void Arrange(float factor, Point? origin)
    {
        if (arranging) return;
        arranging = true;
        SuspendLayout();
        try
        {
            float next = Math.Max(1, Math.Min(4, factor));
            if (next != scale)
            {
                scale = next;
                ClientSize = new Size(S(460), S(confirm ? 292 : 308));
                var previous = fonts.ToArray();
                fonts.Clear();
                foreach (var place in placements) place();
                foreach (var font in previous) font.Dispose();
                if (IsHandleCreated) UpdateRegion();
            }
            if (origin.HasValue) Location = origin.Value;
            else
            {
                var area = Screen.FromPoint(Cursor.Position).WorkingArea;
                Location = new Point(area.Left + Math.Max(0, (area.Width - Width) / 2), area.Top + Math.Max(0, (area.Height - Height) / 2));
            }
        }
        finally { ResumeLayout(false); arranging = false; }
        Invalidate(true);
    }
    protected override void WndProc(ref Message message)
    {
        if (message.Msg == WM_DPICHANGED && message.LParam != IntPtr.Zero && placements != null && scale > 0)
        {
            int dpi = (int)(message.WParam.ToInt64() & 0xffff);
            // The suggested RECT starts with the top-left in physical pixels.
            int x = System.Runtime.InteropServices.Marshal.ReadInt32(message.LParam);
            int y = System.Runtime.InteropServices.Marshal.ReadInt32(message.LParam, 4);
            if (dpi > 0) Arrange(dpi / 96f, new Point(x, y));
            message.Result = IntPtr.Zero;
            return;
        }
        base.WndProc(ref message);
    }
    private Label LabelAt(string text, int x, int y, int width, int height, float size, bool bold, Color color)
    {
        var label = new WorkspaceTextLabel { Text = text, StrongerEdges = darkTextSurface && !bold,
            ForeColor = color, BackColor = surface, AutoSize = false, AccessibleName = text, TabStop = false };
        Place(label, x, y, width, height, size, bold); Controls.Add(label); return label;
    }
    protected override CreateParams CreateParams
    { get { var value = base.CreateParams; value.ClassStyle |= 0x00020000; return value; } }
    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        if (scale > 0) UpdateRegion();
    }
    private void UpdateRegion()
    {
        using (var path = Rounded(new RectangleF(0, 0, Width, Height), S(14))) Region = new Region(path);
    }
    protected override void OnPaint(PaintEventArgs e)
    {
        base.OnPaint(e); e.Graphics.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
        using (var path = Rounded(new RectangleF(.5f, .5f, Width - 1, Height - 1), S(14)))
        using (var pen = new Pen(outline)) e.Graphics.DrawPath(pen, path);
    }
    internal static System.Drawing.Drawing2D.GraphicsPath Rounded(RectangleF rect, float radius)
    {
        var path = new System.Drawing.Drawing2D.GraphicsPath(); float d = Math.Min(radius * 2, Math.Min(rect.Width, rect.Height));
        path.AddArc(rect.X, rect.Y, d, d, 180, 90); path.AddArc(rect.Right - d, rect.Y, d, d, 270, 90);
        path.AddArc(rect.Right - d, rect.Bottom - d, d, d, 0, 90); path.AddArc(rect.X, rect.Bottom - d, d, d, 90, 90); path.CloseFigure(); return path;
    }
    protected override void Dispose(bool disposing)
    { if (disposing) { lifetime.Dispose(); foreach (var font in fonts) font.Dispose(); fonts.Clear(); } base.Dispose(disposing); }

    private sealed class ExitButton : Button
    {
        private readonly bool primary;
        private readonly Color surface, line, text, accent;
        private bool hover;
        internal bool Borderless;
        internal ExitButton(bool primary, Color surface, Color line, Color text, Color accent)
        {
            this.primary = primary; this.surface = surface; this.line = line; this.text = text; this.accent = accent;
            FlatStyle = FlatStyle.Flat; FlatAppearance.BorderSize = 0; UseVisualStyleBackColor = false;
            Cursor = Cursors.Hand; AccessibleRole = AccessibleRole.PushButton;
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
        }
        protected override void OnMouseEnter(EventArgs e) { hover = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { hover = false; Invalidate(); base.OnMouseLeave(e); }
        protected override void OnPaint(PaintEventArgs e)
        {
            e.Graphics.Clear(surface); e.Graphics.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            WorkspaceNotificationFonts.PrepareText(e.Graphics);
            var fill = primary ? accent : surface;
            if (hover) fill = ControlPaint.Light(fill, .09f);
            using (var path = Rounded(new RectangleF(.5f, .5f, Width - 1, Height - 1), Height / 4f))
            {
                using (var brush = new SolidBrush(fill)) e.Graphics.FillPath(brush, path);
                if (!Borderless && !primary) using (var pen = new Pen(line)) e.Graphics.DrawPath(pen, path);
            }
            using (var brush = new SolidBrush(text))
            using (var format = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center })
                e.Graphics.DrawString(Text, Font, brush, ClientRectangle, format);
            if (Focused && ShowFocusCues) ControlPaint.DrawFocusRectangle(e.Graphics, Rectangle.Inflate(ClientRectangle, -5, -5), text, fill);
        }
    }
}

internal static class WorkspaceInputEnvironment
{
    [System.Runtime.InteropServices.DllImport("kernel32.dll")]
    private static extern IntPtr GetCurrentProcess();
    [System.Runtime.InteropServices.DllImport("kernel32.dll", SetLastError = true)]
    [return: System.Runtime.InteropServices.MarshalAs(System.Runtime.InteropServices.UnmanagedType.Bool)]
    private static extern bool IsWow64Process2(IntPtr process, out ushort processMachine, out ushort nativeMachine);
    private static string Architecture(ushort machine)
    { return machine == 0x8664 ? "x64" : machine == 0xAA64 ? "arm64" : machine == 0x014c ? "x86" : null; }
    // Read-only, bounded build identity for diagnostics, never route admission.
    // Missing evidence must not be replaced with an inferred Windows version.
    internal static Dictionary<string, object> Snapshot(string runtime)
    {
        var result = new Dictionary<string, object> {
            { "productName", null }, { "editionId", null }, { "displayVersion", null },
            { "buildNumber", null }, { "ubr", null },
            { "process64Bit", Environment.Is64BitProcess },
            { "processArchitecture", null }, { "osArchitecture", null },
            { "sdkAssemblyVersion", null }, { "sdkFileVersion", null },
            { "runtimeVersion", runtime }
        };
        try
        {
            ushort processMachine, nativeMachine;
            if (IsWow64Process2(GetCurrentProcess(), out processMachine, out nativeMachine))
            {
                result["osArchitecture"] = Architecture(nativeMachine);
                result["processArchitecture"] = Architecture(processMachine == 0 ? nativeMachine : processMachine);
            }
        }
        catch { /* Older systems retain unknown architecture rather than guessing. */ }
        try
        {
            using (var key = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion", false))
            {
                if (key != null)
                {
                    foreach (var pair in new[] {
                        new[] { "ProductName", "productName" }, new[] { "EditionID", "editionId" },
                        new[] { "DisplayVersion", "displayVersion" }, new[] { "CurrentBuildNumber", "buildNumber" }
                    })
                    {
                        var value = key.GetValue(pair[0]) as string;
                        if (value != null && value.Length <= 128) result[pair[1]] = value;
                    }
                    var ubr = key.GetValue("UBR");
                    if (ubr is int && (int)ubr >= 0) result["ubr"] = (int)ubr;
                }
            }
        }
        catch { /* Leave unknown fields null; do not block the standard route. */ }
        try
        {
            var assembly = typeof(CoreWebView2Environment).Assembly;
            result["sdkAssemblyVersion"] = assembly.GetName().Version.ToString();
            result["sdkFileVersion"] = FileVersionInfo.GetVersionInfo(assembly.Location).FileVersion;
        }
        catch { /* A missing SDK identity cannot qualify an environment. */ }
        return result;
    }

}

internal sealed class DesktopWindow : Form
{
    private readonly Uri home;
    private readonly string profile;
    private readonly bool background;
    private readonly bool adminApiBridge;
    // The parent sends the resolved app preference; diagnostics retain explicit modes.
    private bool hostInputProcessing;
    private bool hostInputProcessingApplied;
    private bool userDataFolderVerified;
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
    private WorkspaceNotificationCard notificationCard;
    private string appearance;
    private bool darkAppearance, highContrastAppearance;
    private bool zoomFeedbackPending, zoomFeedbackRunning, zoomFeedbackVisible;
    private bool initialWebFocusPending, initialWebFocusQueued, webNavigationReady;

    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern bool ShowWindow(IntPtr window, int command);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern IntPtr GetForegroundWindow();
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern IntPtr GetFocus();
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern IntPtr GetCapture();
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern short GetAsyncKeyState(int key);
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
        hostInputProcessing = config.ContainsKey("hostInputProcessing") && (bool)config["hostInputProcessing"];
        object configuredTheme;
        appearance = config.TryGetValue("theme", out configuredTheme) ? configuredTheme as string : "light";
        if (!WorkspaceAppearance.Valid(appearance)) throw new InvalidDataException();
        Text = "AX Workspace";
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
        Activated += delegate { QueueInitialWebFocus(); };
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
            DesktopProgram.OnOutputFailure(delegate
            {
                // The parent can no longer receive reliable protocol replies.
                // Close only this owned view, as for control-pipe EOF.
                try { BeginInvoke((Action)Exit); } catch (InvalidOperationException) { }
            });
            if (controlReaderStarted) return;
            controlReaderStarted = true;
            var reader = new Thread(ReadCommands) { IsBackground = true, Name = "Workspace desktop control" };
            reader.Start();
        };
        SystemEvents.UserPreferenceChanged += UserPreferenceChanged;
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

    internal static bool SameUserDataFolder(string requested, string actual)
    {
        if (String.IsNullOrWhiteSpace(requested) || String.IsNullOrWhiteSpace(actual)) return false;
        return String.Equals(
            Path.GetFullPath(requested).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar),
            Path.GetFullPath(actual).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar),
            StringComparison.OrdinalIgnoreCase);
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
            userDataFolderVerified = false;
            var environment = await CoreWebView2Environment.CreateAsync(null, profile, options);
            runtimeVersion = environment.BrowserVersionString;
            // The environment can override the requested folder. Confirm the
            // folder actually in use before creating a controller or navigating.
            // Report only verification evidence, never either private path.
            userDataFolderVerified = SameUserDataFolder(profile, environment.UserDataFolder);
            if (!userDataFolderVerified)
                throw new InvalidOperationException("WebView2 user data folder differs from the app-owned profile.");
            if (exiting) return;
            // Record the actual loaded environment once. It does not override
            // the parent's startup choice or change the controller's route.
            var inputEnvironment = WorkspaceInputEnvironment.Snapshot(runtimeVersion);
            stage = "control_creation";
            CancelEventPoll();
            if (view != null) { Controls.Remove(view); view.Dispose(); }
            view = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = BackColor, AllowExternalDrop = true };
            initialWebFocusPending = true;
            webNavigationReady = false;
            Controls.Add(view);
            stage = "controller_creation";
            hostInputProcessingApplied = false;
            if (hostInputProcessing)
            {
                // Use the supported host routing; no synthetic input replay.
                // Unsupported runtimes must report initialization failure, not silently
                // claim this mode was applied while using the default path.
                var controllerOptions = environment.CreateCoreWebView2ControllerOptions();
                controllerOptions.AllowHostInputProcessing = true;
                if (!controllerOptions.AllowHostInputProcessing)
                    throw new InvalidOperationException("Input routing option was not applied.");
                await view.EnsureCoreWebView2Async(environment, controllerOptions);
                hostInputProcessingApplied = controllerOptions.AllowHostInputProcessing;
            }
            else await view.EnsureCoreWebView2Async(environment);
            if (exiting) return;
            stage = "view_configuration";
            ConfigureView(view, environment);
            // Ready is deliberately BEFORE navigation completes: Python starts
            // serving HTTP after the host is initialized. No startup deadlock.
            if (!started)
            {
                DesktopProgram.Emit(new { type = "ready", pid = Process.GetCurrentProcess().Id,
                    hwnd = Handle.ToInt64(), runtime = runtimeVersion, notificationCards = true,
                    hostInputProcessing = hostInputProcessingApplied,
                    userDataFolderVerified = userDataFolderVerified, inputEnvironment = inputEnvironment,
                    osVersion = Environment.OSVersion.Version.ToString() });
                started = true;
            }
            stage = "navigation";
            view.CoreWebView2.Navigate(home.AbsoluteUri);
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
            // The bounded handoff operation may include a format retry and a history summary.
            request.Timeout = request.ReadWriteTimeout =
                path == "/api/session/continue" && request.Method == "POST" ? 180000 : 30000;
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

    private sealed class RecoveryButton : Button
    {
        protected override void OnPaint(PaintEventArgs e)
        {
            WorkspaceNotificationFonts.PrepareText(e.Graphics);
            base.OnPaint(e);
        }
    }

    private static Panel CreateRecoveryPanel(EventHandler retryClick)
    {
        // At high DPI the explanation wraps to more lines when the window narrows.
        var layout = new TableLayoutPanel { Dock = DockStyle.Fill,
            Padding = new Padding(48), AutoScroll = true, ColumnCount = 1, RowCount = 3 };
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        var label = new WorkspaceTextLabel { Dock = DockStyle.Top, AutoSize = true, MinimumSize = new Size(0, 100),
            Text = "화면 연결이 잠시 끊겼어요.\n요청을 다시 보내지 않고 화면만 열 수 있어요." };
        var retry = new RecoveryButton { Dock = DockStyle.Top, AutoSize = true, MinimumSize = new Size(0, 48),
            UseCompatibleTextRendering = true, Text = "화면 다시 열기" };
        retry.Click += retryClick;
        layout.Controls.Add(label, 0, 0);
        layout.Controls.Add(retry, 0, 1);
        return layout;
    }

    private void ShowRecovery()
    {
        if (exiting || recovery != null) return;
        CancelEventPoll();
        recovery = CreateRecoveryPanel(async delegate { await InitializeView(); });
        ApplyAppearance();
        Controls.Add(recovery); recovery.BringToFront();
        DesktopProgram.Emit(new { type = "recovery" });
    }

    private void Notify(Dictionary<string, object> input, int id)
    {
        object receiptValue, kindValue, titleValue, messageValue, summaryValue, backgroundValue;
        input.TryGetValue("notificationId", out receiptValue);
        input.TryGetValue("kind", out kindValue);
        input.TryGetValue("title", out titleValue);
        input.TryGetValue("message", out messageValue);
        input.TryGetValue("summary", out summaryValue);
        input.TryGetValue("backgroundState", out backgroundValue);
        var backgroundState = backgroundValue as string ?? "";
        var summary = summaryValue as string ?? "";
        var receipt = receiptValue as string;
        var kind = kindValue as string;
        string reason = null;
        if (receipt == null || !Regex.IsMatch(receipt, @"\A[a-f0-9]{64}\z") ||
            (kind != "completed" && kind != "attention" && kind != "error") ||
            (backgroundValue != null && !(backgroundValue is string)) ||
            (backgroundState.Length > 0 && !((backgroundState == "completed" && kind == "completed") ||
                ((backgroundState == "error" || backgroundState == "cancelled") && kind == "error"))) ||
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
                    kind == "attention" || backgroundState.Length > 0 ? summary : "",
                    delegate(WorkspaceNotificationCard finished, bool opened)
                    {
                        if (ReferenceEquals(notificationCard, finished)) notificationCard = null;
                        DesktopProgram.Emit(new { type = opened ? "notification_opened" : "notification_dismissed",
                            notificationId = finished.Receipt });
                    }, darkAppearance, backgroundState);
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

    private void QueueInitialWebFocus()
    {
        // Async creation otherwise leaves native focus on the empty Form until
        // the first mouse press. Establish it once, outside navigation callbacks.
        // Never activate a background app, interrupt a held gesture, or reset an
        // existing page/native-control selection on later clicks or updates.
        var target = view;
        if (!initialWebFocusPending || initialWebFocusQueued || !webNavigationReady ||
            exiting || IsDisposed || target == null || target.IsDisposed) return;
        initialWebFocusQueued = true;
        try { BeginInvoke((Action)delegate
        {
            initialWebFocusQueued = false;
            if (exiting || IsDisposed) return;
            if (!ReferenceEquals(view, target)) { QueueInitialWebFocus(); return; }
            if (target.IsDisposed || !initialWebFocusPending || !webNavigationReady) return;
            if (target.ContainsFocus) { initialWebFocusPending = false; return; }
            if (GetForegroundWindow() != Handle || GetCapture() != IntPtr.Zero) return;
            foreach (int button in new[] { 1, 2, 4, 5, 6 })
                if ((GetAsyncKeyState(button) & 0x8000) != 0) return;
            IntPtr focused = GetFocus();
            if (focused != IntPtr.Zero && focused != Handle)
            { initialWebFocusPending = false; return; }
            if (target.Focus()) initialWebFocusPending = false;
        }); }
        catch (InvalidOperationException) { initialWebFocusQueued = false; }
    }

    private void ActivateWindow()
    {
        Show();
        // SW_RESTORE keeps Windows' normal/maximized state from before minimize.
        if (WindowState == FormWindowState.Minimized) ShowWindow(Handle, 9);
        Activate();
        if (view != null) view.Focus();
    }

    private async void ConfirmShutdown(Dictionary<string, object> input, int id, bool nativeConfirmed = false)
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
                    if (!nativeConfirmed) ActivateWindow();
                    // Native consent bypasses only the web confirmation button.
                    // The page still saves its draft and submits the one-use
                    // challenge through the authenticated API. This ACK means
                    // delivery only, never that storage or shutdown completed.
                    var argument = new JavaScriptSerializer().Serialize(confirmationId);
                    var method = nativeConfirmed ? "shutdownAfterConfirmation" : "confirmShutdown";
                    var result = await core.ExecuteScriptAsync("(function(){var desktop=globalThis.WorkspaceDesktop;" +
                        "return !!(desktop&&typeof desktop." + method + "==='function'&&" +
                        "desktop." + method + "(" + argument + ")===true);})()");
                    if (result != "true") reason = "unavailable";
                }
            }
            catch { reason = "unavailable"; }
        }
        DesktopProgram.Emit(new { type = "ack", id = id, ok = true,
            confirmationShown = !nativeConfirmed && reason == null,
            shutdownRequested = nativeConfirmed && reason == null, confirmationReason = reason });
    }

    private void ConfigureView(WebView2 page, CoreWebView2Environment environment)
    {
        var core = page.CoreWebView2;
        page.ZoomFactorChanged += delegate { if (page == view) PublishZoomFeedback(true); };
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
        { if (!SameOrigin(e.Uri) || new Uri(e.Uri).AbsolutePath != "/") e.Cancel = true; };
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
        core.ProcessFailed += delegate { if (page != view) return; DesktopProgram.Emit(new { type = "process_failed" }); ShowRecovery(); };
        core.NavigationCompleted += delegate(object sender, CoreWebView2NavigationCompletedEventArgs e)
        {
            if (page != view) return;
            if (!e.IsSuccess) { DesktopProgram.Emit(new { type = "navigation_failed", code = (int)e.WebErrorStatus }); ShowRecovery(); return; }
            if (recovery != null) { Controls.Remove(recovery); recovery.Dispose(); recovery = null; }
            view.BringToFront();
            webNavigationReady = true;
            QueueInitialWebFocus();
            PublishZoomFeedback(false);
            DesktopProgram.Emit(new { type = "loaded" });
        };
    }

    // A short observation window is armed only while "new task" is open.
    // Count completed, stationary presses in our foreground client. Neither
    // keystrokes nor pointer positions are logged. Never replay an input.
    private int watchGeneration;
    private bool replacingInput, automaticReported;
    private long stalledAt;

    private bool IsAppPage(WebView2 page)
    {
        if (page == null || page.IsDisposed || page.CoreWebView2 == null) return false;
        Uri source;
        string url = page.CoreWebView2.Source;
        return Uri.TryCreate(url, UriKind.Absolute, out source) && SameOrigin(url) && source.AbsolutePath == "/";
    }

    private async Task<string> InputScript(WebView2 page, string method)
    {
        if (!IsAppPage(page) || exiting) return null;
        var task = page.CoreWebView2.ExecuteScriptAsync(
            "globalThis.WorkspaceInputRecovery && globalThis.WorkspaceInputRecovery." + method);
        if (await Task.WhenAny(task, Task.Delay(1600)) != task) return null;
        return await task;
    }

    private bool Watching(WebView2 page, int ticket)
    {
        return !exiting && !initializing && !replacingInput && !automaticReported &&
            recovery == null && ticket == watchGeneration && page == view && Visible &&
            WindowState != FormWindowState.Minimized && GetForegroundWindow() == Handle;
    }

    private async void WatchDialog(int id)
    {
        var page = view;
        bool armed = Watching(page, watchGeneration) && webNavigationReady;
        DesktopProgram.Emit(new { type = "ack", id = id, ok = true, watching = armed });
        if (!armed) return;
        int ticket = ++watchGeneration;
        try
        {
            var clock = Stopwatch.StartNew();
            string last = await InputScript(page, "signal()");
            int missed = 0, elapsed = 0, checkAt = 1500;
            bool pressed = false, idle = false;
            Point origin = Point.Empty;
            while (clock.ElapsedMilliseconds < 30000 && last != null && Regex.IsMatch(last, "^[0-9]+$"))
            {
                await Task.Delay(25);
                if (!Watching(page, ticket)) return;
                bool left = GetAsyncKeyState(1) < 0;
                if (!left && !pressed)
                {
                    idle = true;
                    // Stop promptly when the dialog closes without a mouse action.
                    if (clock.ElapsedMilliseconds >= checkAt)
                    {
                        string current = await InputScript(page, "signal()");
                        if (current != last) missed = 0;
                        last = current;
                        checkAt = (int)clock.ElapsedMilliseconds + 1500;
                    }
                    continue;
                }
                if (!idle || GetAsyncKeyState(2) < 0 || GetAsyncKeyState(4) < 0)
                { pressed = false; idle = false; missed = 0; continue; }
                Point point = page.PointToClient(Cursor.Position);
                if (!page.ClientRectangle.Contains(point)) { pressed = false; idle = false; missed = 0; continue; }
                if (!pressed) { origin = point; elapsed = (int)clock.ElapsedMilliseconds; pressed = true; }
                if (Math.Abs(origin.X - point.X) >= 4 || Math.Abs(origin.Y - point.Y) >= 4 ||
                    clock.ElapsedMilliseconds - elapsed > 600) { pressed = false; idle = false; missed = 0; continue; }
                if (left) continue;
                pressed = false;
                await Task.Delay(350);
                if (!Watching(page, ticket)) return;
                string next = await InputScript(page, "signal()");
                if (next == last) missed++; else missed = 0;
                last = next;
                if (missed < 2) continue;
                await Task.Delay(700);
                if (!Watching(page, ticket) || GetAsyncKeyState(1) < 0 ||
                    await InputScript(page, "signal()") != last || !Watching(page, ticket)) return;
                automaticReported = true;
                stalledAt = Stopwatch.GetTimestamp();
                stalledSignal = last;
                DesktopProgram.Emit(new { type = "input_stalled" });
                return;
            }
        }
        catch { /* An unavailable page never authorizes automatic recovery. */ }
    }

    private string stalledSignal;
    private async Task<string> DraftProof(WebView2 page, bool save, Stopwatch clock)
    {
        if (await InputScript(page, save ? "begin(true)" : "begin(false)") != "true") return null;
        while (clock.ElapsedMilliseconds < 16500)
        {
            string proof = await InputScript(page, "proof()");
            if (proof != "\"pending\"")
                return proof != null && Regex.IsMatch(proof, "^\"[a-f0-9]{64}\"$") ? proof : null;
            await Task.Delay(100);
        }
        return null;
    }

    private async void RecoverInput(Dictionary<string, object> input, int id)
    {
        object requested, auto;
        if (replacingInput || exiting || initializing || recovery != null || !webNavigationReady ||
            !input.TryGetValue("hostInputProcessing", out requested) || !(requested is bool) ||
            !input.TryGetValue("automatic", out auto) || !(auto is bool))
        {
            DesktopProgram.Emit(new { type = "ack", id = id, ok = true, replaced = false });
            return;
        }
        replacingInput = true;
        ++watchGeneration;
        WebView2 old = view, candidate = null;
        bool replaced = false;
        var clock = Stopwatch.StartNew();
        try
        {
            if (!IsAppPage(old) || !userDataFolderVerified) return;
            if ((bool)auto && (!automaticReported || GetForegroundWindow() != Handle ||
                Stopwatch.GetTimestamp() - stalledAt > Stopwatch.Frequency * 3 ||
                await InputScript(old, "signal()") != stalledSignal)) return;
            if (GetAsyncKeyState(1) < 0 || GetAsyncKeyState(2) < 0 || GetAsyncKeyState(4) < 0) return;
            var environment = old.CoreWebView2.Environment;
            if (!SameUserDataFolder(profile, environment.UserDataFolder) || runtimeVersion != environment.BrowserVersionString) return;
            // Keep the original document alive until the new controller has
            // loaded the same session, drafts, stashes and attachment references.
            old.Enabled = false;
            string before = await DraftProof(old, true, clock);
            if (before == null || exiting || old != view) return;
            candidate = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = BackColor,
                AllowExternalDrop = true, Enabled = false };
            Controls.Add(candidate);
            candidate.SendToBack();
            var options = environment.CreateCoreWebView2ControllerOptions();
            options.AllowHostInputProcessing = (bool)requested;
            if (options.AllowHostInputProcessing != (bool)requested) return;
            var create = candidate.EnsureCoreWebView2Async(environment, options);
            if (await Task.WhenAny(create, Task.Delay(6000)) != create) return;
            await create;
            if (exiting || clock.ElapsedMilliseconds > 15000) return;
            ConfigureView(candidate, environment);
            candidate.ZoomFactor = old.ZoomFactor;
            var core = candidate.CoreWebView2;
            if (!SameUserDataFolder(profile, core.Environment.UserDataFolder)) return;
            var loaded = new TaskCompletionSource<bool>();
            EventHandler<CoreWebView2NavigationCompletedEventArgs> done = (sender, e) => loaded.TrySetResult(e.IsSuccess);
            core.NavigationCompleted += done;
            core.Navigate(home.AbsoluteUri);
            if (await Task.WhenAny(loaded.Task, Task.Delay(Math.Max(1, 16500 - (int)clock.ElapsedMilliseconds))) != loaded.Task) return;
            core.NavigationCompleted -= done;
            if (!await loaded.Task) return;
            while (await InputScript(candidate, "available()") != "true")
            {
                if (exiting || clock.ElapsedMilliseconds >= 16000) return;
                await Task.Delay(120);
            }
            if (await DraftProof(candidate, false, clock) != before || await InputScript(old, "proof()") != before ||
                exiting || old != view || recovery != null || clock.ElapsedMilliseconds > 20000) return;
            if (((bool)auto && GetForegroundWindow() != Handle) || GetAsyncKeyState(1) < 0 ||
                GetAsyncKeyState(2) < 0 || GetAsyncKeyState(4) < 0) return;
            candidate.Enabled = true;
            candidate.BringToFront();
            view = candidate;
            candidate = null;
            hostInputProcessing = hostInputProcessingApplied = (bool)requested;
            replaced = true;
            Controls.Remove(old);
            old.Dispose();
            if (!(bool)auto) ActivateWindow();
            else { initialWebFocusPending = true; QueueInitialWebFocus(); }
            PublishZoomFeedback(false);
            await InputScript(view, "complete()");
        }
        catch { /* Transaction rejected: leave the original window in place. */ }
        finally
        {
            try
            {
                if (candidate != null) { Controls.Remove(candidate); candidate.Dispose(); }
                if (!replaced && !exiting && old != null && !old.IsDisposed)
                {
                    old.Enabled = true;
                    old.BringToFront();
                    if (GetForegroundWindow() == Handle) old.Focus();
                }
            }
            catch { }
            replacingInput = false;
            DesktopProgram.Emit(new { type = "ack", id = id, ok = true, replaced = replaced,
                pid = Process.GetCurrentProcess().Id, hostInputProcessing = hostInputProcessingApplied,
                runtime = runtimeVersion, userDataFolderVerified = userDataFolderVerified,
                inputEnvironment = WorkspaceInputEnvironment.Snapshot(runtimeVersion) });
        }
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
                    if (command == "watch_input") { WatchDialog(id); return; }
                    if (command == "recover_input") { RecoverInput(input, id); return; }
                    if (command == "notify") { Notify(input, id); return; }
                    if (command == "confirm_shutdown") { ConfirmShutdown(input, id); return; }
                    if (command == "shutdown_after_confirmation") { ConfirmShutdown(input, id, true); return; }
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
    private void Exit() { exiting = true; Close(); }
    protected override void Dispose(bool disposing)
    {
        if (disposing) SystemEvents.UserPreferenceChanged -= UserPreferenceChanged;
        base.Dispose(disposing);
    }
}

// Two embedded static font faces, loaded on first use by an alert or exit dialog.
// GDI+ retains these private families directly: no installed font, registry entry,
// GDI font-name mapping or extra renderer is involved.
internal sealed class WorkspaceNotificationFonts : IDisposable
{
    private const int MaximumFontBytes = 32 * 1024 * 1024;
    private static readonly Lazy<WorkspaceNotificationFonts> Cache = new Lazy<WorkspaceNotificationFonts>(Create);
    private readonly Face medium, semibold;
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
        medium = Load("Workspace.NotoSansKR.Medium.ttf.gz");
        semibold = Load("Workspace.NotoSansKR.SemiBold.ttf.gz");
        try { fallback = new FontFamily("Malgun Gothic"); }
        catch
        {
            try { fallback = new FontFamily("Segoe UI"); }
            catch { fallback = new FontFamily(FontFamily.GenericSansSerif.Name); }
        }
    }
    internal static void PrepareText(Graphics graphics)
    {
        // LCD subpixel masks can leave colored edges in buffered WinForms
        // controls. Use grayscale for native surfaces and their measurements.
        graphics.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
    }
    internal static Font CreateFont(float pixels, bool emphasized)
    {
        var fonts = Cache.Value;
        var face = emphasized ? fonts.semibold : fonts.medium;
        if (!fonts.disposed && face != null)
            return new Font(face.Family, Math.Max(1, pixels), FontStyle.Regular, GraphicsUnit.Pixel);
        return new Font(fonts.fallback, Math.Max(1, pixels), emphasized ? FontStyle.Bold : FontStyle.Regular, GraphicsUnit.Pixel);
    }
    internal static bool EmbeddedAvailable { get { return Cache.Value.medium != null && Cache.Value.semibold != null; } }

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
        if (medium != null) medium.Dispose();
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
    [System.Runtime.InteropServices.DllImport("user32.dll", SetLastError = true)]
    private static extern bool SetWindowPos(IntPtr window, IntPtr insertAfter, int x, int y, int width, int height, uint flags);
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
        : this(notificationId, notificationKind, title, message, summary, onCompleted, dark, "") { }

    internal WorkspaceNotificationCard(string notificationId, string notificationKind,
        string title, string message, string summary, Action<WorkspaceNotificationCard, bool> onCompleted, bool dark,
        string backgroundState)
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
        // Keep Form.TopMost false: .NET Framework's CreateHandle/SetVisibleCore
        // uses activating SetWindowPos/focus paths when it is true. Native
        // topmost placement is supplied by CreateParams and Present instead.
        StartPosition = FormStartPosition.Manual;
        BackColor = surface;
        Padding = Padding.Empty;
        DoubleBuffered = true;
        Text = "AX Workspace 알림";
        string status = backgroundState == "completed" ? "백그라운드 작업 완료" : backgroundState == "error" ? "백그라운드 작업 실패"
            : backgroundState == "cancelled" ? "백그라운드 작업 중단" : kind == "completed" ? "작업 완료" : kind == "attention" ? "응답 대기" : "확인 필요";
        AccessibleName = backgroundState.Length > 0 ? status + " 알림"
            : kind == "completed" ? "작업 완료 알림" : kind == "attention" ? "응답 대기 알림" : "작업 확인 알림";
        AccessibleDescription = title + ". " + (backgroundState.Length > 0 ? message + (summary.Length > 0 ? ". " + summary : "")
            : summary.Length > 0 ? summary : message);
        statusLabel = MakeLabel(status, muted);
        titleLabel = MakeLabel(title, ink);
        titleLabel.AccessibleName = title;
        summaryLabel = MakeLabel(summary, SummaryInk);
        summaryLabel.TextAlign = ContentAlignment.TopLeft;
        summaryLabel.Visible = summary.Length > 0;
        summaryLabel.AccessibleName = summary;
        openButton = new NotificationButton(backgroundState.Length > 0 ? "열기" : kind == "completed" ? "결과" : "열기", accent,
            ActionInk, false);
        closeButton = new NotificationButton("", surface, muted, true);
        openButton.AccessibleName = backgroundState.Length > 0 ? "백그라운드 작업의 업무 열기" : kind == "completed" ? "완료된 업무의 결과 보기" : "해당 업무 열기";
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
        muted = highContrast ? SystemColors.GrayText : darkAppearance ? Color.FromArgb(173, 178, 199) : Color.FromArgb(94, 102, 122);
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
            value.ExStyle |= 0x08000000 | 0x00000080 | 0x00000008; // WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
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
        if (finished || IsDisposed || Visible) return;
        uint dpi = 96;
        try { dpi = GetDpiForWindow(referenceWindow); } catch { }
        Arrange(Screen.FromHandle(referenceWindow).WorkingArea, dpi == 0 ? 96 : dpi);
        // Do not assign an owner: a hidden/minimized main window must not hide
        // this notification. Its lifetime is explicitly owned by DesktopWindow.
        Show();
        if (finished || IsDisposed) return;
        // ShowWithoutActivation now controls the FIRST native show: managed
        // TopMost is false, so WinForms cannot activate during handle creation
        // or focus a child at the end of SetVisibleCore. Retain the normal
        // managed visibility, Load/Shown, and disposal lifecycle.
        if (!SetWindowPos(Handle, new IntPtr(-1), 0, 0, 0, 0, 0x0013)) // TOPMOST, NOMOVE | NOSIZE | NOACTIVATE
        {
            int error = System.Runtime.InteropServices.Marshal.GetLastWin32Error();
            Finish(false);
            throw new System.ComponentModel.Win32Exception(error);
        }
        elapsed.Restart(); lastTick = 0; lifetime.Start();
    }

    private void Arrange(Rectangle area, uint dpi)
    {
        if (arranging || IsDisposed) return;
        arranging = true;
        SuspendLayout();
        try
        {
            float previousScale = scale;
            float intended = Math.Max(.25f, dpi / 96f);
            int gap = Math.Max(0, Math.Min((int)Math.Round(16 * intended), Math.Min(area.Width, area.Height) / 12));
            bool hasSummary = summaryLabel.Text.Length > 0;
            float cardHeight = hasSummary ? 120f : 96f;
            scale = Math.Max(.01f, Math.Min(intended, Math.Min((area.Width - gap * 2) / 340f, (area.Height - gap * 2) / cardHeight)));
            ClientSize = new Size(Math.Min(area.Width, Px(340)), Math.Min(area.Height, Px(cardHeight)));
            Location = new Point(Math.Max(area.Left, area.Right - Width - gap), Math.Max(area.Top, area.Bottom - Height - gap));
            // WinForms can keep the original Font when assigned an equal instance.
            // Reuse it on same-scale display changes so it is never disposed in use.
            if (ownedFonts.Count == 0 || scale != previousScale)
            {
                var previousFonts = ownedFonts.ToArray(); ownedFonts.Clear();
                SetFont(statusLabel, 12, false); SetFont(titleLabel, 14, true);
                SetFont(openButton, 13, true); SetFont(summaryLabel, 12, false);
                foreach (var font in previousFonts) font.Dispose();
            }
            statusLabel.SetBounds(Px(56), Px(hasSummary ? 12 : 19), Px(232), Px(20));
            titleLabel.SetBounds(Px(56), Px(hasSummary ? 36 : 44), Px(194), Px(26));
            titleLabel.Text = FitTitle(titleLabel.AccessibleName, titleLabel.Font, titleLabel.ClientSize.Width);
            summaryLabel.SetBounds(Px(56), Px(66), Px(264), Px(40));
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

    // A shared prefix often identifies a project while the suffix identifies the
    // task or branch. Fit both to the actual private font only when laying out
    // the card. Always start from the full, accessible title on a DPI change.
    private static string FitTitle(string title, Font font, int width)
    {
        using (var graphics = Graphics.FromHwnd(IntPtr.Zero))
        {
            WorkspaceNotificationFonts.PrepareText(graphics);
            if (graphics.MeasureString(title, font).Width <= width) return title;
            var starts = System.Globalization.StringInfo.ParseCombiningCharacters(title);
            int low = 2, high = starts.Length - 1;
            string best = "…";
            while (low <= high)
            {
                int count = (low + high) / 2;
                string candidate = title.Substring(0, starts[(count + 1) / 2]).TrimEnd() + "…"
                    + title.Substring(starts[starts.Length - count / 2]).TrimStart();
                if (graphics.MeasureString(candidate, font).Width <= width)
                { best = candidate; low = count + 1; }
                else high = count - 1;
            }
            return best;
        }
    }

    private sealed class NotificationLabel : Label
    {
        protected override void OnPaint(PaintEventArgs e)
        {
            WorkspaceNotificationFonts.PrepareText(e.Graphics);
            if (TextAlign != ContentAlignment.TopLeft) { base.OnPaint(e); return; }
            // Draw the two-line summary with an ellipsis but no WinForms
            // AutoEllipsis tooltip floating over the notification actions.
            using (var brush = new SolidBrush(ForeColor))
            using (var format = new StringFormat(StringFormatFlags.LineLimit) { Trimming = StringTrimming.EllipsisCharacter })
                e.Graphics.DrawString(Text, Font, brush, ClientRectangle, format);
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
            WorkspaceNotificationFonts.PrepareText(e.Graphics);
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
