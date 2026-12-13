"""Answer links do not scan folders or broaden the source workspace."""
from pathlib import Path, PurePosixPath, PureWindowsPath
import unittest
from unittest.mock import patch

from local_app.bookmark_links import MAX_LINKS, MAX_TEXT, linked_results


class BookmarkLinkTests(unittest.TestCase):
    def test_unicode_angled_results_and_duplicate_relative_link(self):
        root = PureWindowsPath(r'C:\예시 폴더\한글 업무')
        run = root / 'work-context-catalog' / 'outputs' / 'run-20260101-120000-000001'
        html, doc = run / '업무현황.html', run / '업무자산.md'
        text = (f'- [업무현황.html](<{html.as_posix()}>)\n'
                f'- [업무자산.md](<{doc.as_posix()}>)\n'
                f'[결과]({html.relative_to(root)})')
        self.assertEqual(linked_results(text, root), [html, doc])

    def test_decoding_parentheses_and_lexical_only(self):
        root = Path.cwd()
        with patch.object(Path, 'stat', side_effect=AssertionError('unexpected stat')), \
                patch.object(Path, 'open', side_effect=AssertionError('unexpected file access')):
            text = '[`a`](out/월별 보고서 (2).md) [b](<data/%ED%95%9C%20%EB%AF%B8.csv>)'
            self.assertEqual(linked_results(text, root), [root/'out/월별 보고서 (2).md', root/'data/한 미.csv'])

    def test_unsafe_or_malformed_destinations(self):
        for root in (PurePosixPath('/work'), PureWindowsPath('C:/work')):
            for dest in [r'\\host\file.md', r'\\?\C:\work\file.md', '//host/foo.md', '%2F%2Fhost/a.txt',
                         'C:local.txt', 'C:/work2/a.md', 'D:/work/a.md', '/other/work/test.md', 'file:///work/a.md',
                         'http://evil/a.md', 'mailto:test@a.md', 'data:text/plain,x.md', 'a.md:stream',
                         'a/../b.md', './text.md', '.secret.md', 'a/%2e%2e%5cb.md', '../b.md', 'x%00.md',
                         'a/%3astream.md', '.config/note.md', 'a%EF.md', '%.md', 'a?b.md', 'a#b.md',
                         'foo//a.md', '<a.md', 'a.md>', 'b.md "title"', 'a/(b.md', 'x%0ay.md', 'a. /b.md', '\ud800.md']:
                with self.subTest(dest=dest, root=root):
                    self.assertEqual(linked_results(f'[a]({dest})', root), [])
        self.assertEqual(linked_results('[a](a.md)', Path('relative')), [])

    def test_excludes_inline_code_fences_images_and_bare_names(self):
        root = PurePosixPath('/work')
        text = ('/work/bare.md\n![image](a.md) \\[escaped](b.md)\n'
                '    [indented](skip.md)\n~~~python\n[fenced](a.md)\n~~~\n'
                '> ```md\n> [quoted](a.md)\n> ```\n'
                '`[inline](b.md)` [site](https://host/[a](leak.md)) [ok](<out/result.md>)')
        self.assertEqual(linked_results(text, root), [root/'out/result.md'])

    def test_bounds(self):
        root = PurePosixPath('/work')
        text = ' '.join(f'[x]({i}.md)' for i in range(100))
        self.assertEqual(len(linked_results(text, root)), MAX_LINKS)
        self.assertEqual(linked_results('x' * MAX_TEXT + '[a](skip.md)', root), [])
        self.assertEqual(linked_results('[a](' + 'a' * 4096 + '.md)', root), [])
