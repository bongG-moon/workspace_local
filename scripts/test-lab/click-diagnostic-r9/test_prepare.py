"""Diagnostic routing evidence must describe the initialized host, not an assumed default."""
import importlib.util
from pathlib import Path
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('r9_routing_prepare', HERE / 'prepare.py')
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)


class RoutingEvidenceTests(unittest.TestCase):
    def setUp(self):
        source = (prepare.ROOT / 'deploy/Workspace.Desktop.cs').read_text(encoding='utf-8-sig')
        self.host = prepare.instrument_host(source.replace('\r\n', '\n'))
        self.trace = (HERE / 'ClickTraceSession.cs').read_text(encoding='utf-8')

    def test_actual_applied_requested_and_fallback_are_observed(self):
        for field in ('hostInputProcessingApplied', 'hostInputProcessing', 'inputRoutingFallback'):
            self.assertIn('GetField("' + field + '", routingFlags)', self.trace)
        self.assertIn('hostInputProcessing=routingApplied, hostInputProcessingRequested=routingRequested, inputRoutingFallback=routingFallback,', self.trace)
        self.assertIn('routingAppliedField.GetValue(host)', self.trace)
        self.assertNotIn('AX_WORKSPACE_INPUT_COMPATIBILITY', self.trace)

    def test_missing_field_is_unknown_not_assumed_false(self):
        self.assertIn('bool? routingApplied =', self.trace)
        self.assertIn('(bool?)routingAppliedField.GetValue(host) : null;', self.trace)
        self.assertIn('appliedObserved=routingApplied.HasValue', self.trace)
        self.assertIn('fallbackObserved=routingFallbackObserved', self.trace)

    def test_versions_are_emitted_once_in_common_start(self):
        start = self.trace.split('Emit(new {kind="start",', 1)[1].split('RegisterRaw();', 1)[0]
        for name in ('hostInputProcessing=', 'hostInputProcessingRequested=', 'inputRoutingFallback=',
                     'osVersion=', 'sdkVersion=', 'runtime='):
            with self.subTest(name=name):
                self.assertEqual(start.count(name), 1)

    def test_attachment_follows_controller_initialization_and_keeps_title(self):
        self.assertLess(self.host.index('hostInputProcessingApplied = controllerOptions.AllowHostInputProcessing;'),
                        self.host.index('clickTrace = await ClickTraceSession.Attach(this, view);'))
        self.assertNotRegex(self.host, r'\bhost\s*\.\s*Text\s*(?:\+=|=)')
        self.assertEqual(self.host.count('        Text = "AX Workspace";'), 1)

    def test_environment_records_precise_versions_without_user_data(self):
        for name in ('ProductName', 'EditionID', 'DisplayVersion', 'CurrentBuild', 'UBR', 'Version', 'Release'):
            self.assertIn('"' + name + '"', self.trace)
        self.assertIn('RegistryView.Registry64', self.trace)
        self.assertIn('machine.OpenSubKey(path, false)', self.trace)
        self.assertIn('status = "read_failed"', self.trace)
        self.assertIn('fullBuild=fullBuild', self.trace)
        self.assertIn('fileVersion=fileVersion', self.trace)
        self.assertNotIn('RegisteredOwner', self.trace)
        self.assertNotIn('RegisteredOrganization', self.trace)


if __name__ == '__main__':
    unittest.main()
