"""Assemble the trial, preserving provenance and verifying every ZIP entry."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import zipfile

HERE = Path(__file__).resolve().parent
R9 = HERE.parent / 'click-diagnostic-r9'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def package(stage, directory):
    stage, directory = Path(stage).resolve(), Path(directory).resolve()
    trace_path = stage / 'build/desktop-host/trace-build.json'
    trace = load(trace_path)
    if trace['edition'] != 'input-compatibility-trial-2' or trace['routingModes'] != {'baseline': None, 'explicit-false': False, 'compatibility': True}:
        raise ValueError('Wrong experimental stage')
    version = trace['appVersion']
    build = load(stage / f'build/workspace-standalone-{version}-build.json')
    exe = directory / f'AX-Workspace-{version}.exe'
    if not build['embeddedPayloadVerified'] or sha(exe) != build['sha256']:
        raise ValueError('Exact embedded application verification is required')
    if sha(stage / 'deploy/Workspace.Desktop.cs') != trace['stagedHostSha256']:
        raise ValueError('Staged host changed after provenance was recorded')
    for name, expected in trace['trialSha256'].items():
        if sha(HERE / name) != expected:
            raise ValueError('Trial script changed after source preparation: ' + name)
    for name in ('Start-InputCompatibilityTrial.ps1', 'A-baseline.cmd', 'B-compatibility.cmd', 'C-explicit-false.cmd'):
        shutil.copyfile(HERE / name, directory / name)
    shutil.copyfile(HERE / 'README.md', directory / '사용안내.md')
    shutil.copyfile(R9 / 'summarize.py', directory / 'summarize.py')
    shutil.copyfile(trace_path, directory / 'trace-build.json')
    manifest = dict(edition=trace['edition'], appVersion=version, baseCommit=trace['baseCommit'],
        experimental=True, windows10FixVerified=False, routingModes=trace['routingModes'],
        executable=dict(name=exe.name, sha256=sha(exe), bytes=exe.stat().st_size),
        provenanceSha256=sha(trace_path),
        validation=dict(embeddedPayloadVerified=True, pythonBundled=False,
            pythonRequirement='Existing Python 3.11 or later', runtimeRequirement='Existing WebView2 Runtime',
            downloadsDependencies=False, installsDependencies=False,
            actualWindows10ShortClickImprovementVerified=False))
    (directory / 'trial-package.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    names = [exe.name, exe.name+'.sha256', 'Start-InputCompatibilityTrial.ps1',
        'A-baseline.cmd', 'B-compatibility.cmd', 'C-explicit-false.cmd', '사용안내.md', 'summarize.py',
        'trace-build.json', 'trial-package.json']
    if sorted(p.name for p in directory.iterdir()) != sorted(names):
        raise ValueError('Unexpected files in the delivery directory')
    for name in names:
        if not name.endswith('.exe'):
            content = (directory / name).read_text(encoding='utf-8-sig')
            if 'C:\\Users\\' in content or 'C:/Users/' in content:
                raise ValueError('Personal path in delivery text: ' + name)
    (directory / 'SHA256SUMS.txt').write_text(''.join(sha(directory / name)+'  '+name+'\n' for name in sorted(names)), encoding='utf-8')
    names.append('SHA256SUMS.txt')
    archive = directory.parent / f'AX-Workspace-Input-Compatibility-Trial-{version}.zip'
    if archive.exists():
        raise ValueError('Choose a fresh archive destination')
    with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED, compresslevel=9) as zipped:
        for name in sorted(names):
            zipped.write(directory / name, name)
    with zipfile.ZipFile(archive) as zipped:
        if zipped.testzip() is not None or sorted(zipped.namelist()) != sorted(names):
            raise ValueError('ZIP verification failed')
        for name in names:
            if zipped.read(name) != (directory / name).read_bytes():
                raise ValueError('ZIP bytes mismatch: ' + name)
    result = dict(archive=str(archive), sha256=sha(archive), bytes=archive.stat().st_size,
        zipEntries=names, crcVerified=True, entryBytesVerified=True, **manifest)
    (archive.parent / 'package-verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    Path(str(archive)+'.sha256').write_text(sha(archive)+'  '+archive.name+'\n', encoding='utf-8')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', type=Path, required=True)
    parser.add_argument('--directory', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(package(args.stage, args.directory), ensure_ascii=False, indent=2))
