// Compiled only into the isolated diagnostic stage, never the production host.
internal sealed class ClickTraceSession : System.Windows.Forms.NativeWindow, System.IDisposable
{
    [System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Sequential)]
    internal struct Row {
        public long qpc, costTicks; public ulong hwnd, foreground, focus, capture;
        public uint pid, tid, layer, message, messageTime, flags; public int x, y, leftDown; public uint mouseActivateResult;
        // Computed properties add no fields to the native 88-byte layout.
        public string keyBoundaryName { get {
            if ((flags & 0x40000000u) == 0 || (message != 0x0100 && message != 0x0101 && message != 0x0104 && message != 0x0105 && message != 0x0087)) return null;
            switch ((flags >> 8) & 3) { case 1: return "Escape"; case 2: return "Shift"; case 3: return "Enter"; default: return null; }
        } }
        public uint? dialogCodeResult { get { return layer == 4 && message == 0x0087 && keyBoundaryName != null ? (uint?)((flags >> 16) & 0x21ffu) : null; } }
    }
    [System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Sequential)]
    internal struct Status {
        public long observed, overflow, contention, maxCostTicks, frequency;
        public int count, capacity, active, hooks, failures, lastError, cleanupFailures, threadLimit;
    }
    [System.Runtime.InteropServices.DllImport("AxClickTrace.dll", CallingConvention=System.Runtime.InteropServices.CallingConvention.Cdecl)]
    internal static extern int AxTraceStart(System.IntPtr root, uint duration, int lowLevel);
    [System.Runtime.InteropServices.DllImport("AxClickTrace.dll", CallingConvention=System.Runtime.InteropServices.CallingConvention.Cdecl)]
    internal static extern int AxTraceStartKeys(System.IntPtr root, uint duration, int lowLevel, int keyBoundary);
    [System.Runtime.InteropServices.DllImport("AxClickTrace.dll", CallingConvention=System.Runtime.InteropServices.CallingConvention.Cdecl)]
    internal static extern int AxTraceAddWindow(System.IntPtr hwnd);
    [System.Runtime.InteropServices.DllImport("AxClickTrace.dll", CallingConvention=System.Runtime.InteropServices.CallingConvention.Cdecl)]
    internal static extern int AxTraceDrain([System.Runtime.InteropServices.Out] Row[] rows, int capacity);
    [System.Runtime.InteropServices.DllImport("AxClickTrace.dll", CallingConvention=System.Runtime.InteropServices.CallingConvention.Cdecl)]
    internal static extern void AxTraceStatus(out Status status);
    [System.Runtime.InteropServices.DllImport("AxClickTrace.dll", CallingConvention=System.Runtime.InteropServices.CallingConvention.Cdecl)]
    internal static extern void AxTraceStop();
    private delegate bool EnumProc(System.IntPtr hwnd, System.IntPtr arg);
    [System.Runtime.InteropServices.DllImport("user32.dll")] private static extern bool EnumChildWindows(System.IntPtr hwnd, EnumProc callback, System.IntPtr arg);
    [System.Runtime.InteropServices.DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(System.IntPtr hwnd, out uint pid);
    [System.Runtime.InteropServices.DllImport("user32.dll")] private static extern System.IntPtr GetForegroundWindow();
    [System.Runtime.InteropServices.DllImport("user32.dll")] private static extern bool IsChild(System.IntPtr parent, System.IntPtr child);
    [System.Runtime.InteropServices.DllImport("user32.dll")] private static extern bool RegisterHotKey(System.IntPtr hwnd, int id, uint modifiers, uint key);
    [System.Runtime.InteropServices.DllImport("user32.dll")] private static extern bool UnregisterHotKey(System.IntPtr hwnd, int id);
    [System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Sequential)]
    private struct Device { public ushort page, usage; public uint flags; public System.IntPtr target; }
    [System.Runtime.InteropServices.DllImport("user32.dll", SetLastError=true)] private static extern bool RegisterRawInputDevices(Device[] devices, uint count, uint size);
    [System.Runtime.InteropServices.DllImport("user32.dll", SetLastError=true)] private static extern uint GetRegisteredRawInputDevices([System.Runtime.InteropServices.Out] Device[] devices, ref uint count, uint size);
    [System.Runtime.InteropServices.DllImport("user32.dll", SetLastError=true)] private static extern uint GetRawInputData(System.IntPtr input, uint command, System.IntPtr data, ref uint size, uint headerSize);
    [System.Runtime.InteropServices.DllImport("user32.dll")] private static extern int GetMessageTime();
    private readonly System.Windows.Forms.Form host;
    private readonly Microsoft.Web.WebView2.WinForms.WebView2 view;
    private readonly System.Web.Script.Serialization.JavaScriptSerializer json = new System.Web.Script.Serialization.JavaScriptSerializer { MaxJsonLength = 2 * 1024 * 1024 };
    private readonly System.Collections.Concurrent.BlockingCollection<string> pending = new System.Collections.Concurrent.BlockingCollection<string>(8);
    private readonly Row[] scratch = new Row[512];
    private readonly System.Collections.Generic.HashSet<uint> attempted = new System.Collections.Generic.HashSet<uint>();
    private readonly System.Threading.Thread writer;
    private readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer { Interval = 500 };
    private readonly System.Diagnostics.Stopwatch elapsed = System.Diagnostics.Stopwatch.StartNew();
    private readonly string path, mode, scriptId;
    private readonly bool keyBoundaryEnabled;
    private readonly System.IntPtr rawBuffer = System.Runtime.InteropServices.Marshal.AllocHGlobal(256);
    private readonly System.Collections.Generic.Queue<object> raw = new System.Collections.Generic.Queue<object>();
    private bool disposed, polling, nativeStarted, rawOwned, stopping, finalWebCaptured;
    private bool rawEligible;
    private int activationTick, rawPreActivationRejected;
    private int polls, writerDropped, writerFailed, rawDropped, rawFailures, fileLimitReached;
    private long bytesWritten;
    private long lastWebSnapshotReceivedQpc;
    private string rawStatus = "not_started";
    private string finalSummary;
    private const long MaxBytes = 32 * 1024 * 1024;
    private const int MarkKey = 0x4158, StopKey = 0x4159;

    internal static async System.Threading.Tasks.Task<ClickTraceSession> Attach(System.Windows.Forms.Form host, Microsoft.Web.WebView2.WinForms.WebView2 view)
    {
        string mode = System.Environment.GetEnvironmentVariable("AX_CLICK_TRACE_MODE") ?? "light";
        VerifyLauncherRuntime(view);
        bool keyBoundaryEnabled=ReadKeyBoundaryOption(System.Environment.GetEnvironmentVariable("AX_CLICK_TRACE_KEYS"));
        if (mode == "off") return null;
        if (mode != "light" && mode != "detail") throw new System.InvalidOperationException("Invalid trace mode");
        string directory = System.Environment.GetEnvironmentVariable("AX_CLICK_TRACE_DIR");
        if (string.IsNullOrEmpty(directory)) directory=System.IO.Path.Combine(System.Environment.GetFolderPath(System.Environment.SpecialFolder.LocalApplicationData),"CompanyAgent","click-r9",System.Guid.NewGuid().ToString("N"),"records");
        if (!System.IO.Path.IsPathRooted(directory)) throw new System.InvalidOperationException("Trace output directory must be absolute");
        System.IO.Directory.CreateDirectory(directory);
        string module = System.IO.Path.Combine(System.AppDomain.CurrentDomain.BaseDirectory, "dom-audit.js");
        string audit=BuildAuditScript(System.IO.File.ReadAllText(module),keyBoundaryEnabled);
        string scriptId=await view.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync(audit);
        try { return new ClickTraceSession(host, view, directory, mode,scriptId,keyBoundaryEnabled); }
        catch { view.CoreWebView2.RemoveScriptToExecuteOnDocumentCreated(scriptId); throw; }
    }
    internal static bool ReadKeyBoundaryOption(string value) {
        if (value == null || value == "0") return false;
        if (value == "1") return true;
        throw new System.InvalidOperationException("Invalid diagnostic key boundary option");
    }
    internal static string BuildAuditScript(string source, bool enabled) {
        const string marker="/*AX_CLICK_TRACE_KEYS*/false";
        int at=source.IndexOf(marker,System.StringComparison.Ordinal);
        if(at<0 || source.IndexOf(marker,at+marker.Length,System.StringComparison.Ordinal)>=0)
            throw new System.InvalidOperationException("Diagnostic observer option marker is missing or ambiguous");
        return source.Replace(marker,enabled ? "true" : "false");
    }
    private static void VerifyLauncherRuntime(Microsoft.Web.WebView2.WinForms.WebView2 view)
    {
        // Diagnostic launcher handshake only. This is not included in the normal
        // product host and does not infer successful clicks from initialization.
        string destination=System.Environment.GetEnvironmentVariable("AX_CLICK_TRACE_STARTUP_FILE");
        if(string.IsNullOrEmpty(destination))return;
        if(!System.IO.Path.IsPathRooted(destination)||System.IO.Path.GetFileName(destination)!="startup-runtime.json")
            throw new System.InvalidOperationException("Invalid diagnostic startup result path");
        string requested=System.Environment.GetEnvironmentVariable("AX_CLICK_TRACE_BROWSER_EXECUTABLE_FOLDER");
        bool explicitRuntime=!string.IsNullOrWhiteSpace(requested);
        var serializer=new System.Web.Script.Serialization.JavaScriptSerializer();
        var result=new System.Collections.Generic.Dictionary<string,object> {
            {"format",1},{"status","failed"},{"hostPid",System.Diagnostics.Process.GetCurrentProcess().Id},
            {"requested",explicitRuntime},{"requestedFolderName",explicitRuntime?System.IO.Path.GetFileName(requested.TrimEnd('\\','/')):null},
            {"runtime",view.CoreWebView2.Environment.BrowserVersionString},{"loadedFromRequestedFolder",null},
            {"clickSuccessVerified",false},{"meaning","Startup/runtime verification only; not recording completion or click success."}
        };
        try {
            if(explicitRuntime) {
                string actual;
                using(var browser=System.Diagnostics.Process.GetProcessById((int)view.CoreWebView2.BrowserProcessId))
                    actual=System.IO.Path.GetDirectoryName(browser.MainModule.FileName);
                bool matches=System.IO.Directory.Exists(requested)&&System.String.Equals(
                    System.IO.Path.GetFullPath(requested).TrimEnd('\\','/'),System.IO.Path.GetFullPath(actual).TrimEnd('\\','/'),System.StringComparison.OrdinalIgnoreCase);
                result["loadedFromRequestedFolder"]=matches;
                if(!matches)throw new System.InvalidOperationException("Diagnostic runtime differs from the explicitly requested directory");
            }
            result["status"]="runtime_verified";
        } catch(System.Exception error) { result["errorType"]=error.GetType().Name;throw; }
        finally {
            // A bounded small result, atomically replaced if a view is recreated.
            string temporary=destination+"."+System.Guid.NewGuid().ToString("N")+".tmp";
            System.IO.File.WriteAllText(temporary,serializer.Serialize(result),new System.Text.UTF8Encoding(false));
            if(System.IO.File.Exists(destination))System.IO.File.Replace(temporary,destination,null);
            else System.IO.File.Move(temporary,destination);
        }
    }
    private ClickTraceSession(System.Windows.Forms.Form host, Microsoft.Web.WebView2.WinForms.WebView2 view, string directory, string mode,string scriptId,bool keyBoundaryEnabled)
    {
        this.host = host; this.view = view; this.mode = mode; this.scriptId=scriptId;
        this.keyBoundaryEnabled=keyBoundaryEnabled;
        var routingFlags = System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic;
        var routingAppliedField = host.GetType().GetField("hostInputProcessingApplied", routingFlags);
        var routingRequestedField = host.GetType().GetField("hostInputProcessing", routingFlags);
        var routingFallbackField = host.GetType().GetField("inputRoutingFallback", routingFlags);
        bool? routingApplied = routingAppliedField != null && routingAppliedField.FieldType == typeof(bool) ? (bool?)routingAppliedField.GetValue(host) : null;
        bool? routingRequested = routingRequestedField != null && routingRequestedField.FieldType == typeof(bool) ? (bool?)routingRequestedField.GetValue(host) : null;
        bool routingFallbackObserved = routingFallbackField != null && routingFallbackField.FieldType == typeof(string);
        string routingFallback = routingFallbackObserved ? (string)routingFallbackField.GetValue(host) : null;
        path = System.IO.Path.Combine(directory, "click-r9-" + System.DateTime.UtcNow.ToString("yyyyMMdd-HHmmss") + "-" + System.Diagnostics.Process.GetCurrentProcess().Id + ".jsonl");
        writer = new System.Threading.Thread(WriteRows) { IsBackground = true, Name = "AX diagnostic bounded output" }; writer.Start();
        AssignHandle(host.Handle);
        bool mark = RegisterHotKey(Handle, MarkKey, 0x4000, 0x77), stop = RegisterHotKey(Handle, StopKey, 0x4000, 0x78);
        Emit(new {kind="start", schemaVersion=9, mode=mode, qpcFrequency=System.Diagnostics.Stopwatch.Frequency,
            runtime=view.CoreWebView2.Environment.BrowserVersionString, pid=System.Diagnostics.Process.GetCurrentProcess().Id,
            hostInputProcessing=routingApplied, hostInputProcessingRequested=routingRequested, inputRoutingFallback=routingFallback,
            keyBoundaryObservation=new {requested=keyBoundaryEnabled,domConfigured=keyBoundaryEnabled,nativeRequested=keyBoundaryEnabled&&mode=="detail",
                allowlist=new[]{"Escape","Shift","Enter"},globalKeyboardHook=false,compositionContents=false,
                interpretation="Opt-in allowlisted key message boundaries only. Queue/window callbacks do not identify an internal cause or prove physical keyboard delivery."},
            routingEvidence=new {appliedObserved=routingApplied.HasValue,requestedObserved=routingRequested.HasValue,fallbackObserved=routingFallbackObserved},
            osVersion=System.Environment.OSVersion.Version.ToString(),
            sdkVersion=typeof(Microsoft.Web.WebView2.Core.CoreWebView2).Assembly.GetName().Version.ToString(),
            environment=ClickTraceEnvironment.Capture(),
            maximumSeconds=300, maximumFileBytes=MaxBytes, nativeCapacity=4096, webCapacity=2048, writerCapacity=8,
            f8Registered=mark, f9Registered=stop,
            interpretation="Layer 1 OS observation; layer 2 removed queue message; layers 3/4 window-procedure hook observations. Missing callbacks do not prove loss. Raw input is an independent observation.",
            provenance=System.IO.File.ReadAllText(System.IO.Path.Combine(System.AppDomain.CurrentDomain.BaseDirectory,"trace-build.json"))});
        RegisterRaw();
        rawEligible=OwnForeground(); activationTick=System.Environment.TickCount;
        if (mode == "detail") {
            try {
                int result = keyBoundaryEnabled ? AxTraceStartKeys(host.Handle, 300000, 1, 1) : AxTraceStart(host.Handle, 300000, 1); nativeStarted = result == 0;
                Emit(new {kind="native_start", error=result, started=nativeStarted,keyBoundaryApplied=keyBoundaryEnabled&&nativeStarted,
                    keyBoundaryCoverage="target_message_callbacks_only_no_global_keyboard_hook"});
                if (nativeStarted) Discover();
            } catch(System.Exception e) { Emit(new {kind="native_unavailable",hresult=e.HResult,coverage="unsupported"}); }
        }
        // The parent validates the native window by its original caption.
        // Recording state belongs in trace rows, never in the host title.
        timer.Tick += Tick; timer.Start();
    }
    private bool OwnForeground() {
        var foreground = GetForegroundWindow(); uint pid; GetWindowThreadProcessId(foreground, out pid);
        return pid == (uint)System.Diagnostics.Process.GetCurrentProcess().Id || IsChild(host.Handle, foreground);
    }
    private void RegisterRaw() {
        uint size = (uint)System.Runtime.InteropServices.Marshal.SizeOf(typeof(Device)), count = 0;
        if (GetRegisteredRawInputDevices(null, ref count, size) == uint.MaxValue || count > 1024) { rawStatus="registration_query_failed"; return; }
        var devices = new Device[count];
        if (count > 0 && GetRegisteredRawInputDevices(devices, ref count, size) == uint.MaxValue) { rawStatus="registration_query_failed"; return; }
        foreach (var device in devices) if (device.page == 1 && device.usage == 2) { rawStatus="existing_registration_preserved"; return; }
        rawOwned = RegisterRawInputDevices(new[] { new Device { page=1, usage=2, flags=0x100, target=Handle } }, 1, size);
        rawStatus=rawOwned ? "active" : "registration_failed";
    }
    protected override void WndProc(ref System.Windows.Forms.Message message) {
        if (!disposed && message.Msg == 0x0006) {
            rawEligible=(message.WParam.ToInt64() & 0xffff) != 0;
            if (rawEligible) activationTick=System.Environment.TickCount;
        }
        if (!disposed && message.Msg == 0x0312 && OwnForeground()) {
            if (message.WParam.ToInt32() == MarkKey) Emit(new {kind="user_mark"});
            if (message.WParam.ToInt32() == StopKey) host.BeginInvoke((System.Action)(async delegate { await StopAsync(); }));
        }
        if (!disposed && rawOwned && message.Msg == 0x00ff && rawEligible && OwnForeground()) {
            if (unchecked(GetMessageTime()-activationTick)<0) { rawPreActivationRejected++; base.WndProc(ref message); return; }
            uint size = 256;
            uint read = GetRawInputData(message.LParam, 0x10000003, rawBuffer, ref size, 24);
            if (read == uint.MaxValue || read < 48) rawFailures++;
            else if (System.Runtime.InteropServices.Marshal.ReadInt32(rawBuffer) == 0) {
                int flags = System.Runtime.InteropServices.Marshal.ReadInt16(rawBuffer, 28) & 3;
                if (flags != 0) {
                    if (raw.Count == 1024) rawDropped++;
                    else raw.Enqueue(new {qpc=System.Diagnostics.Stopwatch.GetTimestamp(), kind="raw_left", flags=flags,
                        messageTime=unchecked((uint)GetMessageTime()), foreground=GetForegroundWindow().ToInt64()});
                }
            }
        }
        base.WndProc(ref message);
    }
    private void Discover() {
        EnumProc add = delegate(System.IntPtr hwnd, System.IntPtr arg) {
            uint pid; uint tid = GetWindowThreadProcessId(hwnd, out pid);
            if (!attempted.Contains(tid) && attempted.Count < 32) {
                attempted.Add(tid); int result = AxTraceAddWindow(hwnd);
                Emit(new {kind="native_target", hwnd=hwnd.ToInt64(), pid=pid, tid=tid, error=result,
                    coverage="installation_only_until_target_callback_observed"});
            }
            return true;
        };
        add(host.Handle, System.IntPtr.Zero); EnumChildWindows(host.Handle, add, System.IntPtr.Zero);
    }
    private bool Emit(object value) {
        if (disposed || writerFailed != 0 || fileLimitReached != 0) return false;
        string line = json.Serialize(new {qpc=System.Diagnostics.Stopwatch.GetTimestamp(), data=value});
        if (line.Length > 1024 * 1024 || !pending.TryAdd(line)) { System.Threading.Interlocked.Increment(ref writerDropped); return false; }
        return true;
    }
    private void WriteRows() {
        try {
            using (var stream = new System.IO.FileStream(path, System.IO.FileMode.CreateNew, System.IO.FileAccess.Write, System.IO.FileShare.Read))
            using (var output = new System.IO.StreamWriter(stream, new System.Text.UTF8Encoding(false))) {
                foreach (string line in pending.GetConsumingEnumerable()) {
                    long size = System.Text.Encoding.UTF8.GetByteCount(line) + 2;
                    if (bytesWritten + size > MaxBytes) { System.Threading.Interlocked.Increment(ref writerDropped); System.Threading.Interlocked.Exchange(ref fileLimitReached,1); continue; }
                    output.WriteLine(line); output.Flush(); System.Threading.Interlocked.Add(ref bytesWritten, size);
                }
            }
        } catch { System.Threading.Interlocked.Exchange(ref writerFailed, 1); }
        finally {
            try { if (finalSummary != null) {
                var summary=json.Deserialize<System.Collections.Generic.Dictionary<string,object>>(finalSummary);
                summary["writerDropped"]=writerDropped;summary["writerFailed"]=writerFailed;summary["bytesWritten"]=bytesWritten;
                if(fileLimitReached!=0||writerFailed!=0){summary["finalWebCaptured"]=false;summary["webTailCoverage"]="output_incomplete_do_not_infer_release_loss";}
                System.IO.File.WriteAllText(path+".summary.json",json.Serialize(summary),new System.Text.UTF8Encoding(false));
            } }
            catch { System.Threading.Interlocked.Exchange(ref writerFailed,1); }
        }
    }
    private async void Tick(object sender, System.EventArgs args) {
        if (disposed || polling || stopping) return;
        if (elapsed.ElapsedMilliseconds >= 300000 || writerFailed != 0 || fileLimitReached != 0) { await StopAsync(); return; }
        polling = true; long begin = System.Diagnostics.Stopwatch.GetTimestamp();
        try {
            if (nativeStarted) {
                if (++polls % 4 == 0) Discover();
                int amount = AxTraceDrain(scratch, scratch.Length);
                if (amount > 0) { var batch = new Row[amount]; System.Array.Copy(scratch, batch, amount); Emit(new {kind="native", rows=batch}); }
            }
            if (raw.Count > 0) { var batch=raw.ToArray(); raw.Clear(); Emit(new {kind="raw", rows=batch}); }
            long sent = System.Diagnostics.Stopwatch.GetTimestamp();
            var call = view.CoreWebView2.ExecuteScriptAsync("globalThis.AXClickTrace ? AXClickTrace.take() : null");
            if (await System.Threading.Tasks.Task.WhenAny(call, System.Threading.Tasks.Task.Delay(2000)) != call) {
                Emit(new {kind="web_timeout", sentQpc=sent}); Dispose(); return;
            }
            string result = await call; long received = System.Diagnostics.Stopwatch.GetTimestamp();
            if (disposed) return;
            if(Emit(new {kind="web", sentQpc=sent, receivedQpc=received, sample=json.DeserializeObject(result)}))lastWebSnapshotReceivedQpc=received;
            Status status = new Status(); if (nativeStarted) AxTraceStatus(out status);
            using (var process = System.Diagnostics.Process.GetCurrentProcess()) {
                Emit(new {kind="health", native=status, rawStatus=rawStatus, rawDropped=rawDropped, rawFailures=rawFailures,
                    rawPreActivationRejected=rawPreActivationRejected, queue=pending.Count, writerDropped=writerDropped, writerFailed=writerFailed, bytesWritten=bytesWritten,
                    privateBytes=process.PrivateMemorySize64, workingSet=process.WorkingSet64, handles=process.HandleCount,
                    managedBytes=System.GC.GetTotalMemory(false), pollingElapsedTicks=System.Diagnostics.Stopwatch.GetTimestamp()-begin});
            }
        } catch (System.Exception e) { Emit(new {kind="collector_error", hresult=e.HResult}); }
        finally { polling = false; }
    }
    private async System.Threading.Tasks.Task StopAsync() {
        if(disposed||stopping)return;
        stopping=true;timer.Stop();rawEligible=false;
        if(nativeStarted)AxTraceStop();
        try {
            // Let an already requested take complete before issuing the final take.
            for(int i=0;i<100&&polling&&!disposed;i++)await System.Threading.Tasks.Task.Delay(10);
            if(disposed)return;
            if(!polling&&!view.IsDisposed&&view.CoreWebView2!=null){
                long sent=System.Diagnostics.Stopwatch.GetTimestamp();
                var call=view.CoreWebView2.ExecuteScriptAsync("(()=>{const a=globalThis.AXClickTrace;if(!a)return null;a.stop();return a.take();})()");
                if(await System.Threading.Tasks.Task.WhenAny(call,System.Threading.Tasks.Task.Delay(1000))==call){
                    string result=await call;long received=System.Diagnostics.Stopwatch.GetTimestamp();
                    object sample=json.DeserializeObject(result);
                    finalWebCaptured=sample!=null&&Emit(new {kind="web",final=true,sentQpc=sent,receivedQpc=received,sample=sample})&&writerFailed==0&&fileLimitReached==0;
                    if(finalWebCaptured)lastWebSnapshotReceivedQpc=received;
                }
            }
        } catch { }
        finally { Dispose(); }
    }
    public void Dispose() {
        if (disposed) return;
        Status finalNative=new Status();
        timer.Stop(); timer.Tick -= Tick; timer.Dispose();
        if (nativeStarted) {
            AxTraceStop();
            int amount; for (int remaining=4096; remaining>0 && (amount=AxTraceDrain(scratch,scratch.Length))>0;remaining-=amount) {
                var batch=new Row[amount]; System.Array.Copy(scratch,batch,amount); Emit(new {kind="native",rows=batch});
            }
            AxTraceStatus(out finalNative); Emit(new {kind="native_stopped", status=finalNative});
        }
        bool rawReleased = !rawOwned || RegisterRawInputDevices(new[] {new Device {page=1,usage=2,flags=1,target=System.IntPtr.Zero}},1,(uint)System.Runtime.InteropServices.Marshal.SizeOf(typeof(Device)));
        if(raw.Count>0){var batch=raw.ToArray();raw.Clear();Emit(new {kind="raw",final=true,rows=batch});}
        try { if (!view.IsDisposed && view.CoreWebView2 != null) {
            view.CoreWebView2.RemoveScriptToExecuteOnDocumentCreated(scriptId);
            view.CoreWebView2.ExecuteScriptAsync("globalThis.AXClickTrace && AXClickTrace.stop()");
        } } catch { }
        UnregisterHotKey(Handle,MarkKey); UnregisterHotKey(Handle,StopKey);
        Emit(new {kind="stop",rawReleased=rawReleased,rawDropped=rawDropped,rawFailures=rawFailures,writerDropped=writerDropped,writerFailed=writerFailed});
        finalSummary=json.Serialize(new {schemaVersion=9,kind="stop",elapsedMs=elapsed.ElapsedMilliseconds,mode=mode,
            keyBoundaryRequested=keyBoundaryEnabled,
            reason=fileLimitReached!=0?"file_limit":writerFailed!=0?"writer_failed":elapsed.ElapsedMilliseconds>=300000?"deadline":"user_or_host_stop",
            native=finalNative,rawReleased=rawReleased,rawDropped=rawDropped,rawFailures=rawFailures,rawPreActivationRejected=rawPreActivationRejected,
            finalWebCaptured=finalWebCaptured,lastWebSnapshotReceivedQpc=lastWebSnapshotReceivedQpc,
            webTailCoverage=finalWebCaptured?"final_snapshot_collected":"unobserved_after_last_successful_snapshot_do_not_infer_release_loss",
            writerDropped=writerDropped,writerFailed=writerFailed,maximumFileBytes=MaxBytes});
        disposed=true; raw.Clear(); ReleaseHandle(); System.Runtime.InteropServices.Marshal.FreeHGlobal(rawBuffer);
        pending.CompleteAdding();
        // Disk completion is bounded; the background worker owns its stream lifetime.
        if(writer.Join(1000))pending.Dispose();
    }
}

