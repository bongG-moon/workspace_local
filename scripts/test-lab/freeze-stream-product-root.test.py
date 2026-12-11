"""Product-root isolation checks; never starts an app or injects input."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('freeze_stream_fixture', HERE / 'freeze-stream-app.py')
fixture = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fixture)


class ProductRootTests(unittest.TestCase):
    def probe(self, root, preloaded=None):
        script = '''
import importlib.util, json, pathlib, sys
spec = importlib.util.spec_from_file_location('fixture', sys.argv[1])
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
if sys.argv[3]:
    sys.path.insert(0, sys.argv[3])
    import local_app
root = fixture.activate_product_root(pathlib.Path(sys.argv[2]))
import local_app.server, local_app.native_window, local_app.tray, local_app.attention
print(json.dumps({'root':str(root),'assets':str(local_app.server.ASSETS),
                  'modules':fixture.imported_product_modules(root),
                  'noBytecode':sys.dont_write_bytecode}))
'''
        return subprocess.run([sys.executable, '-B', '-c', script, str(HERE / 'freeze-stream-app.py'),
                               str(root), str(preloaded or '')], capture_output=True, text=True,
                              encoding='utf-8', check=False)

    def make_root(self, folder, name):
        root = folder / name
        for relative in ('local_app/__init__.py', *fixture.SOURCE_FILES):
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('', encoding='utf-8')
        (root / 'local_app/server.py').write_text(
            'from pathlib import Path\nASSETS = Path(__file__).parent / "web"\n', encoding='utf-8')
        (root / 'local_app/attention.py').write_text('', encoding='utf-8')
        return root

    def test_default_repository_imports_and_assets_stay_in_default_root(self):
        self.assertEqual(fixture.product_root(), fixture.ROOT)
        result = self.probe(fixture.ROOT)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(Path(data['assets']).resolve(), fixture.ROOT / 'local_app/web')
        self.assertTrue(data['noBytecode'])
        self.assertGreater(len(data['modules']), 4)
        self.assertTrue(all(Path(path).is_relative_to(fixture.ROOT) for path in data['modules'].values()))

    def test_alternate_root_is_not_mixed_with_default_package_or_assets(self):
        with tempfile.TemporaryDirectory(prefix='freeze-root-', dir=fixture.ROOT / 'build') as folder:
            root = self.make_root(Path(folder), 'selected')
            result = self.probe(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            self.assertEqual(Path(data['assets']), root / 'local_app/web')
            self.assertTrue(all(Path(path).is_relative_to(root) for path in data['modules'].values()))
            self.assertFalse(list(root.rglob('__pycache__')))

    def test_preloaded_competing_package_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix='freeze-root-', dir=fixture.ROOT / 'build') as folder:
            selected = self.make_root(Path(folder), 'selected')
            competing = self.make_root(Path(folder), 'competing')
            result = self.probe(selected, competing)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('different local_app package is already loaded', result.stderr)

    def test_alternate_root_baseline_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix='freeze-root-', dir=fixture.ROOT / 'build') as folder:
            root = self.make_root(Path(folder), 'selected')
            with self.assertRaisesRegex(ValueError, '--baseline'):
                fixture.product_root(root, baseline=True)
        self.assertEqual(fixture.product_root(baseline=True), fixture.ROOT)

    def test_host_built_from_another_root_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix='freeze-root-', dir=fixture.ROOT / 'build') as folder:
            root = self.make_root(Path(folder), 'selected')
            (Path(folder) / 'build-evidence.json').write_text(json.dumps({
                'productRoot': str(fixture.ROOT), 'sources': {}}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'do not match'):
                fixture.verify_build(Path(folder), root)

    def test_mark_records_case_time_without_product_input(self):
        status = {'phase': 'waiting', 'ticks': 3, 'target': 'chat'}
        fixture.add_case_mark(status, {'id': 'marker-1', 'caseId': 'sidebar-switch'})
        mark = status['marks'][0]
        self.assertEqual(mark['caseId'], 'sidebar-switch')
        self.assertEqual(mark['phase'], 'waiting')
        self.assertEqual(mark['ticks'], 3)
        self.assertGreater(mark['at'], 0)
        with self.assertRaises(ValueError):
            fixture.add_case_mark(status, {'id': 'marker-2', 'caseId': ''})


if __name__ == '__main__':
    unittest.main()
