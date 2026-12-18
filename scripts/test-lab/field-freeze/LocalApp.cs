using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using Row = System.Collections.Generic.Dictionary<string,object>;

// Never copy JSON, paths, exceptions, or the local endpoint token into the report.
internal static class Data
{
    internal static object Item(this Row row,string key) {
        object value;
        return row != null && row.TryGetValue(key, out value) ? value : null;
    }
    internal static string Text(this Row r,string k) { return r.Item(k) as string ?? ""; }
    internal static Row Object(this Row r,string k) { return r.Item(k) as Row; }
    internal static bool Is(this Row r,string k,bool v) { return object.Equals(r.Item(k),v);}
    internal static int Number(this Row r,string k) { return r.Item(k) is int ? (int)r[k] : 0; }
    internal static string Version(this Row r,string k) {
        string v=Regex.Match(r.Text(k),@"\A[0-9]{1,7}(?:\.[0-9]{1,7}){2,3}(?= |\z)").Value;
        return v.Length==0 ? "미확인" : v;
    }
    internal static string Flag(this Row r,string key) { return r.Is(key,true)?"ON":r.Is(key,false)?"OFF":"미확인"; }
    internal static Row Read(Stream stream,int max) {
        using (var ms=new MemoryStream()) {
            var buffer=new byte[8192];
            int n;
            while((n=stream.Read(buffer,0,buffer.Length))>0) {
                if (ms.Length+n>max) throw new InvalidDataException();
                ms.Write(buffer,0,n);
            }
            return new JavaScriptSerializer{MaxJsonLength=max,RecursionLimit=60}.Deserialize<Row>(
                Encoding.UTF8.GetString(ms.GetBuffer(),0,(int)ms.Length).TrimStart('\uFEFF'));
        }
    }
    internal static Row ReadFile(string file,int limit) {
        if ((File.GetAttributes(file)&FileAttributes.ReparsePoint)!=0) throw new IOException();
        using(var stream=File.Open(file,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete))
            return Read(stream,limit);
    }
    internal static Row Ready(string state,int pid,string launch) {
        var events=ReadFile(Path.Combine(state,"ui-diagnostics.json"),262144).Item("events") as System.Collections.IEnumerable;
        if(events==null) return null;
        return events.OfType<Row>().LastOrDefault(r=>r.Text("event")=="ready" && r.Text("module")=="native"
            && (pid==0 || r.Number("serverPid")==pid) && (launch==null || r.Text("launchId")==launch));
    }
    internal static DateTime At(Row row) {
        return new DateTime(1970,1,1,0,0,0,DateTimeKind.Utc).AddSeconds(Convert.ToDouble(row.Item("at"),CultureInfo.InvariantCulture));
    }
    internal static string HostRoot(Process p,Row row) {
        if (p.Id!=row.Number("hostPid") || p.HasExited || p.StartTime.ToUniversalTime()>At(row).AddSeconds(3)
            || p.SessionId!=LocalApp.Session || !String.Equals(p.ProcessName,"Workspace.Desktop",StringComparison.OrdinalIgnoreCase)) return null;
        var exe=new FileInfo(p.MainModule.FileName);
        if(!exe.FullName.EndsWith(@"\desktop\Workspace.Desktop.exe",StringComparison.OrdinalIgnoreCase))return null;
        return exe.Directory.Parent.FullName;
    }
}

internal sealed class LocalApp : IDisposable
{
    internal static readonly int Session=Process.GetCurrentProcess().SessionId;
    [DllImport("iphlpapi.dll")]
    static extern uint GetExtendedTcpTable(IntPtr table,ref int size,bool sort,int family,int type,int reserved);
    // MIB_TCPTABLE_OWNER_PID, IPv4 listener only. Check ownership before any local GET or POST.
    static bool OwnsPort(int port,int pid) {
        int bytes=0;
        GetExtendedTcpTable(IntPtr.Zero,ref bytes,false,2,3,0);
        if(bytes<4 || bytes>4*1024*1024) return false;
        IntPtr ptr=Marshal.AllocHGlobal(bytes);
        try {
            if(GetExtendedTcpTable(ptr,ref bytes,false,2,3,0)!=0)return false;
            int count=Marshal.ReadInt32(ptr);
            if(count<1 || count>(bytes-4)/24)return false;
            for(int i=0;i<count;i++){
                int offset=4+i*24;
                if (Marshal.ReadInt32(ptr,offset+4)==0x0100007f && Marshal.ReadByte(ptr,offset+8)*256+Marshal.ReadByte(ptr,offset+9)==port)
                    return Marshal.ReadInt32(ptr,offset+20)==pid;
            }
            return false;
        } finally {Marshal.FreeHGlobal(ptr);}
    }

