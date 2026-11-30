"""Restore the pinned 0.23.49 diagnostic tree without changing the current app."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import subprocess
import tarfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = "eddd06b2d083c1e80928df70ffa2bc34779c8d3a"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def safe_name(name):
    value = PurePosixPath(name)
    if value.is_absolute() or ".." in value.parts or "\\" in name or ":" in name:
        raise ValueError("Unsafe archive member")
    return value.as_posix()


def base_files(repository, archive_path):
    if archive_path:
        # A locally supplied `git archive --format=tar` export of BASE.
        data = archive_path.read_bytes()
    else:
        data = subprocess.check_output(["git", "archive", "--format=tar", BASE], cwd=repository)
    files = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as archive:
        commit = archive.pax_headers.get("comment")
        if commit != BASE:
            raise ValueError("Base archive must be created by git archive from the pinned commit")
        for member in archive:
            name = safe_name(member.name)
            if member.isdir():
                continue
            if not member.isfile() or name in files:
                raise ValueError("Unsupported or duplicate base archive member")
            files[name] = archive.extractfile(member).read()
    return files


def prepare(destination, repository=ROOT, archive_path=None):
    destination = Path(destination).resolve()
    if destination.exists():
        raise ValueError("Destination already exists; choose a fresh directory")
    manifest = json.loads((HERE / "source-manifest.json").read_text(encoding="utf-8"))
    if manifest["baseCommit"] != BASE or manifest["edition"] != "click-diagnostic-5":
        raise ValueError("Unexpected diagnostic identity")
    files = base_files(repository, archive_path)
    for row in manifest["changes"]:
        name = safe_name(row["path"])
        original = files.get(name)
        if (sha(original) if original is not None else None) != row["baseSha256"]:
            raise ValueError("Base source mismatch: " + name)
        replacement = (HERE / "overlay" / name).read_bytes()
        if len(replacement) != row["bytes"] or sha(replacement) != row["diagnosticSha256"]:
            raise ValueError("Diagnostic overlay mismatch: " + name)
        files[name] = replacement
    # Validate everything before writing, and never overwrite an existing tree.
    destination.mkdir(parents=True, exist_ok=False)
    for name, data in files.items():
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    output = ROOT / "outputs/ax-click-diagnostic-0.23.49-r5"
    output.mkdir(parents=True, exist_ok=True)
    for name in ("사용안내.md", "검증결과.md"):
        (output / name).write_bytes((HERE / name).read_bytes())
    return {"passed": True, "baseCommit": BASE, "edition": manifest["edition"],
            "files": len(files), "overlayFiles": len(manifest["changes"]), "destination": str(destination)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, default=ROOT / "build/click-diagnostic-0.23.49-r5")
    parser.add_argument("--base-repository", type=Path, default=ROOT)
    parser.add_argument("--base-archive", type=Path, help="git archive --format=tar export of the pinned base commit")
    args = parser.parse_args()
    print(json.dumps(prepare(args.destination, args.base_repository, args.base_archive), ensure_ascii=False))
