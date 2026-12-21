using System;
using System.Diagnostics;
using System.IO;
using System.Text.RegularExpressions;
using System.Threading;
using Row = System.Collections.Generic.Dictionary<string,object>;

// The report never retains server credentials or reads a production bootstrap.
// Bind the optional recovery to the one live, non-demo window observed before
// the trials. A reopened or recycled PID must be diagnosed again.
internal sealed class Recovery
{
    private readonly string state, launch;
    private readonly int serverPid, hostPid;
    private readonly DateTime serverStart, hostStart;
    private readonly long hwnd;
    private int used;
    internal bool SaveFailed {get; private set;}

    private Recovery(LocalApp app, Row ready, Process host) {
        state=app.State;
        serverPid=app.Server.Id;
        serverStart=app.Server.StartTime.ToUniversalTime();
        launch=ready.Text("launchId");
        hostPid=host.Id;
        hostStart=host.StartTime.ToUniversalTime();
        hwnd=Convert.ToInt64(ready.Item("hwnd"));
    }

    internal static bool SameLaunch(Row ready,Row live,string launch,int serverPid,int hostPid,long hwnd) {
        return Regex.IsMatch(launch,@"\A[a-f0-9]{32}\z") && hostPid>0 && serverPid>0 && hwnd>0 &&
            ready.Text("version")=="0.23.55" && ready.Text("launchId")==launch &&
            ready.Number("serverPid")==serverPid && ready.Number("hostPid")==hostPid &&
            (ready.Item("hwnd") is int || ready.Item("hwnd") is long) && Convert.ToInt64(ready.Item("hwnd"))==hwnd &&
            live.Text("application")=="company-workspace" && live.Text("workspaceVersion")=="0.23.55" &&
            live.Is("demo",false) && live.Text("launchId")==launch && live.Number("hostPid")==hostPid;
    }
    internal static Recovery Observe(LocalApp app,Row ready) {
        if(ready.Text("version")!="0.23.55" || !app.Routing.Is("available",true))return null;
        using(var host=Process.GetProcessById(ready.Number("hostPid"))){
            var target=new Recovery(app,ready,host);
            return target.Matches(app) ? target : null;
        }
    }
    internal bool Matches(LocalApp app) {
        if(app.State!=state || !app.Routing.Is("available",true) || app.Server.Id!=serverPid ||
            app.Server.StartTime.ToUniversalTime()!=serverStart || app.Server.HasExited)return false;
        var live=app.RecoveryIdentity();
        var ready=app.Ready();
        if(!SameLaunch(ready,live,launch,serverPid,hostPid,hwnd))return false;
        using(var host=Process.GetProcessById(hostPid)){
            return host.StartTime.ToUniversalTime()==hostStart && Data.HostRoot(host,ready)!=null &&
                WindowCheck.FindMain(hostPid).ToInt64()==hwnd && !host.HasExited;
        }
    }
    internal static bool Applied(Row response) {
        if(!response.Is("ok",true) || !(response.Item("applied") is bool))throw new InvalidDataException();
        return response.Is("applied",true);
    }
    internal bool Run() {
        if(Interlocked.Exchange(ref used,1)!=0)throw new InvalidOperationException();
        using(var app=new LocalApp(state,null)){
            var reply=app.Recover(this);
            bool applied=Applied(reply);
            SaveFailed=reply.Is("saved",false);
            return applied;
        }
    }
}
