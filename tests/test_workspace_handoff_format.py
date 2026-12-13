"""Only the verified model text may contain a small wrapper around a summary."""
import json
import unittest

from local_app.task_handoff import format_summary


class HandoffFormatTests(unittest.TestCase):
    def setUp(self):
        self.value = dict(progress=['초안 {v1} 작성'], decisions=[], remaining=['표 [2] 확인'])
        self.raw = json.dumps(self.value, ensure_ascii=False, indent=2)

    def test_incidental_prose_is_not_forwarded(self):
        expected = format_summary(self.raw)
        for wrapped in (
            'Here is the summary:\n' + self.raw,
            '요청하신 인계문입니다 ' + self.raw + '\n이상입니다.',
            '\ufeff인계문을 정리했습니다.\r\n\r\n```JSON\r\n' + self.raw + '\r\n```\n완료했습니다!',
            '```\n' + self.raw + '\n```',
            self.raw + '\n요약을 마쳤습니다.',
        ):
            with self.subTest(wrapper=wrapped):
                self.assertEqual(format_summary(wrapped), expected)

    def test_no_ambiguous_or_partial_objects(self):
        for invalid in (
            self.raw + '\n' + self.raw,
            '{}\n' + self.raw,
            '[' + self.raw + ']',
            '[]\n' + self.raw,
            '{"summary":' + self.raw + '}',
            '{"progress":[],' + self.raw[1:],
            '{"progress": ["a"], "decisions": [], "remaining": [}',
            '```json\n' + self.raw,
            '```python\n' + self.raw + '\n```',
            self.raw + '\n```',
            'a' * 241 + self.raw,
            'first\nsecond\n' + self.raw,
            self.raw + '\n제목만 있는 뒷부분',
            '[' * 2000 + self.raw + ']' * 2000,
            '{"progress":' + '[' * 2000 + ']' * 2000 + '}',
            '', None,
        ):
            with self.subTest(wrapper=str(invalid)[:30]), self.assertRaises(ValueError):
                format_summary(invalid)

    def test_prose_does_not_relax_fields_or_disable_redaction(self):
        for changes in (
            dict(extra=[]), dict(progress='wrong'), dict(decisions=[1]),
            dict(remaining=['x'] * 7), dict(progress=['x' * 241]),
            dict(progress=['one\ntwo']), dict(remaining=[' ']),
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                format_summary('Here is the summary:\n' + json.dumps({**self.value, **changes}))
        note = format_summary('note\n' + json.dumps({**self.value, 'progress': ['token=abcdefgh123456']}))
        self.assertNotIn('abcdefgh123456', note)
        self.assertIn('표 [2] 확인', note)
