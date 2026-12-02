// Console-only option, ABI and serialization checks. Never creates a native window.
using System;
using System.Runtime.InteropServices;
using System.Web.Script.Serialization;

internal static class KeyBoundaryManagedSelfTest
{
    private static void Require(bool value) { if (!value) throw new InvalidOperationException("Key boundary contract failed"); }
    public static int Main()
    {
        Require(Marshal.SizeOf(typeof(ClickTraceSession.Row)) == 88);
        Require(!ClickTraceSession.ReadKeyBoundaryOption(null));
        Require(!ClickTraceSession.ReadKeyBoundaryOption("0"));
        Require(ClickTraceSession.ReadKeyBoundaryOption("1"));
        int rejected = 0;
        foreach (string value in new[] { "", "true", "TRUE", "1 ", " 1", "2", "false" }) {
            try { ClickTraceSession.ReadKeyBoundaryOption(value); }
            catch (InvalidOperationException) { rejected++; }
        }
        Require(rejected == 7);
        const string marker = "/*AX_CLICK_TRACE_KEYS*/false";
        Require(ClickTraceSession.BuildAuditScript("const enabled=" + marker + ";", true) == "const enabled=true;");
        Require(ClickTraceSession.BuildAuditScript(marker, false) == "false");
        int markerErrors = 0;
        foreach (string source in new[] { "missing", marker + marker }) {
            try { ClickTraceSession.BuildAuditScript(source, true); }
            catch (InvalidOperationException) { markerErrors++; }
        }
        Require(markerErrors == 2);
        var row = new ClickTraceSession.Row { layer = 4, message = 0x87, flags = 0x40000301u | (0x2004u << 16) };
        Require(row.keyBoundaryName == "Enter" && row.dialogCodeResult == 0x2004u);
        var serializer = new JavaScriptSerializer();
        string json = serializer.Serialize(row);
        Require(json.Contains("\"keyBoundaryName\":\"Enter\"") && json.Contains("\"dialogCodeResult\":8196"));
        row.layer = 2; Require(row.dialogCodeResult == null);
        row.message = 0x201; Require(row.keyBoundaryName == null && row.dialogCodeResult == null);
        row.message = 0x100; row.flags = 0x40000201; Require(row.keyBoundaryName == "Shift");
        row.flags = 0; Require(row.keyBoundaryName == null);
        Console.WriteLine("{\"passed\":true,\"rowBytes\":88,\"invalidOptionsRejected\":7,\"invalidMarkersRejected\":2,\"computedFieldsSerialized\":true,\"windowsCreated\":0,\"inputSent\":false}");
        return 0;
    }
}
