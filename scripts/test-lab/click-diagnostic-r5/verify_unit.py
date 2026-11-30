"""Run unchanged ownership/protocol tests with diagnostic-edition captions."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]
STAGE = ROOT / 'build/click-diagnostic-0.23.49-r5'
OUT = ROOT / 'outputs/ax-click-diagnostic-0.23.49-r5'
sys.path.insert(0, str(STAGE))
source = STAGE / 'tests/test_workspace_native_window.py'
text = source.read_text(encoding='utf-8-sig')
# These two inherited tests assert the normal edition's display name. Adapt
# only the expected caption; exercise the diagnostic implementation unchanged.
replacements = {
    "native.theme.assert_called_once_with('owned', 'AX Workspace')":
    "native.theme.assert_called_once_with('owned', 'AX Workspace 클릭 점검')",
    "native.visibility.assert_called_once_with('owned', 'AX Workspace', show=True)":
    "native.visibility.assert_called_once_with('owned', 'AX Workspace 클릭 점검', show=True)",
}
for before, after in replacements.items():
    assert text.count(before) == 1, 'Unexpected ownership fixture'
    text = text.replace(before, after)
adapted = OUT / 'diagnostic_ownership_tests.py'
adapted.write_text(text, encoding='utf-8')
spec = importlib.util.spec_from_file_location('diagnostic_ownership_tests', adapted)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
suite = unittest.TestSuite([
    unittest.defaultTestLoader.loadTestsFromModule(module),
    unittest.defaultTestLoader.loadTestsFromName('tests.test_workspace_attention'),
])
with (OUT / 'unit-tests.txt').open('w', encoding='utf-8') as stream:
    result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
report = {'passed': result.wasSuccessful(), 'tests': result.testsRun,
          'failures': len(result.failures), 'errors': len(result.errors),
          'skipped': len(result.skipped),
          'fixtureAdjustment': 'Two normal-edition caption expectations changed to the diagnostic edition caption; product modules unchanged',
          'sourceSha256': hashlib.sha256(source.read_bytes()).hexdigest()}
(OUT / 'unit-verification.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report))
raise SystemExit(0 if result.wasSuccessful() else 1)
