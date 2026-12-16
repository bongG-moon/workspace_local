using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

// Read-only Win32 probes. Never activate a window, attach input queues or request window text.
internal static class WindowCheck
{
    private delegate bool Visitor(IntPtr hwnd, IntPtr unused);
    [StructLayout(LayoutKind.Sequential)]
    private struct Rect { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)]
    private struct GuiInfo
    {
        public int Size, Flags;
        public IntPtr Active, Focus, Capture, Menu, Move, Caret;
        public Rect CaretPosition;
    }
    [DllImport("user32.dll")] private static extern bool EnumWindows(Visitor visit, IntPtr arg);
    [DllImport("user32.dll")] private static extern bool EnumChildWindows(IntPtr root, Visitor visit, IntPtr arg);
    [DllImport("user32.dll")] private static extern int GetWindowThreadProcessId(IntPtr hwnd, out int pid);
    [DllImport("user32.dll")] private static extern IntPtr GetWindow(IntPtr hwnd, int command);
    [DllImport("user32.dll")] private static extern int GetWindowLong(IntPtr hwnd, int index);
    [DllImport("user32.dll")] private static extern bool GetWindowRect(IntPtr hwnd, out Rect rect);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern int GetClassName(IntPtr hwnd, StringBuilder name, int count);
    [DllImport("user32.dll")] private static extern bool IsChild(IntPtr parent, IntPtr child);
    [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] private static extern bool IsWindowEnabled(IntPtr hwnd);
    [DllImport("user32.dll")] private static extern bool IsIconic(IntPtr hwnd);
    [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] private static extern int GetDpiForWindow(IntPtr hwnd);
    [DllImport("user32.dll")] private static extern bool GetGUIThreadInfo(int tid, ref GuiInfo info);
    [DllImport("user32.dll")] private static extern short GetAsyncKeyState(int key);
    [DllImport("kernel32.dll")] private static extern void SetLastError(uint code);
    [DllImport("user32.dll", SetLastError = true)]
    private static extern IntPtr SendMessageTimeout(IntPtr hwnd, uint message, IntPtr wParam,
        IntPtr lParam, uint flags, uint milliseconds, out IntPtr result);

    private static string ClassName(IntPtr hwnd)
    {
        var name = new StringBuilder(128);
        GetClassName(hwnd, name, name.Capacity);
        return name.ToString();
    }

    internal static IntPtr FindMain(int hostPid)
    {
        if (hostPid <= 0) return IntPtr.Zero;
        try
        {
            using (var host = Process.GetProcessById(hostPid))
            using (var self = Process.GetCurrentProcess())
            {
                if (!String.Equals(host.ProcessName, "Workspace.Desktop", StringComparison.OrdinalIgnoreCase)
                    || host.SessionId != self.SessionId) return IntPtr.Zero;
                IntPtr main = IntPtr.Zero;
                long largest = -1;
                EnumWindows(delegate(IntPtr hwnd, IntPtr unused) {
                    int owner;
                    Rect rect;
                    // Don't substitute a tray card or exit dialog for the hidden main form.
                    if (GetWindowThreadProcessId(hwnd, out owner) == 0 || owner != hostPid
                        || GetWindow(hwnd, 4) != IntPtr.Zero || (GetWindowLong(hwnd, -16) & 0x40000) == 0
                        || !ClassName(hwnd).StartsWith("WindowsForms10.", StringComparison.Ordinal)
                        || !GetWindowRect(hwnd, out rect)) return true;
                    long area = (long)(rect.Right - rect.Left) * (rect.Bottom - rect.Top);
                    if (area > largest) { largest = area; main = hwnd; }
                    return true;
                }, IntPtr.Zero);
                return host.HasExited ? IntPtr.Zero : main;
            }
        }
        catch { return IntPtr.Zero; }
    }

    private sealed class Target
    {
        public IntPtr Hwnd;
        public int Pid, Tid, Priority;
        public string Role;
    }

    private static string Describe(IntPtr main, IntPtr hwnd)
    {
        if (hwnd == IntPtr.Zero) return "없음";
        if (hwnd == main || IsChild(main, hwnd)) return "0x" + hwnd.ToInt64().ToString("X");
        return "기본 창 외부";
    }

    private static void CollectInputWindow(List<Target> actual, IntPtr main, IntPtr hwnd, bool capture)
    {
        if (hwnd == IntPtr.Zero || (hwnd != main && !IsChild(main, hwnd))) return;
        int pid;
        int tid = GetWindowThreadProcessId(hwnd, out pid);
        if (tid == 0 || pid == 0) return;
        int mask = capture ? 1 : 2;
        var found = actual.Find(t=>t.Hwnd==hwnd && t.Pid==pid && t.Tid==tid);
        if (found != null) { found.Priority |= mask; return; }
        // Report only fixed categories, never arbitrary class names or window text.
        string name = ClassName(hwnd);
        string role = hwnd == main ? "기본 창" : name == "Chrome_RenderWidgetHostHWND" ? "WebView2 화면 창" :
            name.StartsWith("Chrome_WidgetWin_", StringComparison.Ordinal) ? "WebView2 하위 창" :
            name.StartsWith("WindowsForms10.", StringComparison.Ordinal) ? "WinForms 하위 창" : "기타 하위 창";
        actual.Add(new Target { Hwnd=hwnd, Pid=pid, Tid=tid, Role=role, Priority=mask });
    }

    private static string Sample(Target target, IntPtr main, Stopwatch budget, List<Target> actual)
    {
        int pid;
        if (GetWindowThreadProcessId(target.Hwnd, out pid) != target.Tid || pid != target.Pid
            || (target.Hwnd != main && !IsChild(main, target.Hwnd))) return "창 변경 또는 종료";
        var info = new GuiInfo { Size = Marshal.SizeOf(typeof(GuiInfo)) };
        string input = "포커스와 캡처 미확인";
        if (GetGUIThreadInfo(target.Tid, ref info)) {
            input = "포커스 " + Describe(main, info.Focus) + " / 캡처 " + Describe(main, info.Capture);
            if (actual != null) {
                CollectInputWindow(actual,main,info.Capture,true);
                CollectInputWindow(actual,main,info.Focus,false);
            }
        }
        string state = (IsWindowVisible(target.Hwnd) ? "표시" : "숨김")
            + (IsWindowEnabled(target.Hwnd) ? " / 활성 가능" : " / 입력 비활성");
        if (budget.ElapsedMilliseconds >= 3500) return "시간 한도 도달 | " + input;
        if (GetWindowThreadProcessId(target.Hwnd, out pid) != target.Tid || pid != target.Pid
            || (target.Hwnd != main && !IsChild(main,target.Hwnd))) return "창 변경 또는 종료";
        IntPtr ignored;
        var elapsed = Stopwatch.StartNew();
        // WM_NULL, SMTO_BLOCK | SMTO_ABORTIFHUNG | SMTO_ERRORONEXIT.
        SetLastError(0); // SendMessageTimeout may fail without setting a new error.
        bool ok = SendMessageTimeout(target.Hwnd, 0, IntPtr.Zero, IntPtr.Zero, 0x23, 300, out ignored) != IntPtr.Zero;
        int code = Marshal.GetLastWin32Error();
        string result = ok ? "응답" : code == 5 ? "접근 제한" : "응답 미확인";
        return result + " " + elapsed.ElapsedMilliseconds + "ms | " + state + " | " + input;
    }

    internal static string Inspect(int hostPid)
    {
        var budget = Stopwatch.StartNew();
        IntPtr main = FindMain(hostPid);
        int pid;
        int tid = GetWindowThreadProcessId(main, out pid);
        if (main == IntPtr.Zero || tid == 0 || pid != hostPid) return "AX 기본 창 식별 불가. 창 응답 점검을 생략했습니다.";
        var targets = new List<Target> { new Target { Hwnd = main, Pid = pid, Tid = tid, Role = "기본 창" } };
        int children = 0;
        EnumChildWindows(main, delegate(IntPtr hwnd, IntPtr unused) {
            string name = ClassName(hwnd);
            bool render = name == "Chrome_RenderWidgetHostHWND";
            if (!render && !name.StartsWith("Chrome_WidgetWin_", StringComparison.Ordinal)) return true;
            int childPid;
            int childTid = GetWindowThreadProcessId(hwnd, out childPid);
            if (childTid == 0) return true;
            children++;
            int priority = (IsWindowVisible(hwnd) ? 2 : 0) + (render ? 1 : 0);
            int found = targets.FindIndex(1, t => t.Tid == childTid);
            if ((found < 0 && targets.Count >= 4) || (found >= 0 && targets[found].Priority >= priority)) return true;
            var child = new Target { Hwnd = hwnd, Pid = childPid, Tid = childTid, Priority = priority,
                Role = render ? "WebView2 화면 창" : "WebView2 하위 창" };
            if (found < 0) targets.Add(child); else targets[found] = child;
            return true;
        }, IntPtr.Zero);
        var report = new StringBuilder();
        report.Append("기본 창 최소화 ").Append(IsIconic(main) ? "예" : "아니요");
        try { int dpi = GetDpiForWindow(main); if (dpi > 0) report.Append(" | DPI ").Append(dpi); }
        catch (EntryPointNotFoundException) { }
        report.AppendLine(" | WebView2 창 " + children + "개 중 대표 " + (targets.Count - 1) + "개");
        for (int sample = 1; sample <= 2; sample++)
        {
            if (sample == 2 && budget.ElapsedMilliseconds < 3000) Thread.Sleep(450);
            bool left=GetAsyncKeyState(1)<0, right=GetAsyncKeyState(2)<0, middle=GetAsyncKeyState(4)<0;
            report.AppendLine("관측 " + sample + " | AX 기본 창 전면 " + (main==GetForegroundWindow() ? "예" : "아니요")
                + " | 마우스 왼쪽 " + (left?"누름":"미감지") + " / 오른쪽 " + (right?"누름":"미감지") + " / 가운데 " + (middle?"누름":"미감지"));
            var actual = new List<Target>();
            foreach (var t in targets)
                report.AppendLine("  " + t.Role + " 0x" + t.Hwnd.ToInt64().ToString("X") + " PID " + t.Pid
                    + " TID " + t.Tid + " | " + Sample(t, main, budget,actual));
            foreach (var t in actual) {
                string label = t.Priority==3 ? "캡처 및 포커스" : t.Priority==1 ? "캡처" : "포커스";
                report.AppendLine("  실제 " + label + " | "+t.Role+" 0x"+t.Hwnd.ToInt64().ToString("X")+" PID "+t.Pid+
                    " TID "+t.Tid+" | "+Sample(t,main,budget,null));
            }
            if(!left && !right && !middle && actual.Exists(t=>(t.Priority & 1)!=0))
                report.AppendLine("  버튼 누름 미감지 시 앱 내부 마우스 캡처 관측. 이 관측만으로 입력 고착을 확정하지 않습니다.");
        }
        report.Append("Windows 메시지 응답만 확인했습니다. 화면 입력 처리 여부는 별도 확인이 필요합니다.");
        return report.ToString();
    }
}