    readonly string record,token;
    readonly int port;
    internal readonly Process Server;
    internal readonly string State;
    readonly bool demo;
    string demoLaunch;
    internal LocalApp(string state, DateTime? trialStart) {
        State=state;
        demo=trialStart.HasValue;
        record=Path.Combine(state,"runtime.json");
        Row r=Data.ReadFile(record,4096);
        port=r.Number("port");
        var match=Regex.Match(r.Text("url"),@"\Ahttp://127\.0\.0\.1:"+port+@"/#token=([A-Za-z0-9_-]{32,128})\z");
        if(port<1024 || port>65535 || !match.Success || r.Number("pid")<1)throw new InvalidDataException();
        token=match.Groups[1].Value;
        Server=Process.GetProcessById(r.Number("pid"));
        try {
            if(Server.SessionId!=Session || !Regex.IsMatch(Server.ProcessName,@"\Apythonw?\z",RegexOptions.IgnoreCase)
                || (demo && Server.StartTime.ToUniversalTime()<trialStart.Value.AddSeconds(-1))
                || File.GetLastWriteTimeUtc(record)<Server.StartTime.ToUniversalTime().AddSeconds(-2))throw new InvalidDataException();
            if(demo){
                var b=Request("bootstrap");
                var window=b.Object("window");
                if(!b.Is("demo",true) || b.Text("application")!="company-workspace" || b.Text("workspaceVersion")!="0.23.54"
                    || window.Text("mode")!="desktop" || !Regex.IsMatch(window.Text("launchId"),"^[0-9a-f]{32}$"))
                    throw new InvalidDataException();
                demoLaunch=window.Text("launchId");
                DemoRole=b.Text("executionMode")=="administrator"?"관리자 권한":
                    b.Text("executionMode")=="normal"?"일반 권한":"실행 권한 미확인";
                DemoBuild=Regex.Match(b.Text("buildIdentity"),@"\A[a-f0-9]{12}").Value;
                Routing=b.Object("inputCompatibility");
            } else {
                Routing=Request("input-compatibility");
            }
        } catch {Server.Dispose(); throw;}
    }
    internal readonly string DemoBuild,DemoRole;
    internal readonly Row Routing;
    internal Row Ready() {return Data.Ready(State,Server.Id,demoLaunch);}
    internal string Description() {
        var env=Routing.Object("environment");
        return (demo?"체험 "+DemoRole+" | ":"")+"서버 PID "+Server.Id+" | 호환성 요청 "+Routing.Flag("requested")+" / 적용 "+
            (Routing.Is("available",true)?Routing.Flag("applied"):"미확인")+" | WebView2 "+env.Version("runtimeVersion")+
            " | SDK "+env.Version("sdkAssemblyVersion");
    }
    internal bool Verified(bool on) {
        return demo && DemoBuild==Reference.Build && Routing.Is("available",true) && Routing.Is("override",on) && Routing.Is("requested",on) && Routing.Is("applied",on);
    }
    internal bool StopDemo() {
        if(!demo || String.IsNullOrEmpty(demoLaunch))return false;
        try {
            if(!Server.HasExited) {
                var b=Request("bootstrap");
                if(!b.Is("demo",true) || b.Text("application")!="company-workspace" || b.Object("window").Text("launchId")!=demoLaunch)return false;
                Request("quit");
            }
        } catch {}
        return Server.WaitForExit(10000) && !File.Exists(record);
    }
    internal Row RecoveryIdentity() {
        if(demo)throw new InvalidOperationException();
        return Request("recover-input");
    }
    internal Row Recover(Recovery target) {
        // Only the explicit post-report user action can enter this path.
        if(demo || target==null || !target.Matches(this))throw new InvalidOperationException();
        return Request("recover-input",true);
    }
    Row Request(string action,bool recover=false) {
        if ((recover && (demo || action!="recover-input")) ||
            (demo ? (action!="bootstrap" && !(action=="quit" && demoLaunch!=null)) :
            (action!="input-compatibility" && action!="recover-input")))
            throw new InvalidOperationException();
        Row r=Data.ReadFile(record,4096);
        string origin="http://127.0.0.1:"+port;
        if(Server.HasExited || r.Number("pid")!=Server.Id || r.Text("url")!=origin+"/#token="+token
            || !OwnsPort(port,Server.Id) || Server.HasExited)throw new InvalidDataException();
        var req=(HttpWebRequest)WebRequest.Create(origin+"/api/"+action);
        req.Proxy=null;req.AllowAutoRedirect=false;req.KeepAlive=false;
        req.Timeout=req.ReadWriteTimeout=recover ? 45000 : action=="quit" ? 8000 : 3200;
        req.Headers[HttpRequestHeader.Authorization]="Bearer "+token;
        if(action=="quit" || recover){
            req.Method="POST";req.ContentType="application/json";req.ContentLength=2;
            using(var s=req.GetRequestStream())s.Write(new byte[]{123,125},0,2);
        }
        using(var response=req.GetResponse())
        using(var stream=response.GetResponseStream())return Data.Read(stream,demo?4194304:32768);
    }
    public void Dispose(){Server.Dispose();}
}
