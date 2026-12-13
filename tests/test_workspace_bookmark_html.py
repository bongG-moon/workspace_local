"""Inert extraction of bookmarked HTML reports, including large font embeds."""
from __future__ import annotations

from io import BytesIO
import unittest
from unittest.mock import patch

from local_app import bookmark_html as html


class BookmarkHtmlTests(unittest.TestCase):
    def test_visible_text_not_paths_scripts_or_styles(self):
        report = """<!doctype html><html><head>
        <title>title</title><style>ignore</style></head><body>
        <h1>불량 &amp; 재검사</h1><p>수량 <b>12</b>개</p>
        <img src="ignore" onerror="ignore"><a href="file:///ignore">자료</a>
        <script>document.write("ignore");</script><iframe src="ignore">ignore</iframe>
        <template><b>ignore</b></template><div hidden><div>ignore</div>ignore</div>
        <p aria-hidden="true">ignore</p><span style="display: none">ignore</span>
        <table><tr><th>재고</th><th>주문</th></tr><tr><td>9</td><td>2</td></tr></table>
        <details><summary>분기 A</summary><p>입력 근거</p></details></body></html>"""
        stream = BytesIO(report.encode())
        text, partial = html.extract(stream)
        self.assertFalse(partial)
        self.assertFalse(stream.closed)
        self.assertEqual(text, '불량 & 재검사\n수량 12개\n자료\n재고\t주문\n9\t2\n분기 A\n입력 근거')

    def test_embedded_font_larger_than_chat_text_limit_and_split_closing_tag(self):
        class CheckedStream(BytesIO):
            largest = 0

            def read(self, size=-1):
                if size < 0:
                    raise AssertionError('Unbounded read')
                self.largest = max(size, self.largest)
                return super().read(size)

        for name in ('style', 'script'):
            start = '<' + name + '>'
            count = 240 * html._CHUNK - len(start) - 4
            body = start + 'A' * count + '</' + name + '><main>판정 결과</main>'
            stream = CheckedStream(body.encode())
            self.assertEqual(html.extract(stream), ('판정 결과', False))
            self.assertLessEqual(stream.largest, html._CHUNK)

    def test_json_graph_only_and_never_javascript(self):
        page = b'''<script>const nodes = ["ignore"];</script>
            <script type="application/json">{"nodes":[1],"links":[2],"other":"ignore"}</script>
            <script type="application/json">{"private":"ignore"}</script>
            <script type="application/json" src="remote">{"nodes":["ignore"]}</script>
            <script type="application/json">{"nodes":[NaN]}</script>
            <script type="application/json">var ignored = {}</script>'''
        self.assertEqual(html.extract(BytesIO(page)), ('{"nodes":[1],"links":[2]}', False))

    def test_oversized_json_is_ignored_not_shown_as_raw_text(self):
        page = (b'<script type="application/json">{"nodes":["' + b'x' * 100_000
                + b'"]}</script><main>result</main>')
        self.assertEqual(html.extract(BytesIO(page)), ('result', False))

    def test_exact_length_and_decoding(self):
        for encoding in ['utf-8', 'utf-8-sig', 'utf-16', 'cp949']:
            page = BytesIO('<p>선택한 결과</p>'.encode(encoding))
            self.assertEqual(html.extract(page, 6), ('선택한 결과', False), encoding)
            self.assertEqual(html.extract(page, 5), ('선택한 결', True), encoding)
            self.assertEqual(html.extract(page, 3), ('선택한', True), encoding)
        data = BytesIO(('보충' * 2100).encode('utf-8'))
        self.assertEqual(html.extract(data), ('보충' * 2000, True))

    def test_multibyte_at_chunk_boundary_and_markup_split(self):
        with patch.object(html, '_CHUNK', 16):
            page = BytesIO(('<p>' + '한글' * 400 + ' &amp; &#97;</p>').encode())
            self.assertEqual(html.extract(page), ('한글' * 400 + ' & a', False))

    def test_binary_or_oversized_input_rejected(self):
        with self.assertRaises(ValueError):
            html.extract(BytesIO(b'<p>\0binary</p>'))
        with patch.object(html, 'MAX_BYTES', 15), self.assertRaises(ValueError):
            html.extract(BytesIO(b'ok' * 8))
        with self.assertRaises(ValueError):
            html.extract(BytesIO(b'<a href="' + b'x' * 100_000))
        with self.assertRaises(ValueError):
            html.extract(BytesIO(b'<html></html>'), 0)
