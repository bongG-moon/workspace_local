#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
struct Row { int64_t qpc,cost; uint64_t hwnd,foreground,focus,capture; uint32_t pid,tid,layer,message,time,flags; int32_t x,y,left; uint32_t reserved; };
struct Status { int64_t observed,overflow,contention,maxCost,frequency; int count,capacity,active,hooks,failures,error,cleanupFailures,threadLimit; };
static HWND childWindow;
static LRESULT CALLBACK WindowProc(HWND hwnd,UINT msg,WPARAM w,LPARAM l){
    if(msg==WM_APP+17){childWindow=(HWND)w;return 0;}
    if(msg==WM_CLOSE){DestroyWindow(hwnd);PostQuitMessage(0);return 0;}
    return DefWindowProcW(hwnd,msg,w,l);
}
static void Pump(){MSG m;while(PeekMessageW(&m,0,0,0,PM_REMOVE)){TranslateMessage(&m);DispatchMessageW(&m);}}
int main(int argc,char** argv){
    WNDCLASSW c={};c.lpfnWndProc=WindowProc;c.hInstance=GetModuleHandleW(0);c.lpszClassName=L"AxTraceHiddenSelfTest";RegisterClassW(&c);
    if(argc==3 && !strcmp(argv[1],"--child")){
        HWND parent=(HWND)(UINT_PTR)_strtoui64(argv[2],0,10);
        HWND child=CreateWindowExW(0,c.lpszClassName,L"",WS_CHILD,0,0,100,100,parent,0,c.hInstance,0);
        PostMessageW(parent,WM_APP+17,(WPARAM)child,0);
        MSG m;while(GetMessageW(&m,0,0,0)>0){TranslateMessage(&m);DispatchMessageW(&m);}return 0;
    }
    if(argc!=2)return 2;
    HWND root=CreateWindowExW(WS_EX_NOACTIVATE,c.lpszClassName,L"",WS_OVERLAPPED,0,0,100,100,0,0,c.hInstance,0);
    HMODULE dll=LoadLibraryW(L"AxClickTrace.dll"); if(!dll)return 3;
    auto start=(int(__cdecl*)(HWND,DWORD,int))GetProcAddress(dll,"AxTraceStart");
    auto add=(int(__cdecl*)(HWND))GetProcAddress(dll,"AxTraceAddWindow");
    auto drain=(int(__cdecl*)(Row*,int))GetProcAddress(dll,"AxTraceDrain");
    auto status=(void(__cdecl*)(Status*))GetProcAddress(dll,"AxTraceStatus");
    auto stop=(void(__cdecl*)())GetProcAddress(dll,"AxTraceStop");
    bool passed=root&&start&&add&&drain&&status&&stop;
    wchar_t module[MAX_PATH],command[MAX_PATH+100];GetModuleFileNameW(0,module,MAX_PATH);
    _snwprintf_s(command,_countof(command),_TRUNCATE,L"\"%s\" --child %llu",module,(unsigned long long)(UINT_PTR)root);
    STARTUPINFOW si={};si.cb=sizeof(si);si.dwFlags=STARTF_USESHOWWINDOW;si.wShowWindow=SW_HIDE;PROCESS_INFORMATION pi={};
    passed=passed&&CreateProcessW(module,command,0,0,FALSE,0,0,0,&si,&pi);
    for(int i=0;i<200&&!childWindow;++i){Pump();Sleep(5);}
    passed=passed&&childWindow;
    int errStart=passed?start(root,60000,0):-1, errRoot=errStart==0?add(root):-1, errChild=errStart==0?add(childWindow):-1;
    passed=passed&&errStart==0&&errRoot==0&&errChild==0;
    // Sent/posted control messages test transport, never physical click delivery.
    SendMessageW(childWindow,WM_CANCELMODE,0,0);PostMessageW(childWindow,WM_CANCELMODE,0,0);
    for(int i=0;i<30;++i){Pump();Sleep(2);}
    Row buffer[512];int amount;bool foreignBefore=false,foreignAfter=false,foreignQueue=false;
    while((amount=drain(buffer,512))>0)for(int i=0;i<amount;++i)if(buffer[i].pid==pi.dwProcessId&&buffer[i].message==WM_CANCELMODE){
        foreignBefore|=buffer[i].layer==3;foreignAfter|=buffer[i].layer==4;foreignQueue|=buffer[i].layer==2;
    }
    passed=passed&&foreignBefore&&foreignAfter&&foreignQueue;
    for(int i=0;i<10000;++i)SendMessageW(root,WM_CANCELMODE,0,0);
    Status full={};status(&full);passed=passed&&full.count==4096&&full.overflow>0;
    int total=0;while((amount=drain(buffer,512))>0)total+=amount;
    Status empty={};status(&empty);passed=passed&&total==4096&&empty.count==0;
    stop();
    DWORD baseline=0,after=0;GetProcessHandleCount(GetCurrentProcess(),&baseline);
    for(int i=0;i<100;++i){if(start(root,1000,0)!=0||add(root)!=0)passed=false;stop();}
    GetProcessHandleCount(GetCurrentProcess(),&after);passed=passed&&after<=baseline+2;
    int expiryStart=start(root,100,0);add(root);Sleep(300);Status expired={};status(&expired);
    passed=passed&&expiryStart==0&&!expired.active&&!expired.hooks;stop();
    FILE* output=0;fopen_s(&output,argv[1],"w");if(output){
        fprintf(output,"{\"passed\":%s,\"rowBytes\":%llu,\"statusBytes\":%llu,\"crossProcessBefore\":%s,\"crossProcessAfter\":%s,\"crossProcessQueue\":%s,\"overflow\":%lld,\"drained\":%d,\"capacity\":%d,\"handlesBefore\":%lu,\"handlesAfter100Cycles\":%lu,\"deadlineHooks\":%d,\"maxCallbackMicroseconds\":%.3f,\"physicalInputTest\":false}",passed?"true":"false",(unsigned long long)sizeof(Row),(unsigned long long)sizeof(Status),foreignBefore?"true":"false",foreignAfter?"true":"false",foreignQueue?"true":"false",full.overflow,total,full.capacity,baseline,after,expired.hooks,full.frequency?full.maxCost*1e6/full.frequency:0);
        fclose(output);
    }
    if(childWindow)PostMessageW(childWindow,WM_CLOSE,0,0);
    if(pi.hProcess){if(WaitForSingleObject(pi.hProcess,2000)!=WAIT_OBJECT_0)TerminateProcess(pi.hProcess,1);CloseHandle(pi.hProcess);CloseHandle(pi.hThread);}
    DestroyWindow(root);return passed?0:1;
}
