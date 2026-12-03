"""Private Cloudflare R2 sync for the hosted library worker.

Only the explicitly private-library tree is synced. Browser profiles, extension
tokens, dotenv files and SQLite transient journals are always excluded.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import os
import re
import tempfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = Path(os.getenv("PAPER_SIGNAL_PRIVATE_LIBRARY", ROOT / "private-library")).resolve()
PREFIX = "paper-signal/private-library/"
INDEX_KEY = "paper-signal-sync-index.json"
PDF_INDEX_KEY = "paper-signal/pdf-index.json"
PDF_HASH = re.compile(r"^[a-f0-9]{64}$")


def syncable_path(relative: str | PurePosixPath) -> bool:
    """Fail closed around local credentials and browser session state."""
    path = PurePosixPath(str(relative).replace("\\", "/"))
    parts = path.parts
    if not parts or path.is_absolute() or any(part in {"", ".", ".."} for part in parts):
        return False
    if parts[0].casefold() not in {"papers", "receipts", "imports", "preview", "daily", "replay", "tool-config"}:
        return False
    if parts[0].casefold() == "tool-config" and not (
        len(parts) == 2 and parts[1].casefold() == "ledger.sqlite"
        or len(parts) >= 3 and parts[1].casefold() == "oa-state"
    ):
        return False
    if any(part.casefold() in {"browser", "profiles", "sessions"} for part in parts):
        return False
    if any(part.casefold().startswith(".env") for part in parts):
        return False
    if path.name.casefold() in {"worker.lock", "ledger.sqlite-shm", "ledger.sqlite-wal"}:
        return False
    if path.suffix.casefold() in {".cookie", ".cookies", ".pem", ".key"}:
        return False
    return True


def safe_local_path(relative: str | PurePosixPath, library: Path = LIBRARY) -> Path:
    path = PurePosixPath(str(relative).replace("\\", "/"))
    if not syncable_path(path):
        raise ValueError("Refusing private-library path outside the sync allowlist")
    destination = (library / Path(*path.parts)).resolve()
    if not destination.is_relative_to(library.resolve()):
        raise ValueError("Refusing path traversal in R2 object key")
    return destination


def _client():
    required = {
        "CLOUDFLARE_R2_ACCOUNT_ID": os.getenv("CLOUDFLARE_R2_ACCOUNT_ID", ""),
        "CLOUDFLARE_R2_ACCESS_KEY_ID": os.getenv("CLOUDFLARE_R2_ACCESS_KEY_ID", ""),
        "CLOUDFLARE_R2_SECRET_ACCESS_KEY": os.getenv("CLOUDFLARE_R2_SECRET_ACCESS_KEY", ""),
        "CLOUDFLARE_R2_BUCKET": os.getenv("CLOUDFLARE_R2_BUCKET", ""),
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        raise RuntimeError("Missing R2 configuration: " + ", ".join(missing))
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:
        raise RuntimeError("Install requirements-cloud.txt to use private R2 storage") from exc
    account = required["CLOUDFLARE_R2_ACCOUNT_ID"]
    session = boto3.session.Session()
    client = session.client(
        "s3",
        endpoint_url=f"https://{account}.r2.cloudflarestorage.com",
        region_name="auto",
        aws_access_key_id=required["CLOUDFLARE_R2_ACCESS_KEY_ID"],
        aws_secret_access_key=required["CLOUDFLARE_R2_SECRET_ACCESS_KEY"],
        config=Config(signature_version="s3v4", retries={"max_attempts": 4, "mode": "standard"}),
    )
    return client, required["CLOUDFLARE_R2_BUCKET"]


def _read_index(client, bucket: str) -> dict[str, str]:
    try:
        reply = client.get_object(Bucket=bucket, Key=INDEX_KEY)
    except Exception as exc:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
        if code in {"NoSuchKey", "404", "NotFound"}:
            return {}
        raise
    try:
        value = json.loads(reply["Body"].read().decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError) as exc:
        raise ValueError("Private R2 sync index is invalid") from exc
    if value.get("schema_version") != 1 or not isinstance(value.get("objects"), dict):
        raise ValueError("Private R2 sync index has an unsupported schema")
    return {str(k): str(v) for k, v in value["objects"].items()
            if isinstance(k, str) and isinstance(v, str) and syncable_path(k)}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_index(client, bucket: str, objects: dict[str, str]) -> None:
    body = json.dumps({"schema_version": 1, "objects": objects}, separators=(",", ":")).encode("utf-8")
    client.put_object(Bucket=bucket, Key=INDEX_KEY, Body=body,
                      ContentType="application/json", CacheControl="private, no-store")


def pull() -> int:
    client, bucket = _client()
    known = _read_index(client, bucket)
    paginator = client.get_paginator("list_objects_v2")
    count = 0
    for page in paginator.paginate(Bucket=bucket, Prefix=PREFIX):
        for item in page.get("Contents", []):
            key = item["Key"]
            if key == PREFIX or not key.startswith(PREFIX):
                continue
            relative = key[len(PREFIX):]
            if not syncable_path(relative):
                continue
            destination = safe_local_path(relative)
            expected = known.get(relative, "")
            if destination.is_file() and expected and _sha256(destination) == expected:
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary_name = tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent)
            os.close(descriptor)
            temporary = Path(temporary_name)
            try:
                client.download_file(bucket, key, str(temporary))
                if expected and _sha256(temporary) != expected:
                    raise ValueError(f"R2 integrity check failed for {relative}")
                os.replace(temporary, destination)
            finally:
                temporary.unlink(missing_ok=True)
            count += 1
    print(f"Pulled {count} private-library object(s) from R2.")
    return count


def _local_files(library: Path = LIBRARY):
    if not library.is_dir():
        return
    for path in library.rglob("*"):
        if not path.is_file():
            continue
        try:
            relative = path.relative_to(library).as_posix()
            if syncable_path(relative) and path.resolve().is_relative_to(library.resolve()):
                yield relative, path
        except (OSError, ValueError):
            continue


def inventory(library: Path = LIBRARY) -> tuple[int, int]:
    files = list(_local_files(library))
    total_bytes = sum(path.stat().st_size for _, path in files)
    print(f"Eligible private-library files: {len(files)}; total size: {total_bytes} bytes.")
    return len(files), total_bytes


def _pdf_index(library: Path = LIBRARY) -> dict[str, str]:
    result = {}
    for path in (library / "papers").glob("*/*.pdf"):
        digest = path.stem.casefold()
        if PDF_HASH.fullmatch(digest) and path.is_file():
            relative = path.relative_to(library).as_posix()
            if syncable_path(relative):
                result[digest] = relative
    return result


def push() -> int:
    client, bucket = _client()
    known = _read_index(client, bucket)
    uploaded = 0
    for relative, path in _local_files():
        digest = _sha256(path)
        if known.get(relative) == digest:
            continue
        key = PREFIX + relative
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        client.upload_file(str(path), bucket, key, ExtraArgs={
            "ContentType": content_type,
            "CacheControl": "private, no-store",
            "Metadata": {"sha256": digest},
        })
        known[relative] = digest
        uploaded += 1
    _write_index(client, bucket, known)
    pdf_index = json.dumps({"schema_version": 1, "pdfs": _pdf_index()}, separators=(",", ":")).encode("utf-8")
    client.put_object(Bucket=bucket, Key=PDF_INDEX_KEY, Body=pdf_index,
                      ContentType="application/json", CacheControl="private, no-store")
    print(f"Uploaded {uploaded} changed private-library object(s) to R2.")
    return uploaded


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["inventory", "pull", "push"])
    args = parser.parse_args()
    if args.action == "inventory":
        count, _ = inventory()
        if count == 0:
            print("No allowlisted private-library files were found.")
            return 1
    elif args.action == "pull":
        pull()
    else:
        push()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
