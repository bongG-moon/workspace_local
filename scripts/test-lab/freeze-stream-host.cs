// Observation-only wrapper: original DesktopProgram.Main and DesktopWindow unchanged.
using System;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.WinForms;

internal static class FreezeStreamHost
{
    static readonly string Output = AppDomain.CurrentDomain.BaseDirectory;
    static WebView2 view;
    static Timer timer;
    static bool attaching, polling;
    static long rows;
    [STAThread] static int Main()
    {
        Application.Idle += Attach;
        return (int)typeof(DesktopProgram).GetMethod("Main",BindingFlags.Static|BindingFlags.NonPublic).Invoke(null,null);
    }
    static async void Attach(object sender, EventArgs args)
    {
        if (attaching || view != null) return;
        foreach (Form form in Application.OpenForms)
        {
            if (!(form is DesktopWindow)) continue;
            var candidate = typeof(DesktopWindow).GetField("view",BindingFlags.Instance|BindingFlags.NonPublic).GetValue(form) as WebView2;
            if (candidate == null || candidate.CoreWebView2 == null) return;
            attaching = true;
            try
            {
                view = candidate;
                string script = File.ReadAllText(Path.Combine(Output,"freeze-stream-observer.js"),Encoding.UTF8);
                await view.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync(script);
                await view.CoreWebView2.ExecuteScriptAsync(script);
                form.Text = "AX Workspace · 드래그 검증 (합성 응답)";
                timer = new Timer { Interval = 500 };
                timer.Tick += Poll;
                timer.Start();
                Application.Idle -= Attach;
            }
            catch(Exception error){File.WriteAllText(Path.Combine(Output,"observer-error.txt"),error.GetType().Name);}
            finally{attaching=false;}
            return;
        }
    }
    static async void Poll(object sender, EventArgs args)
    {
        if(polling || view==null || view.IsDisposed)return;
        polling=true;
        try
        {
            string row=await view.CoreWebView2.ExecuteScriptAsync("window.AXFreezeStreamAudit?.take() || null");
            if(row=="null")return;
            await Task.Run(()=>{
                File.WriteAllText(Path.Combine(Output,"web-latest.json"),row,Encoding.UTF8);
                if(rows++<2400)File.AppendAllText(Path.Combine(Output,"web-events.ndjson"),row+"\n",Encoding.UTF8);
            });
        }
        catch(Exception error){File.WriteAllText(Path.Combine(Output,"observer-error.txt"),error.GetType().Name);}
        finally{polling=false;}
    }
}
