"""Verify the exact published r5 diagnostic and its source provenance without executing it."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import zipfile


HERE = Path(__file__).resolve().parent
SENSITIVE = re.compile(rb"(?:sk-ant-|sk-proj-|ghp_|github_pat_)[A-Za-z0-9_-]{20,}")
USER_PATH = re.compile(rb"[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s\"'<>]+", re.IGNORECASE)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_archive(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if archive.testzip() is not None or len(archive.namelist()) != len(set(archive.namelist())):
            raise ValueError("Archive integrity failure")
        rows = {}
        for item in archive.infolist():
            name = PurePosixPath(item.filename)
            if name.is_absolute() or ".." in name.parts or "\\" in item.filename or ":" in item.filename:
                raise ValueError("Unsafe archive member")
            if not item.is_dir():
                rows[item.filename] = archive.read(item)
        return rows


def verify(path):
    expected = json.loads((HERE / "delivery-manifest.json").read_text(encoding="utf-8"))
    content = Path(path).read_bytes()
    if len(content) != expected["bytes"] or sha(content) != expected["sha256"]:
        raise ValueError("Diagnostic asset differs from the validated r5 release")
    files = read_archive(content)
    if set(files) != set(expected["files"]):
        raise ValueError("Unexpected diagnostic inventory")
    for name, data in files.items():
        if sha(data) != expected["files"][name]:
            raise ValueError("Diagnostic file hash mismatch: " + name)
    sums = {}
    for line in files["SHA256SUMS.txt"].decode("utf-8").splitlines():
        digest, name = line.split("  ", 1)
        if name in sums or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("Invalid internal checksum list")
        sums[name] = digest
    if sums != {name: sha(data) for name, data in files.items() if name != "SHA256SUMS.txt"}:
        raise ValueError("Internal checksum inventory mismatch")
    sources = read_archive(files["개발검토/source-review.zip"])
    manifest = json.loads(sources["source-manifest.json"])
    if sources["source-manifest.json"] != (HERE / "source-manifest.json").read_bytes():
        raise ValueError("Source manifest differs from committed provenance")
    for row in manifest["changes"]:
        name = "overlay/" + row["path"]
        if sources[name] != (HERE / name).read_bytes() or sha(sources[name]) != row["diagnosticSha256"]:
            raise ValueError("Source overlay differs from validated executable provenance")
    for name, data in [*files.items(), *sources.items()]:
        if name.endswith((".exe", ".zip")):
            continue
        if SENSITIVE.search(data) or USER_PATH.search(data):
            raise ValueError("Sensitive or machine-specific literal: " + name)
    return {"passed": True, "asset": Path(path).name, "sha256": sha(content),
            "files": len(files), "baseCommit": manifest["baseCommit"],
            "appVersion": manifest["appVersion"], "edition": manifest["edition"],
            "overlayFiles": len(manifest["changes"]), "privateDiagnosticResultsIncluded": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    result = verify(args.archive)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
