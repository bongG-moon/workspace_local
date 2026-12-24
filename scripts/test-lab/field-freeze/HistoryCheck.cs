using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using Microsoft.Win32;
using Row = System.Collections.Generic.Dictionary<string, object>;

// Read only fixed fields from local_app/ui_health.py. No titles, paths, user input,
// launch IDs, URLs or arbitrary diagnostic strings belong in the exported report.
internal static class HistoryCheck
{
    static readonly CultureInfo Inv = CultureInfo.InvariantCulture;
    static readonly DateTime Epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
    static readonly HashSet<string> Words = new HashSet<string>((
        "native app stream conversation-nav message-targets message-search bookmark-picker bookmark-references attachments drafts " +
        "attachment-storage archived-tasks workflow composer inline-controls input-keys chat-shortcuts attention desktop session-import " +
        "session-groups capabilities productivity palette layout rich-content execution-view tool-activity progress-view path-picker " +
        "startup-health upgrade-handoff app-updates release-history row-drafts result-explorer document startup module resource error " +
        "recovery pending ready failed restored loaded hidden activated close_requested external_link_failed manual_link_failed " +
        "process_failed navigation_failed api_proxy_failed exited resource-load resource-error runtime-error unhandled-rejection " +
        "missing-global missing-handler bootstrap-failed timeout storage-unavailable reload-requested restore-failed " +
        "host_startup runtime_discovery environment_creation control_creation controller_creation view_configuration navigation").Split(' '));

    static string Match(object value, string pattern)
    {
        return Regex.Match(Convert.ToString(value, Inv) ?? "", @"\A" + pattern, RegexOptions.CultureInvariant).Value;
    }

    static string Field(Row r, string key)
    {
        object value;
        if (!r.TryGetValue(key, out value)) return "";
        if (key == "hostPid" || key == "code") return Match(value, @"[1-9][0-9]{0,9}\z");
        if (key == "version" || key == "runtime") return Match(value, @"[0-9]{1,8}(?:\.[0-9]{1,8}){2,3}(?= |\z)");
        if (key == "hresultHex") return Match(value, @"0x[0-9A-Fa-f]{8}\z");
        var word = value as string;
        return Words.Contains(word) ? word : "";
    }

    static string Time(Row r, string format)
    {
        double seconds;
        if (!r.ContainsKey("at") || !double.TryParse(Convert.ToString(r["at"], Inv), NumberStyles.Float, Inv, out seconds)
            || !(seconds >= 0 && seconds < 32503680000d)) return "?";
        return Epoch.AddSeconds(Math.Floor(seconds)).ToLocalTime().ToString(format, Inv);
    }

