"""Stage an explicitly selected input-routing trial without changing public r9."""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
R9 = HERE.parent / 'click-diagnostic-r9'
EDITION = 'input-compatibility-trial-2'
ROUTING_MODES = {'baseline': None, 'explicit-false': False, 'compatibility': True}
spec = importlib.util.spec_from_file_location('r9_prepare', R9 / 'prepare.py')
r9 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r9)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def instrument_trial(text):
    if 'private bool hostInputProcessingApplied;' not in text:
        raise ValueError('The reviewed compatibility option is missing from this source.')
    if text.count('        Text = "AX Workspace";') != 1:
        raise ValueError('The native window ownership title contract changed.')
    if text.count('hostInputProcessing=routingApplied, hostInputProcessingRequested=routingRequested, inputRoutingFallback=routingFallback,') != 1:
        raise ValueError('The common r9 actual-routing evidence contract changed.')
    text = r9.replace_once(text, '    private bool hostInputProcessingApplied;',
        '    private bool hostInputProcessingApplied;\n'
        '    private string inputTrialVariant, inputTrialCreationStatus;\n'
        '    private bool? inputTrialOptionReadback;')
    pattern = r'            hostInputProcessingApplied = false;\n            if \(hostInputProcessing\)\n.*?            else await view.EnsureCoreWebView2Async\(environment\);'
    blocks = list(re.finditer(pattern, text, re.S))
    if len(blocks) != 1 or 'controllerOptions.AllowHostInputProcessing = true;' not in blocks[0][0]:
        raise ValueError('The reviewed controller initialization contract changed.')
    replacement = '''            inputTrialVariant = Environment.GetEnvironmentVariable("AX_CLICK_INPUT_VARIANT") ?? "unset";
            bool? requestedOption;
            if (inputTrialVariant == "unset") requestedOption = null;
            else if (inputTrialVariant == "explicit-false") requestedOption = false;
            else if (inputTrialVariant == "explicit-true") requestedOption = true;
            else throw new InvalidOperationException("Invalid isolated input trial variant.");
            if (hostInputProcessing != (requestedOption == true))
                throw new InvalidOperationException("Trial launcher and host routing request disagree.");
            stage = "trial_controller_" + inputTrialVariant;
            inputTrialCreationStatus = "initializing";
            inputTrialOptionReadback = null;
            hostInputProcessingApplied = false;
            if (requestedOption.HasValue)
            {
                var controllerOptions = environment.CreateCoreWebView2ControllerOptions();
                controllerOptions.AllowHostInputProcessing = requestedOption.Value;
                bool readback = controllerOptions.AllowHostInputProcessing;
                if (readback != requestedOption.Value)
                    throw new InvalidOperationException("Trial input routing option readback mismatch.");
                await view.EnsureCoreWebView2Async(environment, controllerOptions);
                if (controllerOptions.AllowHostInputProcessing != requestedOption.Value)
                    throw new InvalidOperationException("Trial input routing option changed during creation.");
                inputTrialOptionReadback = readback;
                hostInputProcessingApplied = readback;
            }
            else await view.EnsureCoreWebView2Async(environment);
            inputTrialCreationStatus = "created";'''
    text = text[:blocks[0].start()] + replacement + text[blocks[0].end():]
    text = r9.replace_once(text,
        '        path = System.IO.Path.Combine(directory, "click-r9-"',
        '        var trialVariantField = host.GetType().GetField("inputTrialVariant", routingFlags);\n'
        '        var trialStatusField = host.GetType().GetField("inputTrialCreationStatus", routingFlags);\n'
        '        var trialReadbackField = host.GetType().GetField("inputTrialOptionReadback", routingFlags);\n'
        '        if (trialVariantField == null || trialStatusField == null || trialReadbackField == null)\n'
        '            throw new System.InvalidOperationException("Trial routing evidence is unavailable");\n'
        '        string trialVariant = (string)trialVariantField.GetValue(host);\n'
        '        string trialStatus = (string)trialStatusField.GetValue(host);\n'
        '        bool? trialReadback = (bool?)trialReadbackField.GetValue(host);\n'
        '        if (trialStatus != "created" || (trialVariant != "unset" && trialVariant != "explicit-false" && trialVariant != "explicit-true") ||\n'
        '            (trialVariant == "unset" ? trialReadback.HasValue : trialReadback != (trialVariant == "explicit-true")))\n'
        '            throw new System.InvalidOperationException("Trial controller creation evidence is inconsistent");\n'
        '        string trialMode = trialVariant == "unset" ? "baseline" : trialVariant == "explicit-false" ? "explicit-false" : "compatibility";\n'
        '        routingApplied = trialReadback; routingRequested = trialVariant == "unset" ? (bool?)null : trialVariant == "explicit-true";\n'
        '        path = System.IO.Path.Combine(directory, "click-r9-"')
    text = r9.replace_once(text, '        Emit(new {kind="start", schemaVersion=9, mode=mode,',
        '        Emit(new {kind="start", schemaVersion=9, edition="input-compatibility-trial-2", trialMode=trialMode, mode=mode,\n'
        '            controllerCreation=new {variant=trialVariant,status=trialStatus,optionReadback=trialReadback,\n'
        '                overload=trialVariant == "unset" ? "environment_only" : "environment_and_options",\n'
        '                interpretation="Option readback after successful creation, not an independent runtime routing probe. Unset is unknown and is not explicit false."},')
    # r9 preserves the original caption throughout recording and cleanup.
    # Reject a future lifecycle mutation instead of silently rewriting it.
    if re.search(r'\bhost\s*\.\s*Text\s*(?:\+=|=)', text):
        raise ValueError('Every trace lifecycle must preserve the native ownership title.')
    text = r9.replace_once(text, '"click-r9-" + System.DateTime.UtcNow',
        '"input-trial-" + System.DateTime.UtcNow')
    text = r9.replace_once(text, '"CompanyAgent","click-r9",System.Guid.NewGuid()',
        '"CompanyAgent","input-compatibility-trial",System.Guid.NewGuid()')
    return text


