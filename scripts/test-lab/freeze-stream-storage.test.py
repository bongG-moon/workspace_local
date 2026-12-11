"""Fixture report-storage regressions; does not start an app or inject input."""
import concurrent.futures
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('freeze_stream_fixture',HERE/'freeze-stream-app.py')
fixture=importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


class ObservationStorageTests(unittest.TestCase):
    def test_concurrent_complete_json_without_temporary_collision(self):
        with tempfile.TemporaryDirectory(prefix='freeze-storage-',dir=fixture.ROOT/'build') as folder:
            target=Path(folder)/'status.json'
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                results=list(pool.map(lambda n: fixture.save(target,{'n':n,'padding':'x'*4000}),range(80)))
            self.assertTrue(all(results))
            self.assertIn(json.loads(target.read_text())['n'],range(80))
            self.assertEqual(list(Path(folder).glob('*.tmp')),[])

    def test_short_reader_lock_retries_then_succeeds(self):
        original=Path.replace
        calls=[]
        def replacement(path,target):
            calls.append(path)
            if len(calls)<3:raise PermissionError('fixture simulated reader lock')
            return original(path,target)
        with tempfile.TemporaryDirectory(prefix='freeze-storage-',dir=fixture.ROOT/'build') as folder:
            target=Path(folder)/'status.json'
            with patch.object(Path,'replace',replacement),patch.object(fixture.time,'sleep'):
                self.assertTrue(fixture.save(target,{'done':True}))
            self.assertEqual(len(calls),3)
            self.assertTrue(json.loads(target.read_text())['done'])

    def test_permanent_lock_retains_last_report_without_raising(self):
        with tempfile.TemporaryDirectory(prefix='freeze-storage-',dir=fixture.ROOT/'build') as folder:
            target=Path(folder)/'status.json'
            target.write_text('{"old":true}',encoding='utf-8')
            before=fixture._SAVE_STATUS['failures']
            with patch.object(Path,'replace',side_effect=PermissionError('fixture reader lock')) as replacement,patch.object(fixture.time,'sleep'):
                self.assertFalse(fixture.save(target,{'new':True}))
            self.assertEqual(replacement.call_count,6)
            self.assertEqual(fixture._SAVE_STATUS['failures'],before+1)
            self.assertEqual(json.loads(target.read_text()),{'old':True})
            self.assertTrue(fixture.save(target,{'recovered':True}))


if __name__=='__main__':unittest.main()
