"""Create and verify an offline source archive. This does not freeze the test set."""

import gzip
import hashlib
import io
import json
import tarfile
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INVENTORY = ROOT / "datasets/m1-independent-pilot-archive-inventory.json"
ARCHIVE = ROOT / "data/archives/m1-independent-pilot-sources.tar.gz"
RECORD = ROOT / "datasets/m1-independent-offline-archive.json"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def add_bytes(archive: tarfile.TarFile, name: str, content: bytes) -> None:
    item = tarfile.TarInfo(name)
    item.size = len(content)
    item.mode = 0o644
    item.mtime = 0
    archive.addfile(item, io.BytesIO(content))


def build() -> dict:
    inventory = json.loads(INVENTORY.read_text())
    if inventory["archive_created"] or inventory["freeze_approved"] or len(inventory["files"]) != 19:
        raise ValueError("Expected the unfrozen 19-file inventory")
    entries = inventory["files"] + inventory["dataset_metadata_to_include"]
    entries += [{"local_path": str(INVENTORY.relative_to(ROOT)), "bytes": INVENTORY.stat().st_size,
                 "sha256": digest(INVENTORY.read_bytes()), "role": "inventory"}]
    verifier = ROOT / "services/api/verify_independent_archive.py"
    entries += [{"local_path": str(verifier.relative_to(ROOT)), "bytes": verifier.stat().st_size,
                 "sha256": digest(verifier.read_bytes()), "role": "offline_verifier"}]
    contents = {}
    for item in entries:
        path = ROOT / item["local_path"]
        if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
            raise ValueError(f"Unsafe source path: {path}")
        data = path.read_bytes()
        if len(data) != item["bytes"] or digest(data) != item["sha256"]:
            raise ValueError(f"Source changed: {path}")
        contents[item["local_path"]] = data
    manifest = {"status": "offline_archive_not_frozen", "created_at": date.today().isoformat(),
                "files": entries, "question_dataset_sha256": digest((ROOT / "datasets/m1-independent-pilot-candidates.jsonl").read_bytes())}
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
    with ARCHIVE.open("wb") as destination:
        with gzip.GzipFile(filename="", mode="wb", fileobj=destination, mtime=0) as zipped:
            with tarfile.open(fileobj=zipped, mode="w") as tar:
                for path, data in sorted(contents.items()):
                    add_bytes(tar, path, data)
                add_bytes(tar, "archive-manifest.json", manifest_bytes)
    # Extract into a fresh temporary directory and verify all bytes, not just tar metadata.
    with tempfile.TemporaryDirectory(prefix="devflow-pilot-archive-") as temp:
        target = Path(temp)
        with tarfile.open(ARCHIVE, "r:gz") as tar:
            for member in tar.getmembers():
                if not member.isfile() or Path(member.name).is_absolute() or ".." in Path(member.name).parts:
                    raise ValueError(f"Unsafe archive member: {member.name}")
                source = tar.extractfile(member)
                assert source is not None
                output = target / member.name
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(source.read())
        if (target / "archive-manifest.json").read_bytes() != manifest_bytes:
            raise ValueError("Archive manifest changed after extraction")
        for item in entries:
            data = (target / item["local_path"]).read_bytes()
            if len(data) != item["bytes"] or digest(data) != item["sha256"]:
                raise ValueError(f"Extracted hash mismatch: {item['local_path']}")
    record = {"status": "archived_not_frozen", "archive_path": str(ARCHIVE.relative_to(ROOT)),
              "archive_bytes": ARCHIVE.stat().st_size, "archive_sha256": digest(ARCHIVE.read_bytes()),
              "internal_manifest_sha256": digest(manifest_bytes), "source_and_license_count": 19,
              "metadata_file_count": len(entries) - 19, "extracted_hashes_verified": True,
              "question_dataset_sha256": manifest["question_dataset_sha256"]}
    RECORD.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    return record


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=2))
