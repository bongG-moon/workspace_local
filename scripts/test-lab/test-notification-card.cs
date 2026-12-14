// Default: offline native component checks. Opt-in --live/--baseline additionally
// shows only isolated test Forms, never the installed app or account state. No
// mouse/keyboard input is injected. Reflection loads the shipped card itself.
using System;
using System.Diagnostics;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Windows.Forms;

internal static class TestNotificationCard
{
    private static readonly BindingFlags Private = BindingFlags.Instance | BindingFlags.NonPublic;
    private static Type cardType;
    private static Delegate completed;
    private static int opened, dismissed;
    private static int nativeNcChecks, nativeCornerChecks, nativeBorderChecks;
    private static Form explicitOpenTarget;
    private static bool threadOnly, continueForeground;
    [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] private static extern IntPtr GetActiveWindow();
    [DllImport("user32.dll")] private static extern IntPtr GetFocus();
    [DllImport("user32.dll")] private static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll")] private static extern bool IsWindow(IntPtr window);
    [DllImport("user32.dll")] private static extern bool PostMessage(IntPtr window, int message, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] private static extern IntPtr GetWindowLongPtr(IntPtr window, int index);
    [DllImport("user32.dll")]
    private static extern int GetGuiResources(IntPtr process, uint flags);
    [DllImport("dwmapi.dll")]
    private static extern int DwmGetWindowAttribute(IntPtr window, int attribute, out int value, int size);
    [DllImport("user32.dll")]
    private static extern bool GetWindowRect(IntPtr window, out NativeRect value);
    [DllImport("user32.dll")]
    private static extern bool GetClientRect(IntPtr window, out NativeRect value);
    [StructLayout(LayoutKind.Sequential)]
    private struct NativeRect { internal int Left, Top, Right, Bottom; }
    private static void Check(bool condition, string reason) { if (!condition) throw new Exception(reason); }
    private static void Completed(object card, bool wasOpened)
    {
        if (wasOpened)
        {
            opened++;
            // Mirror the existing explicit result-open contract using only our
            // own empty host. Never activate or navigate the installed app.
            if (explicitOpenTarget != null)
            {
                explicitOpenTarget.Show();
                explicitOpenTarget.WindowState = FormWindowState.Normal;
                explicitOpenTarget.Activate();
                explicitOpenTarget.Controls[0].Focus();
            }
        }
        else dismissed++;
    }
    private static Form Card(string kind, string title = "9월 실적 보고서 정리 · 긴 업무 제목 확인용 알림 카드입니다",
        string summary = "보고서에 사용할 자료 범위를 선택해 주세요. 선택한 범위로 결과를 정리합니다.")
    {
        return (Form)Activator.CreateInstance(cardType, Private, null, new object[] {
            new String('a', 64), kind, title,
            kind == "attention" ? "승인 또는 답변이 필요해요. 클릭하면 해당 업무를 열어요."
                : kind == "error" ? "작업 상태를 확인해 주세요. 클릭하면 해당 업무를 열어요."
                : "작업이 완료됐어요. 클릭하면 결과를 볼 수 있어요.",
            kind == "attention" ? summary : "", completed }, null);
    }
    private static Form BackgroundCard(string state, bool dark = false, string summary = "70페이지 문서 파싱")
    {
        return (Form)Activator.CreateInstance(cardType, Private, null, new object[] {
            new String('c', 64), state == "completed" ? "completed" : "error", "문서 분석 업무",
            "백그라운드 작업 상태를 확인해 주세요", summary, completed, dark, state }, null);
    }
    private static void Arrange(Form card, Rectangle area, uint dpi)
    {
        cardType.GetMethod("Arrange", Private).Invoke(card, new object[] { area, dpi });
        Check(area.Contains(card.Bounds), "Card escaped monitor working area");
        foreach (Control child in card.Controls)
            if (!(child is Label) || child.Text.Length > 0)
                Check(card.ClientRectangle.Contains(child.Bounds), "Child escaped card: " + child.Text);
    }
    private static int U16(byte[] data, int offset)
    {
        Check(offset >= 0 && offset <= data.Length - 2, "Truncated font data");
        return (data[offset] << 8) | data[offset + 1];
    }
    private static uint U32(byte[] data, int offset)
    {
        Check(offset >= 0 && offset <= data.Length - 4, "Truncated font data");
        return ((uint)U16(data, offset) << 16) | (uint)U16(data, offset + 2);
    }
    private static int Table(byte[] font, string tag)
    {
        int count = U16(font, 4);
        for (int index = 0; index < count; index++)
        {
            int entry = 12 + 16 * index;
            Check(entry <= font.Length - 16, "Invalid font table directory");
            if (font[entry] == tag[0] && font[entry + 1] == tag[1] && font[entry + 2] == tag[2] && font[entry + 3] == tag[3])
            {
                int offset = checked((int)U32(font, entry + 8)), size = checked((int)U32(font, entry + 12));
                Check(offset >= 0 && size >= 0 && offset <= font.Length - size, "Invalid font table bounds");
                return offset;
            }
        }
        throw new Exception("Required font table missing: " + tag);
    }
    private static bool HasGlyph(byte[] font, int cmap, int codepoint)
    {
        for (int index = 0, count = U16(font, cmap + 2); index < count; index++)
        {
            int entry = cmap + 4 + 8 * index, platform = U16(font, entry), encoding = U16(font, entry + 2);
            if (platform != 0 && !(platform == 3 && (encoding == 1 || encoding == 10))) continue;
            int mapping = checked(cmap + (int)U32(font, entry + 4)), format = U16(font, mapping);
            if (format == 12)
            {
                int groups = checked((int)U32(font, mapping + 12));
                for (int group = 0; group < groups; group++)
                {
                    int range = mapping + 16 + 12 * group;
                    uint first = U32(font, range), last = U32(font, range + 4);
                    if (codepoint < first) break;
                    if (codepoint <= last) return U32(font, range + 8) + (uint)codepoint - first != 0;
                }
            }
            else if (format == 4 && codepoint <= 0xffff)
            {
                int segments = U16(font, mapping + 6) / 2, ends = mapping + 14;
                int starts = ends + segments * 2 + 2, deltas = starts + segments * 2, offsets = deltas + segments * 2;
                for (int segment = 0; segment < segments; segment++)
                {
                    if (codepoint > U16(font, ends + segment * 2)) continue;
                    int first = U16(font, starts + segment * 2);
                    if (codepoint < first) break;
                    int delta = U16(font, deltas + segment * 2), offsetAt = offsets + segment * 2;
                    int distance = U16(font, offsetAt);
                    int glyph = distance == 0 ? codepoint : U16(font, offsetAt + distance + 2 * (codepoint - first));
                    return (distance == 0 || glyph != 0) && ((glyph + delta) & 0xffff) != 0;
                }
            }
        }
        return false;
    }
    private static void FontResource(Assembly assembly, string name, int weight)
    {
        byte[] font;
        using (var resource = assembly.GetManifestResourceStream(name))
        {
            Check(resource != null, "Missing private font resource: " + name);
            using (var decompressed = new GZipStream(resource, CompressionMode.Decompress))
            using (var bytes = new MemoryStream())
            { decompressed.CopyTo(bytes); font = bytes.ToArray(); }
        }
        Check(U32(font, 0) == 0x00010000, "Expected static TrueType font resource");
        Check(U16(font, Table(font, "OS/2") + 4) == weight, "Unexpected real font weight: " + name);
        int cmap = Table(font, "cmap");
        Check(HasGlyph(font, cmap, 'A') && HasGlyph(font, cmap, '0'), "Missing basic Latin glyphs: " + name);
        for (int codepoint = 0xac00; codepoint <= 0xd7a3; codepoint++)
            Check(HasGlyph(font, cmap, codepoint), "Incomplete Hangul font: " + name + " U+" + codepoint.ToString("X4"));
    }
    private static long Ink(Font font)
    {
        using (var image = new Bitmap(320, 60))
        {
            using (var graphics = Graphics.FromImage(image))
            {
                graphics.Clear(Color.White);
                graphics.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
                graphics.DrawString("가나다ABC 123", font, Brushes.Black, 0, 0, StringFormat.GenericTypographic);
            }
            long ink = 0;
            for (int y = 0; y < image.Height; y++)
                for (int x = 0; x < image.Width; x++) ink += 255 - image.GetPixel(x, y).R;
            return ink;
        }
    }
    private static void PrivateFonts(Assembly assembly)
    {
        var type = assembly.GetType("WorkspaceNotificationFonts", true);
        var flags = BindingFlags.Static | BindingFlags.NonPublic;
        Check((bool)type.GetProperty("EmbeddedAvailable", flags).GetValue(null, null), "Private fonts fell back to installed fonts");
        var create = type.GetMethod("CreateFont", flags);
        using (var medium = (Font)create.Invoke(null, new object[] { 20f, false }))
        using (var semibold = (Font)create.Invoke(null, new object[] { 20f, true }))
        {
            Check(medium.FontFamily.Name.StartsWith("Noto Sans KR", StringComparison.Ordinal)
                && semibold.FontFamily.Name.StartsWith("Noto Sans KR", StringComparison.Ordinal), "Unexpected private font families");
            Check(medium.Style == FontStyle.Regular && semibold.Style == FontStyle.Regular, "Emphasis must use real 600 face, not synthesized bold");
            Check(medium.Unit == GraphicsUnit.Pixel && semibold.Unit == GraphicsUnit.Pixel, "Font size does not follow manual DPI layout");
            long normalInk = Ink(medium), emphasizedInk = Ink(semibold);
            Check(normalInk > 0 && emphasizedInk > normalInk * 1.03, "Medium and semibold faces render the same weight");
        }
    }
    private static void RepeatMonitorLayout()
    {
        // Reuse one card across display/settings changes, including a second
        // layout at the very same DPI. WinForms may retain an equal Font.
        foreach (string kind in new[] { "completed", "attention" })
            using (var card = Card(kind))
                foreach (uint dpi in new uint[] { 96, 120, 144, 192, 96 })
                    foreach (int left in new[] { 0, 0, 1920, -1920, 0 })
                    {
                        var area = new Rectangle(left, 0, 1920, 1040);
                        Arrange(card, area, dpi);
                        int gap = (int)Math.Round(16 * dpi / 96f);
                        Check(card.Right == area.Right - gap && card.Bottom == area.Bottom - gap,
                            "Card lost its monitor-relative inset");
                        CompactLayout(card, dpi);
                        foreach (Control child in card.Controls)
                            Check(child.Font.GetHeight(96) > 0, "Relayout left an unusable font");
                    }
    }
    private static void ExitTypography(Form dialog, float scale)
    {
        var sizes = new[] { 12, 21, 14, 12 }; // Brand, title, body and note.
        int index = 0;
        foreach (Control label in dialog.Controls)
        {
            if (!(label is Label)) continue;
            Check(index < sizes.Length && Math.Abs(label.Font.Size - sizes[index] * scale) < .01f,
                "Exit dialog typography changed: " + label.Text);
            Check(label.Font.GetHeight(96) * label.Text.Split('\n').Length <= label.Height,
                "Exit dialog text exceeds its bounds: " + label.Text);
            index++;
        }
        Check(index == sizes.Length, "Missing exit dialog labels");
    }
    // Dispatch the same change to a single hidden form repeatedly. Creating
    // a fresh form at each scale would not catch accumulated rounding errors.
    private static void ExitScaleChanges(Form dialog)
    {
        var handle = dialog.Handle;
        var callback = dialog.GetType().GetMethod("WndProc", Private);
        IntPtr rect = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(NativeRect)));
        try
        {
            foreach (int dpi in new int[] { 120, 144, 96, 192, 120, 96 })
            {
                float scale = dpi / 96f;
                int width = (int)Math.Round(460 * scale), height = (int)Math.Round(292 * scale);
                var target = new NativeRect { Left = 40, Top = 60, Right = 40 + width, Bottom = 60 + height };
                Marshal.StructureToPtr(target, rect, false);
                var message = Message.Create(handle, 0x02E0, new IntPtr(dpi | dpi << 16), rect);
                callback.Invoke(dialog, new object[] { message });
                Check(dialog.Bounds == new Rectangle(40, 60, width, height), "Exit window DPI bounds drift");
                ExitTypography(dialog, scale);
                Check(dialog.AcceptButton == dialog.CancelButton && dialog.CancelButton != null, "Exit default changed");
                foreach (Control child in dialog.Controls)
                {
                    Check(dialog.ClientRectangle.Contains(child.Bounds), "Exit control outside window");
                    Check(child.Font.FontFamily.Name.StartsWith("Noto Sans KR", StringComparison.Ordinal),
                        "Lost embedded Korean font on DPI change");
                }
                GrayscaleText(dialog);
            }
        }
        finally { Marshal.FreeHGlobal(rect); }
    }

    private static void NativeFrame(Form card)
    {
        IntPtr window = card.Handle; // Hidden HWND only; no desktop activation or input.
        int value;
        if (DwmGetWindowAttribute(window, 1, out value, 4) >= 0)
        { nativeNcChecks++; Check(value == 0, "System non-client rendering adds an extra frame"); }
        if (DwmGetWindowAttribute(window, 33, out value, 4) >= 0)
        { nativeCornerChecks++; Check(value == 1, "System corner rounding conflicts with manual region"); }
        if (DwmGetWindowAttribute(window, 34, out value, 4) >= 0)
        { nativeBorderChecks++; Check(value == unchecked((int)0xfffffffe), "System border color was not disabled"); }
        NativeRect outer = new NativeRect(), client = new NativeRect();
        Check(GetWindowRect(window, out outer) && GetClientRect(window, out client), "Hidden native geometry unavailable");
        Check(outer.Right - outer.Left == client.Right - client.Left && outer.Bottom - outer.Top == client.Bottom - client.Top,
            "Native window contains an extra non-client frame");
    }
    private static void CompactLayout(Form card, uint dpi)
    {
        float scale = dpi / 96f;
        var summary = (Label)cardType.GetField("summaryLabel", Private).GetValue(card);
        bool hasSummary = summary.Text.Length > 0;
        Check(card.ClientSize == new Size((int)Math.Round(340 * scale), (int)Math.Round((hasSummary ? 120 : 96) * scale)), "Unexpected compact card dimensions");
        int labels = 0, buttons = 0;
        foreach (Control control in card.Controls)
        {
            if (control is Label)
            {
                labels++;
                Check(((Label)control).UseCompatibleTextRendering, "Private GDI+ font rendered through GDI label");
            }
            if (control is Button) buttons++;
            if (control.Text.Length != 0)
                Check(control.Font.FontFamily.Name.StartsWith("Noto Sans KR", StringComparison.Ordinal), "Private Noto font unavailable: " + control.Text);
        }
        Check(labels == 3 && buttons == 2, "Compact card must contain status/title/request and open/close controls");
        var status = (Label)cardType.GetField("statusLabel", Private).GetValue(card);
        var title = (Label)cardType.GetField("titleLabel", Private).GetValue(card);
        var action = (Button)cardType.GetField("openButton", Private).GetValue(card);
        Check(Math.Abs(status.Font.Size - 12 * scale) < .01f && Math.Abs(title.Font.Size - 14 * scale) < .01f
            && Math.Abs(action.Font.Size - 13 * scale) < .01f, "Typography hierarchy or DPI sizing changed");
        using (var graphics = Graphics.FromHwnd(IntPtr.Zero))
        {
            graphics.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
            Check(status.Bottom < title.Top && status.Font.GetHeight(graphics) <= status.Height,
                "Status text is clipped or overlaps the title");
            Check(graphics.MeasureString(action.Text, action.Font).Width <= action.Width - 29 * (action.Height / 28f),
                "Action text does not fit beside the arrow");
        }
        Check(!title.AutoEllipsis && !summary.AutoEllipsis, "Card text must not create native tooltip windows");
        Check(SystemInformation.HighContrast || (bool)cardType.GetField("darkAppearance", Private).GetValue(card)
            || status.ForeColor == Color.FromArgb(94, 102, 122), "Light status label has insufficient contrast");
        if (hasSummary)
        {
            Check(summary.Top > title.Bottom, "Request summary must be bounded below the task title");
            Check(summary.Top == Math.Round(66 * scale) && summary.Height == Math.Round(40 * scale)
                && Math.Abs(summary.Font.Size - 12 * scale) < .01f && 2 * summary.Font.GetHeight(96) <= summary.Height,
                "Request summary must retain compact two-line sizing");
            bool dark = (bool)cardType.GetField("darkAppearance", Private).GetValue(card);
            Check(SystemInformation.HighContrast || summary.ForeColor == (dark ? Color.FromArgb(203, 208, 224) : Color.FromArgb(75, 81, 98)),
                "Request summary does not follow the card palette");
        }
        Check(card.Region != null, "Missing uniform manual window region");
        float radius = 10 * scale;
        if (!SystemInformation.HighContrast)
        {
            Check(!card.Region.IsVisible(.15f * radius, .15f * radius), "Rounded region has square corner");
            Check(card.Region.IsVisible(.35f * radius, .35f * radius), "Rounded region radius exceeds 10 DIP");
        }
        Check(card.Region.IsVisible(card.Width / 2f, 1) && card.Region.IsVisible(1, card.Height / 2f), "Region clips straight borders");
    }
    private static void RecoveryLayout(Assembly assembly)
    {
        var create = assembly.GetType("DesktopWindow", true).GetMethod("CreateRecoveryPanel",
            BindingFlags.NonPublic | BindingFlags.Static);
        using (var panel = (Panel)create.Invoke(null, new object[] { new EventHandler(delegate { }) }))
        {
            panel.BackColor = Color.White; panel.ForeColor = Color.Black;
            var label = (Label)panel.Controls[0];
            var retry = (Button)panel.Controls[1];
            foreach (int pixels in new[] { 13, 27, 34 })
                using (var font = new Font("Segoe UI", pixels, GraphicsUnit.Pixel))
                {
                    panel.Font = font;
                    foreach (int width in new[] { 694, 1280, 694 })
                    {
                        panel.Size = new Size(width, 449);
                        panel.PerformLayout();
                        Check(label.Right <= panel.ClientSize.Width - panel.Padding.Right
                            && label.Height >= label.GetPreferredSize(new Size(label.Width, 0)).Height
                            && label.Bottom <= retry.Top && panel.ClientRectangle.Contains(retry.Bounds),
                            "Recovery instructions or retry button clipped after resize");
                    }
                    GrayscaleText(panel);
                    panel.Font = null;
                }
        }
    }
    private static void GrayscaleText(Control card)
    {
        // Verify the production label painter, not a substitute text renderer.
        // Coverage must blend foreground/background uniformly across channels;
        // ClearType color masks fail this check on the previous implementation.
        foreach (Control control in card.Controls)
        {
            var label = control as Label;
            if (label == null || label.Text.Length == 0) continue;
            using (var image = new Bitmap(label.Width, label.Height))
            {
                label.DrawToBitmap(image, label.ClientRectangle);
                var paper = label.BackColor; var ink = label.ForeColor;
                int antialiased = 0, chromatic = 0;
                for (int y = 0; y < image.Height; y++)
                    for (int x = 0; x < image.Width; x++)
                    {
                        var pixel = image.GetPixel(x, y);
                        double coverage = (paper.R - pixel.R) / (double)(paper.R - ink.R);
                        if (coverage > .02 && coverage < .98) antialiased++;
                        double green = paper.G + (ink.G - paper.G) * coverage;
                        double blue = paper.B + (ink.B - paper.B) * coverage;
                        if (Math.Abs(pixel.G - green) > 2 || Math.Abs(pixel.B - blue) > 2) chromatic++;
                    }
                Check(antialiased > 20, "Korean text lacks smoothed edge coverage: " + label.Text);
                Check(chromatic == 0, "Subpixel color fringes in buffered Korean text: " + label.Text);
            }
        }
    }
    private static void Render(Form card, string target)
    {
        using (var image = new Bitmap(card.Width, card.Height))
        {
            card.DrawToBitmap(image, card.ClientRectangle);
            // Hidden parents omit child controls in DrawToBitmap. Composite each
            // control's own painting at its actual layout without showing a Form.
            using (var graphics = Graphics.FromImage(image))
                foreach (Control child in card.Controls)
                {
                    if (child is Label && child.Text.Length == 0) continue;
                    using (var childImage = new Bitmap(child.Width, child.Height))
                    { child.DrawToBitmap(childImage, child.ClientRectangle); graphics.DrawImageUnscaled(childImage, child.Location); }
                }
            image.Save(target);
        }
    }
    private static void Collect() { GC.Collect(); GC.WaitForPendingFinalizers(); GC.Collect(); }
    private static IntPtr ObservedActiveWindow() { return threadOnly ? GetActiveWindow() : GetForegroundWindow(); }

    private sealed class ActivationTrace : NativeWindow, IDisposable
    {
        internal int Activated, Focused;
        internal readonly List<string> Stacks = new List<string>();
        internal ActivationTrace(Form card)
        {
            card.HandleCreated += delegate { AssignHandle(card.Handle); };
            if (card.IsHandleCreated) AssignHandle(card.Handle);
        }
        protected override void WndProc(ref Message message)
        {
            bool activating = message.Msg == 6 && ((int)message.WParam.ToInt64() & 0xffff) != 0;
            if (activating) Activated++;
            if (message.Msg == 7) Focused++;
            if ((activating || message.Msg == 7) && Stacks.Count < 4)
                Stacks.Add("WM=" + message.Msg + "\n" + Environment.StackTrace);
            base.WndProc(ref message);
        }
        public void Dispose() { if (Handle != IntPtr.Zero) ReleaseHandle(); }
    }
    private static void Present(Form card, IntPtr reference)
    { cardType.GetMethod("Present", Private).Invoke(card, new object[] { reference }); }
    private static void Finish(Form card, bool open)
    { cardType.GetMethod("Finish", Private).Invoke(card, new object[] { open }); }
    private static bool TimerEnabled(Form card)
    { return ((System.Windows.Forms.Timer)cardType.GetField("lifetime", Private).GetValue(card)).Enabled; }
    private static void NativeVisible(Form card)
    {
        Check(card.Visible && IsWindowVisible(card.Handle), "Managed/native visibility diverged");
        Check((GetWindowLongPtr(card.Handle, -20).ToInt64() & 8) != 0,
            "Native non-activating topmost placement missing");
        Check(card.Owner == null, "Notification acquired an owner and can disappear with a hidden host");
    }
    private static async Task Foreground(Form main)
    {
        main.Show(); main.WindowState = FormWindowState.Normal; main.Activate();
        bool accepted = !threadOnly && SetForegroundWindow(main.Handle); main.Controls[0].Focus();
        await Task.Delay(60);
        Console.WriteLine("Foreground setup: accepted={0}; expected={1}; foreground={2}; keyboard={3}; expectedKeyboard={4}; thread={5}",
            accepted, main.Handle, GetForegroundWindow(), GetFocus(), main.Controls[0].Handle, System.Threading.Thread.CurrentThread.ManagedThreadId);
        Check(ObservedActiveWindow() == main.Handle && GetFocus() == main.Controls[0].Handle,
            "Test foreground precondition unavailable; no click test was attempted");
    }
    private static async Task LiveCase(Form main, IntPtr expected, string condition, bool baseline)
    {
        opened = dismissed = 0;
        using (var card = Card("completed", "독립 알림 표시 검증"))
        using (var trace = new ActivationTrace(card))
        {
            int loaded = 0, shown = 0, visible = 0;
            card.Load += delegate { loaded++; };
            card.Shown += delegate { shown++; };
            card.VisibleChanged += delegate { if (card.Visible) visible++; };
            var focus = GetFocus();
            Present(card, main.Handle);
            var immediate = ObservedActiveWindow();
            NativeVisible(card);
            await Task.Delay(60);
            var settled = ObservedActiveWindow();
            Console.WriteLine("{0}: before={1}; immediate={2}; settled={3}; card={4}; activate={5}; focus={6}; Load={7}; Shown={8}; managed={9}; native={10}",
                condition, expected, immediate, settled, card.Handle, trace.Activated, trace.Focused, loaded, shown, card.Visible, IsWindowVisible(card.Handle));
            if (baseline)
            {
                foreach (var stack in trace.Stacks) Console.WriteLine(stack);
                Check(trace.Activated > 0 && immediate == card.Handle,
                    "Baseline activation did not reproduce on this machine");
            }
            else
            {
                if (trace.Activated != 0 || trace.Focused != 0)
                    foreach (var stack in trace.Stacks) Console.WriteLine(stack);
                Check(immediate == expected && settled == expected && trace.Activated == 0 && trace.Focused == 0,
                    "Notification changed activation/focus: " + condition);
                Check(GetFocus() == focus, "Notification changed keyboard focus: " + condition);
                Check(loaded == 1 && shown == 1 && visible == 1 && TimerEnabled(card), "Form lifecycle/timer did not initialize once");
                Present(card, main.Handle);
                Check(loaded == 1 && shown == 1 && visible == 1, "Duplicate Present replayed lifecycle");
            }
            IntPtr window = card.Handle;
            Finish(card, false); Finish(card, true);
            Check(card.IsDisposed && !IsWindow(window) && !TimerEnabled(card) && opened == 0 && dismissed == 1,
                "Dismiss left a native window/timer or duplicated a callback");
            if (!baseline) Present(card, main.Handle); // Finished cards cannot be revived.
        }
    }
    private static async Task LiveChecks(Form main, bool baseline)
    {
        Console.WriteLine("Runtime: " + typeof(Form).Assembly.FullName + "; " + typeof(Form).Assembly.Location);
        Console.WriteLine(threadOnly ? "SCOPE: test-thread activation only; OS foreground and foreign-process cases are NOT verified." : "SCOPE: OS foreground activation.");
        await Foreground(main);
        await LiveCase(main, main.Handle, "main foreground", baseline);
        if (baseline) return;
        using (var second = new Form { Text = "AX isolated second window", Size = new Size(400, 160), StartPosition = FormStartPosition.CenterScreen })
        {
            second.Controls.Add(new TextBox { Dock = DockStyle.Top, Text = "독립 키보드 초점 검증" });
            await Foreground(second);
            await LiveCase(main, second.Handle, "same-process second window foreground", false);
            main.WindowState = FormWindowState.Minimized;
            await Foreground(second);
            await LiveCase(main, second.Handle, "main minimized", false);
            Check(main.WindowState == FormWindowState.Minimized, "Notification restored minimized host");
            main.Hide();
            await Foreground(second);
            await LiveCase(main, second.Handle, "main hidden", false);
            Check(!main.Visible, "Notification revealed hidden host");
        }
        await Foreground(main);
        Process foreign = null;
        try
        {
            if (!threadOnly)
            {
            foreign = Process.Start(new ProcessStartInfo(Assembly.GetExecutingAssembly().Location, "--foreign-window")
            { UseShellExecute = false, CreateNoWindow = true, WindowStyle = ProcessWindowStyle.Hidden, RedirectStandardOutput = true });
            var ready = Task.Run(() => foreign.StandardOutput.ReadLine());
            await Task.WhenAny(ready, Task.Delay(5000));
            Check(ready.IsCompleted, "Foreign helper did not become ready within five seconds");
            string line = await ready;
            long raw;
            Check(Int64.TryParse(line, out raw) && raw != 0, "Foreign helper did not announce its own test window");
            IntPtr window = new IntPtr(raw);
            SetForegroundWindow(window);
            await Task.Delay(100);
            Check(GetForegroundWindow() == window, "Foreign helper foreground precondition denied");
            await LiveCase(main, window, "other-process test window foreground", false);
            PostMessage(window, 0x0010, IntPtr.Zero, IntPtr.Zero);
            Check(await Task.Run(() => foreign.WaitForExit(2000)), "Foreign helper failed to exit");
            }
        }
        finally
        {
            if (foreign != null) { if (!foreign.HasExited) foreign.Kill(); foreign.Dispose(); }
        }
        await Foreground(main);
        foreach (bool open in new[] { false, true })
        {
            opened = dismissed = 0;
            main.Hide();
            using (var card = Card("attention"))
            {
                explicitOpenTarget = main;
                Present(card, main.Handle);
                var action = (Control)cardType.GetField(open ? "openButton" : "closeButton", Private).GetValue(card);
                Check(action.AccessibilityObject.Role == AccessibleRole.PushButton, "Accessible action role changed");
                action.AccessibilityObject.DoDefaultAction();
                Finish(card, !open);
                Check(card.IsDisposed && opened == (open ? 1 : 0) && dismissed == (open ? 0 : 1), "Accessible action did not complete exactly once");
                if (open) Check(main.Visible && ObservedActiveWindow() == main.Handle && GetFocus() == main.Controls[0].Handle,
                    "Explicit result-open did not restore host keyboard focus");
                else Check(!main.Visible, "Dismiss revealed host");
                explicitOpenTarget = null;
            }
            await Foreground(main);
        }
        opened = dismissed = 0;
        using (var card = Card("error"))
        {
            Present(card, main.Handle);
            cardType.GetField("remaining", Private).SetValue(card, 0d);
            await Task.Delay(400);
            Check(card.IsDisposed && !TimerEnabled(card) && dismissed == 1 && opened == 0, "Lifetime expiry did not dismiss once");
        }
        using (var card = Card("completed"))
        {
            card.VisibleChanged += delegate { if (card.Visible) Finish(card, false); };
            Present(card, main.Handle);
            Check(card.IsDisposed && !TimerEnabled(card), "Close during initial show restarted a disposed timer");
        }
        for (int i = 0; i < 16; i++) using (var card = Card("completed")) { Present(card, main.Handle); Finish(card, false); }
        await Task.Delay(100); Collect();
        using (var process = Process.GetCurrentProcess())
        {
            process.Refresh();
            long managedBefore = GC.GetTotalMemory(true), privateBefore = process.PrivateMemorySize64;
            int gdiBefore = GetGuiResources(process.Handle, 0), userBefore = GetGuiResources(process.Handle, 1), handlesBefore = process.HandleCount;
            for (int i = 0; i < 128; i++)
            {
                using (var card = Card(i % 3 == 0 ? "attention" : i % 3 == 1 ? "error" : "completed"))
                using (var trace = new ActivationTrace(card))
                {
                    Present(card, main.Handle); NativeVisible(card);
                    if (i % 8 == 0) await Task.Delay(1);
                    var observed = ObservedActiveWindow();
                    if (observed != main.Handle || trace.Activated != 0 || trace.Focused != 0)
                        throw new Exception(String.Format("Repeated show changed focus: iteration={0} expected={1} active={2} card={3} activated={4} focused={5}",
                            i, main.Handle, observed, card.Handle, trace.Activated, trace.Focused));
                    Finish(card, false);
                    Check(card.IsDisposed && !TimerEnabled(card), "Repeated close leaked form or timer");
                }
            }
            await Task.Delay(200); Collect(); process.Refresh();
            long managedAfter = GC.GetTotalMemory(true), privateAfter = process.PrivateMemorySize64;
            int gdiAfter = GetGuiResources(process.Handle, 0), userAfter = GetGuiResources(process.Handle, 1), handlesAfter = process.HandleCount;
            Console.WriteLine("128 visible show-close cycles: GDI {0}->{1}; USER {2}->{3}; handles {4}->{5}; managedBytes {6}->{7}; privateBytes {8}->{9}",
                gdiBefore, gdiAfter, userBefore, userAfter, handlesBefore, handlesAfter, managedBefore, managedAfter, privateBefore, privateAfter);
            Check(gdiBefore > 0 && userBefore > 0 && gdiAfter <= gdiBefore + 8 && userAfter <= userBefore + 3 && handlesAfter <= handlesBefore + 8,
                "Native resource growth across visible show-close cycles");
            Check(managedAfter <= managedBefore + 4 * 1024 * 1024 && privateAfter <= privateBefore + 24 * 1024 * 1024,
                "Memory growth exceeded warmed-up process budget");
        }
        Console.WriteLine("PASS: non-activation in verified scope; hidden/minimized host; native/managed visibility and topmost; Load/Shown once; duplicate show; accessible explicit open/dismiss; expiry and close-during-show; 128 visible lifetime/resource cycles. No WebView click-delivery claim.");
    }

    private static int LiveMain(bool baseline)
    {
        int exit = 0;
        using (var main = new Form { Text = "AX isolated notification lifecycle test", Size = new Size(480, 180), StartPosition = FormStartPosition.CenterScreen })
        {
            main.Controls.Add(new TextBox { Dock = DockStyle.Top, Text = "독립 키보드 초점 검증" });
            main.Shown += async delegate
            {
                try
                {
                    await LiveChecks(main, baseline);
                    if (threadOnly && continueForeground)
                    {
                        // Windows may legitimately return foreground to this
                        // test main after closing its own second/card windows.
                        // Continue only if it already did; no input injection,
                        // Alt trick, other-app activation or thread attachment.
                        if (GetForegroundWindow() == main.Handle)
                        {
                            Console.WriteLine("Continuing with actual OS foreground, already held by the same isolated test main.");
                            threadOnly = false;
                            await LiveChecks(main, baseline);
                        }
                        else Console.WriteLine("UNVERIFIED: OS foreground prerequisite remained unavailable; thread-only result retained.");
                    }
                }
                catch (Exception error) { Console.Error.WriteLine(error); exit = 1; }
                finally { explicitOpenTarget = null; main.Close(); }
            };
            Application.Run(main);
        }
        return exit;
    }

    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            if (args.Length == 1 && args[0] == "--foreign-window")
            {
                using (var window = new Form { Text = "AX isolated foreign foreground", Size = new Size(400, 160) })
                {
                    window.Controls.Add(new TextBox { Dock = DockStyle.Top, Text = "독립 테스트 창" });
                    window.Shown += delegate { window.Controls[0].Focus(); Console.WriteLine(window.Handle.ToInt64()); Console.Out.Flush(); };
                    Application.Run(window);
                }
                return 0;
            }
            var assembly = Assembly.LoadFrom(Path.GetFullPath(args[0]));
            cardType = assembly.GetType("WorkspaceNotificationCard", true);
            FontResource(assembly, "Workspace.NotoSansKR.Medium.ttf.gz", 500);
            FontResource(assembly, "Workspace.NotoSansKR.SemiBold.ttf.gz", 600);
            completed = Delegate.CreateDelegate(typeof(Action<,>).MakeGenericType(cardType, typeof(bool)),
                typeof(TestNotificationCard).GetMethod("Completed", BindingFlags.Static | BindingFlags.NonPublic));
            var valid = cardType.GetMethod("ValidText", BindingFlags.Static | BindingFlags.NonPublic);
            Check((bool)valid.Invoke(null, new object[] { "한글 제목 😀", 100 }), "Valid title rejected");
            foreach (string value in new [] { "", "\ninvalid", "a\u202e", "\ud800", "\udc00", new String('가', 101) })
                Check(!(bool)valid.Invoke(null, new object[] { value, 100 }), "Invalid text accepted");
            string emoji = Char.ConvertFromUtf32(0x1F600), hundredEmoji = "";
            for (int index = 0; index < 100; index++) hundredEmoji += emoji;
            Check((bool)valid.Invoke(null, new object[] { hundredEmoji, 100 }), "Scalar count does not match Python title contract");
            Check(!(bool)valid.Invoke(null, new object[] { hundredEmoji + emoji, 100 }), "Overlong scalar title accepted");
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            threadOnly = Array.IndexOf(args, "--thread-only") >= 0;
            continueForeground = Array.IndexOf(args, "--continue-foreground") >= 0;
            if (args.Length > 2 && (args[2] == "--live" || args[2] == "--baseline")) return LiveMain(args[2] == "--baseline");
            PrivateFonts(assembly);
            RepeatMonitorLayout();
            Console.WriteLine("PASS: repeated FHD card layout across left/right screen coordinates and 4 DPIs.");
            RecoveryLayout(assembly);
            string output = Path.GetFullPath(args[1]); Directory.CreateDirectory(output);
            var exitType = assembly.GetType("WorkspaceExitDialog", true);
            using (var parent = Process.GetCurrentProcess())
                foreach (string theme in new[] { "light", "dark" })
                    foreach (int dpi in new[] { 96, 120, 144, 192 })
                        using (var dialog = (Form)Activator.CreateInstance(exitType, Private, null,
                            new object[] { true, theme, "", parent, dpi / 96f }, null))
                        {
                            ExitTypography(dialog, dpi / 96f);
                            if (!SystemInformation.HighContrast)
                            {
                                var note = dialog.Controls[3];
                                var expected = theme == "dark" ? Color.FromArgb(195, 202, 218) : Color.FromArgb(72, 80, 100);
                                Check(note.ForeColor.ToArgb() == expected.ToArgb(), "Low-contrast exit note");
                            }
                            GrayscaleText(dialog);
                            Render(dialog, Path.Combine(output, "tray-exit-" + theme + "-" + dpi + ".png"));
                            if (dpi == 96) ExitScaleChanges(dialog);
                        }
            Console.WriteLine("PASS: exit dialog labels without color fringes in light and dark at 4 DPIs.");
            foreach (string kind in new[] { "completed", "attention", "error" })
                using (var card = Card(kind))
                {
                    Check(!card.ShowInTaskbar && !card.TopMost && card.FormBorderStyle == FormBorderStyle.None, "Managed TopMost reintroduced activating Form paths");
                    Check((bool)cardType.GetProperty("ShowWithoutActivation", Private).GetValue(card, null), "Window would activate on show");
                    var parameters = (CreateParams)cardType.GetProperty("CreateParams", Private).GetValue(card, null);
                    Check((parameters.ExStyle & 0x08000088) == 0x08000088, "Missing native topmost/non-activation/toolwindow styles");
                    Check((parameters.ClassStyle & 0x00020000) == 0, "Legacy class shadow adds a second outline");
                    foreach (uint dpi in new uint[] { 96, 120, 144, 192 })
                    {
                        Arrange(card, new Rectangle(-1280, -160, 1280, 720), dpi);
                        CompactLayout(card, dpi);
                        GrayscaleText(card);
                        NativeFrame(card);
                        Render(card, Path.Combine(output, kind + "-" + dpi + ".png"));
                    }
                    Arrange(card, new Rectangle(100, 50, 320, 160), 192);
                }
            foreach (string suffix in new[] { "분기 1", "분기 2", "😀A\u0301" })
            {
                string name = "국내영업 출고 정산 검증 결과 및 거래처별 실적 확인 " + suffix;
                using (var preview = Card("completed", name))
                {
                    var title = (Label)cardType.GetField("titleLabel", Private).GetValue(preview);
                    foreach (uint dpi in new uint[] { 96, 120, 144, 192, 96 })
                    {
                        Arrange(preview, new Rectangle(0, 0, 1280, 720), dpi);
                        Check(title.AccessibleName == name && preview.AccessibleDescription.StartsWith(name, StringComparison.Ordinal),
                            "Truncation altered accessible task name");
                        Check(title.Text.StartsWith("국내영업", StringComparison.Ordinal) && title.Text.Contains("…")
                            && title.Text.EndsWith(suffix, StringComparison.Ordinal), "Long title lost its prefix or distinguishing suffix");
                        using (var graphics = Graphics.FromHwnd(IntPtr.Zero))
                        {
                            graphics.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
                            Check(graphics.MeasureString(title.Text, title.Font).Width <= title.Width, "Condensed title still overflows");
                        }
                        if (dpi == 144 && suffix.StartsWith("분기"))
                            Render(preview, Path.Combine(output, "branch-" + suffix.Substring(3) + "-144.png"));
                    }
                }
            }
            using (var preview = Card("attention", "분기 실적 보고서 정리"))
            {
                Arrange(preview, new Rectangle(0, 0, 1280, 720), 144);
                CompactLayout(preview, 144);
                Check(((Label)cardType.GetField("titleLabel", Private).GetValue(preview)).Text == "분기 실적 보고서 정리",
                    "Short title was unnecessarily truncated");
                Render(preview, Path.Combine(output, "attention-144-short.png"));
            }
            foreach (string summary in new[] { "", "검증 스크립트 실행 승인이 필요해요", new String('가', 99) + "…" })
                using (var preview = Card("attention", "분기 실적 보고서 정리", summary))
                {
                    var label = (Label)cardType.GetField("summaryLabel", Private).GetValue(preview);
                    Check(label.Text == (summary.Length > 0 ? summary : "승인 또는 답변 내용을 확인해 주세요"),
                        "Missing metadata must retain a safe action label");
                    foreach (uint dpi in new uint[] { 96, 120, 144, 192 })
                    {
                        Arrange(preview, new Rectangle(0, 0, 1280, 720), dpi);
                        CompactLayout(preview, dpi);
                        GrayscaleText(preview);
                        Render(preview, Path.Combine(output, (summary.Length == 0 ? "fallback" : summary.Length < 100 ? "approval" : "long-question") + "-" + dpi + ".png"));
                    }
                }
            foreach (string kind in new[] { "completed", "attention", "error" })
                using (var card = (Form)Activator.CreateInstance(cardType, Private, null, new object[] {
                    new String('b', 64), kind, "다크 모드 업무 알림", "작업을 확인해 주세요",
                    kind == "attention" ? "자료 범위를 선택해 주세요" : "", completed, true }, null))
                {
                    Check(card.BackColor == (SystemInformation.HighContrast ? SystemColors.Window : Color.FromArgb(37, 39, 53)),
                        "Initial dark card surface does not respect appearance/high contrast");
                    var change = cardType.GetMethod("SetAppearance", Private);
                    foreach (uint dpi in new uint[] { 96, 120, 144, 192 })
                    {
                        Arrange(card, new Rectangle(0, 0, 1280, 720), dpi);
                        CompactLayout(card, dpi); GrayscaleText(card);
                        var fonts = cardType.GetField("ownedFonts", Private).GetValue(card);
                        var timer = cardType.GetField("lifetime", Private).GetValue(card);
                        for (int index = 0; index < 20; index++)
                        { change.Invoke(card, new object[] { false }); change.Invoke(card, new object[] { true }); }
                        Check(Object.ReferenceEquals(fonts, cardType.GetField("ownedFonts", Private).GetValue(card))
                            && Object.ReferenceEquals(timer, cardType.GetField("lifetime", Private).GetValue(card)),
                            "Theme changes rebuilt fonts or lifetime timers");
                        Render(card, Path.Combine(output, "dark-" + kind + "-" + dpi + ".png"));
                    }
                    change.Invoke(card, new object[] { false });
                    Check(card.BackColor == (SystemInformation.HighContrast ? SystemColors.Window : Color.FromArgb(248, 249, 253)),
                        "Switching to light failed to restore the original card palette");
                }
            foreach (string backgroundState in new[] { "completed", "error", "cancelled" })
                foreach (bool dark in new[] { false, true })
                    using (var card = BackgroundCard(backgroundState, dark))
                    {
                        string expected = "백그라운드 작업 " + (backgroundState == "completed" ? "완료" : backgroundState == "error" ? "실패" : "중단");
                        var status = (Label)cardType.GetField("statusLabel", Private).GetValue(card);
                        var summary = (Label)cardType.GetField("summaryLabel", Private).GetValue(card);
                        var action = (Button)cardType.GetField("openButton", Private).GetValue(card);
                        Check(status.Text == expected && card.AccessibleName == expected + " 알림", "Background scope was lost from the card");
                        Check(summary.Text == "70페이지 문서 파싱" && summary.AccessibleName == summary.Text,
                            "Background task description was lost from the card");
                        Check(card.AccessibleDescription.Contains("백그라운드 작업 상태를 확인해 주세요")
                            && card.AccessibleDescription.Contains(summary.Text), "Background accessible description omitted status or task");
                        Check(action.AccessibleName == "백그라운드 작업의 업무 열기", "Background open action claims foreground completion");
                        Check(!card.ShowInTaskbar && !card.TopMost
                            && (bool)cardType.GetProperty("ShowWithoutActivation", Private).GetValue(card, null),
                            "Background card changed passive window behavior");
                        foreach (uint dpi in new uint[] { 96, 120, 144, 192 })
                        {
                            Arrange(card, new Rectangle(0, 0, 1280, 720), dpi);
                            CompactLayout(card, dpi); GrayscaleText(card);
                            using (var graphics = status.CreateGraphics())
                                Check(graphics.MeasureString(status.Text, status.Font).Width <= status.Width, "Background status is clipped");
                            Render(card, Path.Combine(output, (dark ? "dark-" : "light-") + "background-" + backgroundState + "-" + dpi + ".png"));
                        }
                    }
            using (var card = BackgroundCard("completed", false, ""))
            {
                Arrange(card, new Rectangle(0, 0, 1280, 720), 96);
                CompactLayout(card, 96);
            }
            foreach (string backgroundState in new[] { "", "completed", "error", "cancelled" })
            foreach (bool clickOpen in new[] { true, false })
            {
                opened = dismissed = 0;
                using (var card = backgroundState.Length == 0 ? Card("attention") : BackgroundCard(backgroundState))
                {
                    Arrange(card, new Rectangle(0, 0, 1280, 720), 96);
                    AccessibleObject selectedAction = null;
                    foreach (Control control in card.Controls)
                    {
                        if (!(control is Button)) continue;
                        var style = typeof(Control).GetMethod("GetStyle", Private);
                        Check(!(bool)style.Invoke(control, new object[] { ControlStyles.Selectable }), "Button can take focus");
                        Check((bool)style.Invoke(control, new object[] { ControlStyles.UserMouse }), "Button enters native focus path");
                        Check(control.AccessibilityObject.Role == AccessibleRole.PushButton, "Missing accessible button role");
                        bool isClose = control.AccessibleName == "알림 닫기";
                        if (isClose != clickOpen) selectedAction = control.AccessibilityObject;
                    }
                    Check(selectedAction != null, "Accessible action missing");
                    selectedAction.DoDefaultAction();
                    cardType.GetMethod("Finish", Private).Invoke(card, new object[] { !clickOpen });
                }
                Check(opened == (clickOpen ? 1 : 0) && dismissed == (clickOpen ? 0 : 1), "Callback was missing, duplicated or retargeted");
            }
            Collect();
            var ownProcess = Process.GetCurrentProcess();
            IntPtr process = ownProcess.Handle;
            int gdiBefore = GetGuiResources(process, 0), userBefore = GetGuiResources(process, 1);
            for (int index = 0; index < 64; index++)
                using (var card = index % 2 == 0 ? Card("completed") : BackgroundCard("completed"))
                {
                    Arrange(card, new Rectangle(0, 0, 1280, 720), 144);
                    card.CreateControl();
                    Arrange(card, new Rectangle(0, 0, 800, 600), 96);
                }
            Collect();
            int gdiAfter = GetGuiResources(process, 0), userAfter = GetGuiResources(process, 1);
            GC.KeepAlive(ownProcess); ownProcess.Dispose();
            Check(gdiBefore > 0 && userBefore > 0 && gdiAfter > 0 && userAfter > 0, "Native handle measurements unavailable");
            Check(gdiAfter <= gdiBefore + 8 && userAfter <= userBefore + 3, "Native handles grew across dispose cycles");
            Console.WriteLine("PASS: input validation; full Hangul private fonts (actual 500/600 weights and different rendered weight); 3 compact card kinds and request/fallback/long summaries x 4 DPIs; grayscale antialiased text without colored fringes; dark-gray bounded summary below title; negative/short work areas; uniform 10-DIP region without legacy shadow or native non-client frame; non-activation styles; accessible open/close exactly once; 64 dispose cycles.");
            Console.WriteLine("GDI {0}->{1}; USER {2}->{3}. Rendered cards: {4}", gdiBefore, gdiAfter, userBefore, userAfter, output);
            Console.WriteLine("PASS: initial dark cards; 3 dark card kinds x 4 DPIs; palette round-trip without timer/font recreation; high-contrast precedence.");
            Console.WriteLine("PASS: 3 background terminal states x light/dark x 4 DPIs; full status/description/accessibility; empty summary layout; original and background open/dismiss exactly once; mixed normal/background resource cycles.");
            Console.WriteLine("Available DWM assertions (of 12 HWND/DPI samples): NC={0}; corners={1}; border={2}.", nativeNcChecks, nativeCornerChecks, nativeBorderChecks);
            return 0;
        }
        catch (Exception error) { Console.Error.WriteLine(error); return 1; }
    }
}