def prepare(destination, repository=ROOT):
    repository, destination = Path(repository).resolve(), Path(destination).resolve()
    source_host = (repository / 'deploy/Workspace.Desktop.cs').read_text(encoding='utf-8-sig').replace('\r\n', '\n')
    # Check every integration anchor before r9 creates a stage.
    instrument_trial(r9.instrument_host(source_host))
    launcher = (repository / 'local_app/native_window.py').read_text(encoding='utf-8-sig')
    if 'AX_WORKSPACE_INPUT_COMPATIBILITY' not in launcher or 'hostInputProcessing' not in launcher:
        raise ValueError('The compatibility-aware Python host launcher is missing.')
    result = r9.prepare(destination, repository)
    host_path = destination / 'deploy/Workspace.Desktop.cs'
    host_path.write_text(instrument_trial(host_path.read_text(encoding='utf-8')), encoding='utf-8')
    server_path = destination / 'local_app/server.py'
    server_path.write_text(r9.replace_once(server_path.read_text(encoding='utf-8-sig'),
        '/ "CompanyAgent/click-r9/direct-state")',
        '/ "CompanyAgent/input-compatibility-trial/direct-state")'), encoding='utf-8')
    provenance = result['provenance']
    provenance.update(edition=EDITION, experimental=True,
        traceImplementation='r9 instrumentation reused in this isolated stage',
        routingChanged=None, routingSelection='See actual start.hostInputProcessing for each run',
        routingModes=ROUTING_MODES, windows10FixVerified=False,
        trialSha256={p.name: sha(p) for p in HERE.iterdir() if p.is_file()},
        stagedHostSha256=sha(host_path))
    provenance['sourceSha256']['local_app/native_window.py'] = sha(repository / 'local_app/native_window.py')
    (destination / 'build/desktop-host/trace-build.json').write_text(
        json.dumps(provenance, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination', type=Path, required=True)
    parser.add_argument('--repository', type=Path, default=ROOT)
    args = parser.parse_args()
    print(json.dumps(prepare(args.destination, args.repository), ensure_ascii=False))
