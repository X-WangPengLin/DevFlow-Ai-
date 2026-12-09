"""Offline verification of the independent pilot archive using Python stdlib only.

Usage: python verify_independent_archive.py m1-independent-pilot-sources.tar.gz
"""

import hashlib
import json
import sys
import tarfile
import tempfile
from pathlib import Path


def verify(archive_path: Path) -> dict:
    with tempfile.TemporaryDirectory(prefix="devflow-offline-check-") as folder:
        root = Path(folder)
        with tarfile.open(archive_path, "r:gz") as archive:
            members = archive.getmembers()
            names = {item.name for item in members}
            if len(names) != len(members) or "archive-manifest.json" not in names:
                raise ValueError("Archive members are duplicated or manifest is missing")
            for member in members:
                path = Path(member.name)
                if not member.isfile() or path.is_absolute() or ".." in path.parts:
                    raise ValueError(f"Unsafe member: {member.name}")
                source = archive.extractfile(member)
                if source is None:
                    raise ValueError(f"Unreadable member: {member.name}")
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read())
        manifest = json.loads((root / "archive-manifest.json").read_text())
        expected = {item["local_path"] for item in manifest["files"]} | {"archive-manifest.json"}
        if names != expected:
            raise ValueError("Archive member list differs from manifest")
        for item in manifest["files"]:
            data = (root / item["local_path"]).read_bytes()
            if len(data) != item["bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise ValueError(f"Hash mismatch: {item['local_path']}")
        return {"archive_sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest(),
                "verified_files": len(manifest["files"]),
                "source_and_license_count": sum(item.get("role") in {"parent_source", "source_dependency",
                                                                       "repository_license"} for item in manifest["files"]),
                "status": "verified_not_frozen"}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python verify_independent_archive.py ARCHIVE.tar.gz")
    print(json.dumps(verify(Path(sys.argv[1])), ensure_ascii=False, indent=2))
