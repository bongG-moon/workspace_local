"""Compile the actual pure C# predicates; never instantiate a window or send input."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'scripts/test-lab/product-short-click-native.cs'


def method(source, signature):
    start = source.index(signature)
    opening = source.index('{', start)
    depth = 1
    index = opening + 1
    while depth:
        depth += (source[index] == '{') - (source[index] == '}')
        index += 1
    return source[start:index]


@unittest.skipUnless(os.name == 'nt', 'Uses the existing .NET Framework compiler')
class DragEventContractTests(unittest.TestCase):
    def test_accept_reject_cancel_and_repeat_boundaries(self):
        source = SOURCE.read_text(encoding='utf-8-sig')
        methods = '\n'.join(method(source, signature) for signature in (
            'static string ExpectedGestureOutcome(', 'static bool DragEventContract(',
            'static int ParseRegressionRepeats('))
        program = '''using System;using System.IO;using System.Collections.Generic;
class Contract {
METHODS
static int count;
static void Check(bool value){if(!value)throw new Exception("Contract assertion "+count);count++;}
static bool Rejected(object value,bool enabled=true,string key=null){
var config=new Dictionary<string,object>{{"regressionRepeats",value}};
try{ParseRegressionRepeats(config,enabled,key);return false;}catch(InvalidDataException){return true;}}
static void Main(){
Check(ExpectedGestureOutcome("selected_text_internal_drag",false)=="rejected_noneditable_drop");
Check(ExpectedGestureOutcome("link_internal_drag",true)=="accepted_internal_copy_noop_drop");
Check(ExpectedGestureOutcome("custom_mime_internal_drop",false)=="accepted_custom_mime_drop");
Check(ExpectedGestureOutcome("native_html_drag_escape",true)=="escape_cancel_without_drop");
foreach(string kind in new[]{"accepted_internal_copy_noop_drop","accepted_custom_mime_drop"}){
Check(DragEventContract(kind,1,1,1,false));Check(!DragEventContract(kind,1,0,1,false));
Check(!DragEventContract(kind,1,1,0,false));Check(!DragEventContract(kind,1,2,1,false));}
Check(DragEventContract("rejected_noneditable_drop",1,0,1,false));
Check(!DragEventContract("rejected_noneditable_drop",1,1,1,false));
Check(!DragEventContract("rejected_noneditable_drop",1,0,0,false));
Check(DragEventContract("escape_cancel_without_drop",1,0,1,true));
Check(!DragEventContract("escape_cancel_without_drop",1,0,0,true));
Check(!DragEventContract("escape_cancel_without_drop",1,1,1,true));
Check(!DragEventContract("escape_cancel_without_drop",1,0,1,false));
Check(ParseRegressionRepeats(new Dictionary<string,object>(),false,null)==1);
Check(ParseRegressionRepeats(new Dictionary<string,object>{{"regressionRepeats",3}},true,null)==3);
foreach(object bad in new object[]{0,4,true,"2",1.5,null})Check(Rejected(bad));
Check(Rejected(2,false));Check(Rejected(2,true,"Escape"));
Console.WriteLine(count+" pure C# boundaries passed");}}
'''.replace('METHODS', methods)
        with tempfile.TemporaryDirectory(dir=ROOT / 'build') as directory:
            folder = Path(directory)
            path, exe = folder / 'Contract.cs', folder / 'Contract.exe'
            path.write_text(program, encoding='utf-8')
            compiler = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
            compiled = subprocess.run([str(compiler), '/nologo', '/target:exe', '/out:' + str(exe), str(path)],
                                      capture_output=True, text=True, timeout=30)
            self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            checked = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
            self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
            self.assertIn('29 pure C# boundaries passed', checked.stdout)


if __name__ == '__main__':
    unittest.main()