// Read once at trace startup. Never probes WMI, shells, user data or network paths.
// Registry failures remain explicit; NT 10.0 alone is not an OS product identity.
internal static class ClickTraceEnvironment
{
    private static object ReadRegistry(string path, string[] names)
    {
        var values = new System.Collections.Generic.Dictionary<string, object>();
        string status = "unavailable", fullBuild = null; int? error = null;
        try {
            var view = System.Environment.Is64BitOperatingSystem ? Microsoft.Win32.RegistryView.Registry64 : Microsoft.Win32.RegistryView.Registry32;
            using (var machine = Microsoft.Win32.RegistryKey.OpenBaseKey(Microsoft.Win32.RegistryHive.LocalMachine, view))
            using (var key = machine.OpenSubKey(path, false)) {
                if (key == null) status = "key_missing";
                else {
                    foreach (string name in names) values[name] = key.GetValue(name, null, Microsoft.Win32.RegistryValueOptions.DoNotExpandEnvironmentNames);
                    object build, revision;
                    if (values.TryGetValue("CurrentBuild", out build) && values.TryGetValue("UBR", out revision) && build != null && revision != null)
                        fullBuild = System.Convert.ToString(build, System.Globalization.CultureInfo.InvariantCulture) + "." + System.Convert.ToString(revision, System.Globalization.CultureInfo.InvariantCulture);
                    status = "read";
                }
            }
        } catch (System.Exception exception) { status = "read_failed"; error = exception.HResult; }
        return new {source="HKLM", registryView=System.Environment.Is64BitOperatingSystem ? "64" : "32", key=path, status=status, hresult=error, fullBuild=fullBuild, values=values};
    }
    internal static object Capture()
    {
        var core = typeof(Microsoft.Web.WebView2.Core.CoreWebView2).Assembly;
        string fileVersion = null; int? fileError = null;
        try { fileVersion = System.Diagnostics.FileVersionInfo.GetVersionInfo(core.Location).FileVersion; }
        catch (System.Exception exception) { fileError = exception.HResult; }
        return new {
            windows=ReadRegistry(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion", new[] {"ProductName", "EditionID", "DisplayVersion", "CurrentBuild", "CurrentBuildNumber", "UBR", "InstallationType"}),
            dotNetFramework=ReadRegistry(@"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full", new[] {"Version", "Release"}),
            osApiVersion=System.Environment.OSVersion.Version.ToString(),
            os64Bit=System.Environment.Is64BitOperatingSystem, process64Bit=System.Environment.Is64BitProcess,
            clrVersion=System.Environment.Version.ToString(),
            sdkCore=new {assemblyVersion=core.GetName().Version.ToString(), fileVersion=fileVersion, fileVersionHresult=fileError},
            interpretation="Windows product/edition/build and UBR are read from the indicated registry view; missing values are unknown. SDK package identity is in provenance.sdkPackage; runtime is the loaded WebView environment start.runtime, not the SDK or installed Edge version."
        };
    }
}
