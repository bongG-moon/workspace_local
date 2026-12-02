// Diagnostic-only, x64, explicitly started, bounded input metadata observation.
// Never modifies input, subclasses a foreign window, or installs a global message hook.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <windowsx.h>
#include <stdint.h>

enum { Capacity = 4096, MaxThreads = 32 };
struct TraceRow {
    int64_t qpc, costTicks;
    uint64_t hwnd, foreground, focus, capture;
    uint32_t pid, tid, layer, message, messageTime, flags;
    int32_t x, y, leftDown;
    // Former reserved slot: preserve the 88-byte ABI. Only defined
    // WM_MOUSEACTIVATE return codes (1..4) from the after hook are retained.
    // Zero means unavailable/not applicable, never an inferred return value.
    uint32_t mouseActivateResult;
};
static_assert(sizeof(TraceRow) == 88, "Trace row ABI changed");
struct TraceStatus {
    int64_t observed, overflow, contention, maxCostTicks, frequency;
    int32_t count, capacity, active, hooks, failures, lastError, cleanupFailures, threadLimit;
};
// Windows maps this section into the specifically hooked x64 target processes.
// One owner per DLL image. No unrestricted key codes, text, titles, paths or payloads.
#pragma data_seg(".axtrace")
static volatile LONG ownerPid = 0, enabled = 0, gate = 0, count = 0, generation = 0;
static volatile LONG keyBoundaryEnabled = 0;
static LONG readIndex = 0, writeIndex = 0;
static HWND rootWindow = 0;
static int64_t deadline = 0, frequency = 0;
static volatile LONG64 observed = 0, overflow = 0, contention = 0, maxCost = 0;
static TraceRow rows[Capacity] = {};
#pragma data_seg()
#pragma comment(linker, "/SECTION:.axtrace,RWS")
static HINSTANCE moduleHandle;
static HHOOK hooks[MaxThreads * 3 + 1] = {};
static DWORD tids[MaxThreads] = {};
static int hookCount = 0, threadCount = 0, failures = 0, lastError = 0;
static int cleanupFailures = 0, threadLimit = 0;
static HANDLE stopEvent = 0, watchdog = 0;
static DWORD collectorPid = 0;
static SRWLOCK localLock = SRWLOCK_INIT;

static bool KeyBoundaryMessage(UINT m) {
    return m == WM_KEYDOWN || m == WM_KEYUP || m == WM_SYSKEYDOWN || m == WM_SYSKEYUP || m == WM_GETDLGCODE;
}
static UINT AllowedKeyName(WPARAM key) {
    // Store an allowlist category, never the original VK or scan code.
    if (key == VK_ESCAPE) return 1;
    if (key == VK_SHIFT || key == VK_LSHIFT || key == VK_RSHIFT) return 2;
    if (key == VK_RETURN) return 3;
    return 0;
}
enum { KeyBoundaryMarker = 0x40000000, KeyNameShift = 8, DialogResultShift = 16,
       DialogResultMask = DLGC_WANTARROWS | DLGC_WANTTAB | DLGC_WANTALLKEYS | DLGC_HASSETSEL |
           DLGC_DEFPUSHBUTTON | DLGC_UNDEFPUSHBUTTON | DLGC_RADIOBUTTON | DLGC_WANTCHARS | DLGC_STATIC | DLGC_BUTTON };
