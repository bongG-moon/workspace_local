// Pure filtering/ABI test: creates no windows, installs no hooks, sends no input.
#include "native-trace.cpp"
#include <stdio.h>

int main() {
    bool passed = sizeof(TraceRow) == 88 && DialogResultMask == 0x21ff;
    DWORD safe = 0;
    keyBoundaryEnabled = 0;
    passed = passed && !SanitizeKeyBoundary(2, WM_KEYDOWN, 1, VK_ESCAPE, 0, &safe);
    keyBoundaryEnabled = 1;
    unsigned accepted = 0;
    for (UINT key = 0; key <= 0xffff; ++key) {
        safe = 0;
        bool kept = SanitizeKeyBoundary(2, WM_KEYDOWN, 0xffffffff, key, (LRESULT)-1, &safe);
        bool allowed = key == VK_ESCAPE || key == VK_SHIFT || key == VK_LSHIFT || key == VK_RSHIFT || key == VK_RETURN;
        passed = passed && kept == allowed;
        if (kept) {
            ++accepted;
            passed = passed && (safe & ~(KeyBoundaryMarker | (3u << KeyNameShift) | 1u)) == 0;
        } else passed = passed && safe == 0;
    }
    UINT messages[] = { WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP, WM_GETDLGCODE };
    for (UINT msg : messages) {
        safe = 0;
        passed = passed && SanitizeKeyBoundary(3, msg, 0, VK_ESCAPE, (LRESULT)-1, &safe);
        passed = passed && safe == (KeyBoundaryMarker | (1u << KeyNameShift));
    }
    safe = 0;
    passed = passed && SanitizeKeyBoundary(4, WM_GETDLGCODE, 1, VK_RETURN, (LRESULT)-1, &safe);
    passed = passed && ((safe >> DialogResultShift) & 0x3fff) == DialogResultMask;
    passed = passed && ((safe >> KeyNameShift) & 3) == 3;
    safe = 0;
    passed = passed && SanitizeKeyBoundary(4, WM_GETDLGCODE, 0, VK_LSHIFT, DLGC_WANTTAB, &safe);
    passed = passed && ((safe >> DialogResultShift) & 0x3fff) == DLGC_WANTTAB;
    passed = passed && ((safe >> KeyNameShift) & 3) == 2;
    passed = passed && !SanitizeKeyBoundary(4, WM_GETDLGCODE, 0, 0, 0, &safe);
    passed = passed && !SanitizeKeyBoundary(2, WM_CHAR, 0, VK_RETURN, 0, &safe);
    passed = passed && !SanitizeKeyBoundary(2, WM_IME_CHAR, 0, VK_RETURN, 0, &safe);
    keyBoundaryEnabled = 0;
    passed = passed && !Allowed(WM_KEYDOWN) && !Allowed(WM_GETDLGCODE) && Allowed(WM_LBUTTONUP);
    printf("{\"passed\":%s,\"rowBytes\":%llu,\"virtualKeyValuesChecked\":65536,\"acceptedAllowlistedCodes\":%u,\"globalKeyboardHook\":false,\"windowsCreated\":0,\"inputSent\":false}\n",
        passed ? "true" : "false", (unsigned long long)sizeof(TraceRow), accepted);
    return passed ? 0 : 1;
}
