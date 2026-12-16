using System;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Automation;

// A second, independent probe in a throwaway demo. No global mouse movement,
// SendInput, key hooks, changing the foreground window, or touching another window.
internal sealed class TrialInput
{
    [StructLayout(LayoutKind.Sequential)] struct Point {public int X, Y;}
    [DllImport("user32.dll")] static extern IntPtr WindowFromPhysicalPoint(Point point);
    [DllImport("user32.dll")] static extern bool ScreenToClient(IntPtr window,ref Point point);
    [DllImport("user32.dll")] static extern bool IsChild(IntPtr parent,IntPtr child);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder buffer,int n);
    [DllImport("user32.dll")] static extern int GetWindowThreadProcessId(IntPtr window,out int pid);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern bool PostMessage(IntPtr window,int message,IntPtr w,IntPtr l);

    readonly IntPtr main,target;
    readonly Func<bool> valid;
    readonly Point screen,client;
    readonly int thread,pid;

    internal TrialInput(IntPtr main,AutomationElement button,Func<bool> valid) {
        this.main=main;this.valid=valid;
        var bounds=button.Current.BoundingRectangle;
        if(bounds.IsEmpty)throw new InvalidOperationException();
        screen=new Point {X=(int)(bounds.Left+bounds.Width*0.5),Y=(int)(bounds.Top+bounds.Height*0.5)};
        target=WindowFromPhysicalPoint(screen);
        var name=new StringBuilder(100);
        if(target==IntPtr.Zero || GetClassName(target,name,100)<1 || (name.ToString()!="Chrome_RenderWidgetHostHWND" && name.ToString()!="Chrome_WidgetWin_0"))
            throw new InvalidOperationException();
        thread=GetWindowThreadProcessId(target,out pid);
        Point local=screen;
        if(!ScreenToClient(target,ref local) || local.X<0 || local.Y<0)throw new InvalidOperationException();
        client=local;
    }
    void Post(int msg,int arg,int param){
        int owner;
        if(!valid() || !IsChild(main,target) || GetWindowThreadProcessId(target,out owner)!=thread ||
            owner!=pid || thread==0 || !PostMessage(target,msg,new IntPtr(arg),new IntPtr(param)))throw new InvalidOperationException();
    }
    static int Pack(Point p){return (p.Y<<16)|(p.X&65535);}
    internal bool Foreground {get{return GetForegroundWindow()==main;}}
    internal void Click(int hold){
        if(WindowFromPhysicalPoint(screen)!=target)throw new InvalidOperationException();
        Post(0x201,1,Pack(client)); // WM_LBUTTONDOWN
        try {Thread.Sleep(hold);}
        finally {Post(0x202,0,Pack(client));}
    }
    internal void Character(){
        if(WindowFromPhysicalPoint(screen)!=target)throw new InvalidOperationException();
        Post(0x102,'A',0x1e0001);
    }
    internal void Key(int key,int scan) {
        if(WindowFromPhysicalPoint(screen)!=target)throw new InvalidOperationException();
        Post(0x100,key,(scan<<16)|1);
        Post(0x101,key,unchecked((int)0xc0000001)|(scan<<16));
    }
    internal void Zoom(int direction){
        if(WindowFromPhysicalPoint(screen)!=target)throw new InvalidOperationException();
        Post(0x20a,(direction*120<<16)|8,Pack(screen));
    }
}