static bool SanitizeKeyBoundary(UINT layer, UINT msg, DWORD flags, WPARAM key, LRESULT dialogResult, DWORD* safe) {
    if (!keyBoundaryEnabled || !KeyBoundaryMessage(msg)) return false;
    UINT name = AllowedKeyName(key);
    if (!name) return false;
    *safe = KeyBoundaryMarker | (name << KeyNameShift) | (flags & 1);
    if (layer == 4 && msg == WM_GETDLGCODE)
        *safe |= ((UINT)dialogResult & DialogResultMask) << DialogResultShift;
    return true;
}
static bool Allowed(UINT m) {
    switch (m) {
    case WM_LBUTTONDOWN: case WM_LBUTTONUP: case WM_LBUTTONDBLCLK:
    case WM_MOUSEACTIVATE: case WM_ACTIVATE: case WM_SETFOCUS: case WM_KILLFOCUS:
    case WM_CAPTURECHANGED: case WM_CANCELMODE: case WM_POINTERDOWN: case WM_POINTERUP:
        return true;
    default: return keyBoundaryEnabled && KeyBoundaryMessage(m);
    }
}
static bool Own(HWND hwnd) {
    if (!hwnd || !rootWindow) return false;
    DWORD pid = 0; GetWindowThreadProcessId(hwnd, &pid);
    return pid == (DWORD)ownerPid || hwnd == rootWindow || IsChild(rootWindow, hwnd);
}
static void Observe(UINT layer, HWND hwnd, UINT msg, DWORD messageTime, DWORD flags, int x, int y, UINT mouseActivateResult = 0) {
    LONG epoch = InterlockedCompareExchange(&generation, 0, 0);
    if (!enabled || !Allowed(msg) || !Own(hwnd)) return;
    LARGE_INTEGER begin; QueryPerformanceCounter(&begin);
    if (begin.QuadPart >= deadline) return;
    TraceRow row = {}; row.qpc = begin.QuadPart; row.hwnd = (UINT_PTR)hwnd;
    row.pid = GetCurrentProcessId(); row.tid = GetCurrentThreadId();
    row.layer = layer; row.message = msg; row.messageTime = messageTime; row.flags = flags;
    if (layer == 4 && msg == WM_MOUSEACTIVATE && mouseActivateResult >= MA_ACTIVATE && mouseActivateResult <= MA_NOACTIVATEANDEAT)
        row.mouseActivateResult = mouseActivateResult;
    row.x = x; row.y = y; row.foreground = (UINT_PTR)GetForegroundWindow();
    row.leftDown = (GetAsyncKeyState(VK_LBUTTON) & 0x8000) ? 1 : 0;
    GUITHREADINFO gui = {}; gui.cbSize = sizeof(gui);
    if (GetGUIThreadInfo(row.tid, &gui)) { row.focus = (UINT_PTR)gui.hwndFocus; row.capture = (UINT_PTR)gui.hwndCapture; }
    InterlockedIncrement64(&observed);
    // A contended recorder drops a row rather than blocking an input thread.
    if (InterlockedCompareExchange(&gate, 1, 0) != 0) { InterlockedIncrement64(&contention); return; }
    if (!enabled || epoch != generation) { InterlockedExchange(&gate, 0); return; }
    if (count == Capacity) InterlockedIncrement64(&overflow);
    else {
        LARGE_INTEGER end; QueryPerformanceCounter(&end); row.costTicks = end.QuadPart - begin.QuadPart;
        if (row.costTicks > maxCost) InterlockedExchange64(&maxCost, row.costTicks);
        rows[writeIndex] = row; writeIndex = (writeIndex + 1) % Capacity; ++count;
    }
    InterlockedExchange(&gate, 0);
}
static void ObserveWindowMessage(UINT layer, HWND hwnd, UINT msg, DWORD messageTime, DWORD flags,
    WPARAM key, LPARAM parameters, UINT activation = 0, LRESULT dialogResult = 0) {
    if (KeyBoundaryMessage(msg)) {
        // Keep the 88-byte ABI. flags holds only the named-key category and
        // documented dialog result bits. No lParam pointer/scan/repeat bits are
        // read or queued, including the MSG* carried by WM_GETDLGCODE.
        DWORD safe = 0;
        if (!SanitizeKeyBoundary(layer, msg, flags, key, dialogResult, &safe)) return;
        Observe(layer, hwnd, msg, messageTime, safe, 0, 0);
        return;
    }
    Observe(layer, hwnd, msg, messageTime, flags, GET_X_LPARAM(parameters), GET_Y_LPARAM(parameters), activation);
}
static LRESULT CALLBACK QueueHook(int code, WPARAM remove, LPARAM value) {
    if (code == HC_ACTION && remove == PM_REMOVE) {
        MSG* m = (MSG*)value; ObserveWindowMessage(2, m->hwnd, m->message, m->time, 1, m->wParam, m->lParam);
    }
    return CallNextHookEx(0, code, remove, value);
}
static LRESULT CALLBACK BeforeHook(int code, WPARAM ownThread, LPARAM value) {
    if (code == HC_ACTION) {
        CWPSTRUCT* m = (CWPSTRUCT*)value;
        // For sent messages this is the thread's last retrieved queue time,
        // not necessarily the original time of this particular message.
        ObserveWindowMessage(3, m->hwnd, m->message, (DWORD)GetMessageTime(), (DWORD)ownThread, m->wParam, m->lParam);
    }
    return CallNextHookEx(0, code, ownThread, value);
}
static LRESULT CALLBACK AfterHook(int code, WPARAM ownThread, LPARAM value) {
    if (code == HC_ACTION) {
        CWPRETSTRUCT* m = (CWPRETSTRUCT*)value;
        UINT activation = m->message == WM_MOUSEACTIVATE && m->lResult >= MA_ACTIVATE && m->lResult <= MA_NOACTIVATEANDEAT
            ? (UINT)m->lResult : 0;
        ObserveWindowMessage(4, m->hwnd, m->message, (DWORD)GetMessageTime(), (DWORD)ownThread, m->wParam, m->lParam, activation, m->lResult);
    }
    return CallNextHookEx(0, code, ownThread, value);
}
static LRESULT CALLBACK MouseHook(int code, WPARAM msg, LPARAM value) {
    // Only inspect left-button packets while the selected app is foreground.
    if (code == HC_ACTION && enabled && (msg == WM_LBUTTONDOWN || msg == WM_LBUTTONUP) && Own(GetForegroundWindow())) {
        MSLLHOOKSTRUCT* m = (MSLLHOOKSTRUCT*)value;
        Observe(1, WindowFromPoint(m->pt), (UINT)msg, m->time, m->flags, m->pt.x, m->pt.y);
    }
    return CallNextHookEx(0, code, msg, value);
}
static void DisableHooks() {
    AcquireSRWLockExclusive(&localLock);
    InterlockedExchange(&enabled, 0);
    InterlockedExchange(&keyBoundaryEnabled, 0);
    InterlockedIncrement(&generation);
    int retained = 0;
    for (int i = 0; i < hookCount; ++i) {
        if (hooks[i] && !UnhookWindowsHookEx(hooks[i])) { ++cleanupFailures; lastError=GetLastError(); hooks[retained++]=hooks[i]; }
    }
    for (int i=retained;i<hookCount;++i) hooks[i]=0;
    hookCount=retained; if(!retained) threadCount=0;
    ReleaseSRWLockExclusive(&localLock);
}
static DWORD WINAPI Watchdog(void* milliseconds) {
    WaitForSingleObject(stopEvent, (DWORD)(UINT_PTR)milliseconds);
    DisableHooks(); // Native worker removes hooks even if the UI thread stalls.
    return 0;
}
static int StartTrace(HWND root, DWORD durationMs, int lowLevel, int keyBoundary) {
    DWORD pid = 0; GetWindowThreadProcessId(root, &pid);
    if (!root || pid != GetCurrentProcessId() || durationMs < 100 || durationMs > 300000 || watchdog || hookCount || (keyBoundary != 0 && keyBoundary != 1)) return ERROR_INVALID_PARAMETER;
    if (InterlockedCompareExchange(&ownerPid, (LONG)pid, 0) != 0) return ERROR_BUSY;
    if (InterlockedCompareExchange(&gate, 1, 0) != 0) { InterlockedExchange(&ownerPid, 0); return ERROR_BUSY; }
    InterlockedIncrement(&generation);
    LARGE_INTEGER now, freq; QueryPerformanceCounter(&now); QueryPerformanceFrequency(&freq);
    rootWindow = root; frequency = freq.QuadPart; deadline = now.QuadPart + durationMs * frequency / 1000;
    observed = overflow = contention = maxCost = 0; count = readIndex = writeIndex = 0;
    InterlockedExchange(&gate, 0); collectorPid = pid;
    failures = lastError = cleanupFailures = threadLimit = 0; stopEvent = CreateEventW(0, TRUE, FALSE, 0);
    if (!stopEvent) { InterlockedExchange(&ownerPid, 0); return GetLastError(); }
    InterlockedExchange(&keyBoundaryEnabled, keyBoundary);
    InterlockedExchange(&enabled, 1);
    if (lowLevel) {
        HHOOK hook = SetWindowsHookExW(WH_MOUSE_LL, MouseHook, moduleHandle, 0);
        if (hook) hooks[hookCount++] = hook; else { ++failures; lastError = GetLastError(); }
    }
    watchdog = CreateThread(0, 0, Watchdog, (void*)(UINT_PTR)durationMs, 0, 0);
    if (!watchdog) { int error = GetLastError(); DisableHooks(); CloseHandle(stopEvent); stopEvent = 0; InterlockedExchange(&ownerPid, 0); return error; }
    return 0;
}
extern "C" __declspec(dllexport) int __cdecl AxTraceStart(HWND root, DWORD durationMs, int lowLevel) {
    // Existing callers preserve their mouse-only observation contract.
    return StartTrace(root, durationMs, lowLevel, 0);
}
extern "C" __declspec(dllexport) int __cdecl AxTraceStartKeys(HWND root, DWORD durationMs, int lowLevel, int keyBoundary) {
    return StartTrace(root, durationMs, lowLevel, keyBoundary);
}
extern "C" __declspec(dllexport) int __cdecl AxTraceAddWindow(HWND hwnd) {
    if (ownerPid != (LONG)GetCurrentProcessId() || !enabled || !Own(hwnd)) return ERROR_ACCESS_DENIED;
    DWORD pid = 0, tid = GetWindowThreadProcessId(hwnd, &pid);
    if (!tid) return ERROR_INVALID_WINDOW_HANDLE;
    AcquireSRWLockExclusive(&localLock);
    if (!enabled) { ReleaseSRWLockExclusive(&localLock); return ERROR_CANCELLED; }
    for (int i = 0; i < threadCount; ++i) if (tids[i] == tid) { ReleaseSRWLockExclusive(&localLock); return 0; }
    if (threadCount == MaxThreads) { threadLimit=1; ReleaseSRWLockExclusive(&localLock); return ERROR_NOT_ENOUGH_MEMORY; }
    int ids[3] = { WH_GETMESSAGE, WH_CALLWNDPROC, WH_CALLWNDPROCRET };
    HOOKPROC procs[3] = { QueueHook, BeforeHook, AfterHook }; int error = 0;
    for (int i = 0; i < 3; ++i) {
        HHOOK hook = SetWindowsHookExW(ids[i], procs[i], moduleHandle, tid);
        if (hook) hooks[hookCount++] = hook;
        else { ++failures; error = lastError = GetLastError(); }
    }
    tids[threadCount++] = tid;
    ReleaseSRWLockExclusive(&localLock); return error;
}
extern "C" __declspec(dllexport) int __cdecl AxTraceDrain(TraceRow* output, int maximum) {
    if (collectorPid != GetCurrentProcessId() || (ownerPid != 0 && ownerPid != (LONG)collectorPid) || !output || maximum < 1) return -1;
    if (InterlockedCompareExchange(&gate, 1, 0) != 0) return 0;
    int amount = count < maximum ? count : maximum;
    for (int i = 0; i < amount; ++i) { output[i] = rows[readIndex]; readIndex = (readIndex + 1) % Capacity; }
    count -= amount; InterlockedExchange(&gate, 0); return amount;
}
extern "C" __declspec(dllexport) void __cdecl AxTraceStatus(TraceStatus* result) {
    if (!result) return;
    result->observed = observed; result->overflow = overflow; result->contention = contention;
    result->maxCostTicks = maxCost; result->frequency = frequency; result->count = count;
    result->capacity = Capacity; result->active = enabled; result->hooks = hookCount;
    result->failures = failures; result->lastError = lastError;
    result->cleanupFailures=cleanupFailures; result->threadLimit=threadLimit;
}
extern "C" __declspec(dllexport) void __cdecl AxTraceStop() {
    if (ownerPid != (LONG)GetCurrentProcessId()) return;
    if (stopEvent) SetEvent(stopEvent);
    if (watchdog) { WaitForSingleObject(watchdog, 2000); CloseHandle(watchdog); watchdog = 0; }
    DisableHooks();
    if (stopEvent) { CloseHandle(stopEvent); stopEvent = 0; }
    if(!hookCount) { rootWindow = 0; InterlockedExchange(&ownerPid, 0); }
}
BOOL WINAPI DllMain(HINSTANCE module, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) { moduleHandle = module; DisableThreadLibraryCalls(module); }
    // Do not wait or call user32 from DllMain. Owner explicitly calls AxTraceStop.
    return TRUE;
}