    static FileStream Open(string root, string relative, int limit)
    {
        if (String.IsNullOrEmpty(root) || !Regex.IsMatch(root, @"\A[A-Za-z]:\\")
            || new DriveInfo(root.Substring(0, 3)).DriveType != DriveType.Fixed) throw new IOException();
        string full = Path.GetFullPath(Path.Combine(root, relative));
        string path = full.Substring(0, 3);
        foreach (string part in full.Substring(3).Split('\\'))
        {
            path = Path.Combine(path, part);
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) throw new IOException();
        }
        var file = File.Open(path, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete);
        if (file.Length <= limit) return file;
        file.Dispose();
        throw new IOException();
    }

    static Row Json(string state, string file, int limit)
    {
        using (var stream = Open(state, file, limit))
        using (var reader = new StreamReader(stream, Encoding.UTF8))
            return new JavaScriptSerializer { MaxJsonLength = limit, RecursionLimit = 12 }.Deserialize<Row>(reader.ReadToEnd());
    }

    static void SystemInfo(StringBuilder output)
    {
        using (var machine = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine,
            Environment.Is64BitOperatingSystem ? RegistryView.Registry64 : RegistryView.Registry32))
        using (var os = machine.OpenSubKey(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion"))
        {
            output.AppendFormat("Windows {0}비트 | {1} {2} | 빌드 {3}.{4}", Environment.Is64BitOperatingSystem ? 64 : 32,
                Match(os.GetValue("EditionID"), @"[A-Za-z0-9]{1,40}\z"),
                Match(os.GetValue("DisplayVersion"), @"[0-9]{2}(?:H[12]|[0-9]{2})\z"),
                Match(os.GetValue("CurrentBuildNumber"), @"[0-9]{1,8}\z"), Match(os.GetValue("UBR"), @"[0-9]{1,8}\z"));
            using (var framework = machine.OpenSubKey(@"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full"))
                if (framework != null) output.Append(" | .NET Framework Release " + Match(framework.GetValue("Release"), @"[0-9]{1,8}\z"));
            output.AppendLine();
        }
    }

    static string Prefix(string root, string relative)
    {
        try
        {
            using (var input = Open(root, relative, 16 * 1024 * 1024))
            using (var sha = SHA256.Create())
                return BitConverter.ToString(sha.ComputeHash(input), 0, 6).Replace("-", "");
        }
        catch { return "?"; }
    }

    static void Files(StringBuilder output, string root)
    {
        if (String.IsNullOrEmpty(root)) { output.AppendLine("실행 위치 미확인으로 파일 대조 생략"); return; }
        output.AppendLine("창 파일 SHA256 앞 12자 " + Prefix(root, @"desktop\Workspace.Desktop.exe"));
        var differences = new List<string>();
        foreach (var pair in Reference.Files)
        {
            string actual = Prefix(root, pair.Key);
            if (actual != pair.Value) differences.Add(Path.GetFileName(pair.Key) + "=" + actual);
        }
        output.AppendFormat("0.23.56 기준 " + Reference.Build + " | 주요 파일 {0}/{1} 일치", Reference.Files.Count - differences.Count, Reference.Files.Count);
        if (differences.Count > 0) output.Append(" | 차이 또는 미확인(?) " + String.Join(" ", differences));
        output.AppendLine();
    }

    static void History(StringBuilder output, string state)
    {
        var all = Json(state, "ui-diagnostics.json", 256 * 1024)["events"] as System.Collections.IList;
        if (all == null) throw new InvalidDataException();
        var rows = all.Cast<object>().Skip(Math.Max(0, all.Count - 240)).OfType<Row>().ToList();
        var native = rows.Where(r => Field(r, "module") == "native").ToList();
        var starts = native.Where(r => Field(r, "event") == "ready").ToList();
        output.AppendFormat("최근 기록 {0}건 | 창 준비 {1}회 | 재활성화 {2}회 | process_failed {3}건 | PC 현지 시각",
            rows.Count, starts.Count, native.Count(r => Field(r, "event") == "activated"),
            native.Count(r => Field(r, "event") == "process_failed")).AppendLine();
        var last = starts.LastOrDefault();
        if (last != null)
        {
            string id = Field(last, "hostPid");
            bool activated = id.Length > 0 && last.ContainsKey("launchId") &&
                Match(last["launchId"], @"[a-f0-9]{32}\z").Length == 32 &&
                native.Skip(native.IndexOf(last) + 1).Any(r => Field(r, "event") == "activated" &&
                    Field(r, "hostPid") == id && r.ContainsKey("launchId") && Object.Equals(last["launchId"], r["launchId"]));
            output.AppendLine("마지막 준비 창 PID " + id + (activated ? " | 같은 실행의 창을 다시 활성화한 기록 있음" : ""));
        }
        var runs = starts.Select(r => new { Day = Time(r, "yyyy-MM-dd"), App = Field(r, "version"), Runtime = Field(r, "runtime") }).ToList();
        var versions = runs.Where(v => v.Runtime != "").Select(v => v.Runtime).Distinct().ToArray();
        if (versions.Length > 1) output.AppendLine("기록된 WebView2 버전이 실행별로 다릅니다.");
        if (runs.Where(v => v.Day != "?").Select(v => v.Day).Distinct().Count() < 2) output.AppendLine("날짜 간 비교 기록 부족");
        var groups = runs.GroupBy(v => v).ToList();
        foreach (var day in groups.Skip(Math.Max(0, groups.Count - 14)))
            output.AppendFormat("{0} | 앱 {1} | WebView2 {2} | 준비 {3}회", day.Key.Day, day.Key.App,
                day.Key.Runtime == "" ? "?" : day.Key.Runtime, day.Count()).AppendLine();
        var recent = rows.Where(r => Field(r, "module") == "native" || Field(r, "event") == "startup" || Field(r, "status") == "failed").ToList();
        if (recent.Count > 0) output.AppendLine("최근 주요 기록 (최대 24건)");
        string[] keys = { "module", "event", "status", "reason", "stage", "hresultHex", "code" };
        foreach (var r in recent.Skip(Math.Max(0, recent.Count - 24)))
            output.AppendFormat("{0} | PID {1} | {2}", Time(r, "MM-dd HH:mm:ss"), Field(r, "hostPid"),
                String.Join(" ", keys.Select(k => Field(r, k)).Where(v => v != ""))).AppendLine();
    }

    internal static string Inspect(string state, string root)
    {
        var output = new StringBuilder();
        try { SystemInfo(output); } catch { output.AppendLine("Windows 빌드 정보 미확인"); }
        string preference;
        try
        {
            var pref = Json(state, "input-compatibility.json", 1024);
            preference = pref.Count == 1 && pref.Item("enabled") is bool ?
                (pref.Is("enabled",true) ? "ON" : "OFF (이전 설정)") :
                pref.Count == 2 && pref.Is("enabled",false) && pref.Text("mode") == "off" ? "OFF (사용 안 함)" : "미확인";
        }
        catch (FileNotFoundException) { preference = "없음 (기본 ON)"; }
        catch { preference = "미확인"; }
        output.AppendLine("클릭 호환성 저장값 " + preference + " | 실행 중 적용값과 다를 수 있음");
        Files(output, root);
        try { History(output, state); } catch { output.AppendLine("앱 시작 기록 미확인"); }
        return output.ToString().TrimEnd();
    }
}
