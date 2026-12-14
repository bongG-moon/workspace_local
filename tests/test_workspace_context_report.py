"""Bounded /context report parsing, independent of model and category names."""
import unittest

from local_app.context_report import parse_context_header, parse_context_report


class ContextReportTests(unittest.TestCase):
    def test_workspace_total_before_unrelated_category_and_tool_counts(self):
        header = 'Context Usage\nModel: example-model[1m]  \n\nTokens: 16.7k / 220k (8%)\n\n'
        rows = 'Estimated usage by category\nFree space\t174.3k\t79.2%\nAutocompact buffer\t29k\t13.2%\n'
        self.assertEqual(parse_context_report(header + rows * 5000), (16700, 220000))

    def test_markdown_and_local_command_wrapper(self):
        report = ('<local-command-stdout>## Context Usage\r\n\r\n**Model:** EXAMPLE\r\n'
                  '**Tokens:** 16,400 / 220,000 (7%)</local-command-stdout>')
        self.assertEqual(parse_context_report(report), (16400, 220000))
        self.assertEqual(parse_context_header(report), ('EXAMPLE', 16400, 220000))

    def test_model_is_bounded_and_only_read_from_the_header(self):
        text = 'Context Usage\nTokens: 16.7k / 220k (8%)\nModel: unrelated'
        self.assertEqual(parse_context_header(text), ('', 16700, 220000))
        self.assertIsNone(parse_context_header('Context Usage\nModel: ' + 'a' * 257 + '\nTokens: 1 / 2 (50%)'))

    def test_model_agnostic_units(self):
        for total, expected in [
            ('800K/1M (80%)', (800000, 1000000)),
            ('1.25m / 2.5M (50.0%)', (1250000, 2500000)),
            ('12 / 200k (<1%)', (12, 200000)),
            ('0 / 50,000 tokens (0%)', (0, 50000)),
            ('200k / 200k (100%)', (200000, 200000)),
        ]:
            with self.subTest(total=total):
                self.assertEqual(parse_context_report('# Context usage\n- **Tokens**: ' + total), expected)

    def test_misleading_headers_and_missing_total(self):
        for source in [
            None, b'Context Usage', 'Tokens: 16.7k / 220k (8%)',
            'Quoted text\n## Context Usage\nTokens: 1k / 2k (50%)',
            'Context Usage\nModel: Test\n| Category | Tokens |\nTokens: 1k / 2k (50%)',
            'Context Usage\nModel: Test\nFree space: 174.3k (79.2%)',
            'Context Usage\n' + ' ' * 5000 + 'Tokens: 1k / 2k (50%)',
        ]:
            with self.subTest(source=str(source)[:40]):
                self.assertIsNone(parse_context_report(source))

    def test_invalid_counts_and_inconsistent_percentage(self):
        for total in [
            '2 / 1 (100%)', '0 / 0 (0%)', '-1 / 100 (0%)', '0.01 / 1 (1%)',
            '100 / 2,00 (50%)', '1 / 3000m (0%)', '2e3 / 4k (50%)',
            '400 / 500 (8%)', '50 / 100 (<1%)', '100 / 100 (101%)', '1k / 2k (50%) other',
        ]:
            with self.subTest(total=total):
                self.assertIsNone(parse_context_report('## Context Usage\nTokens: ' + total))
