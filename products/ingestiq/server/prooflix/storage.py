"""Cloud object storage that ingestion jobs read files from (the Ingestion tab's Cloud storage).

A storage connection (``family`` "storage" in ``connections.py``) is one bucket or container:

    s3      Amazon S3 or any S3-compatible store (MinIO, Ceph, Cloudflare R2): host is the endpoint
            (s3.amazonaws.com for AWS, with a region), user / password the access key id and secret
    azure   Azure Blob Storage / ADLS Gen2: host is <account>.blob.core.windows.net (or an emulator such
            as Azurite), user the storage account name, password its account key
    gcs     Google Cloud Storage: password is a service account key (JSON); host storage.googleapis.com,
            or an emulator (then no key)

``open_store(conn)`` gives a ``Store`` with the same small interface for all three: list the objects
under a prefix, and download one. ``folders(conn)`` groups the bucket's files by folder, the way the
Ingestion tab offers them as tables (one folder per table, like the shared folder).
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import PurePosixPath

FORMATS = ("csv", "json", "parquet", "avro")
EXTENSIONS = {".csv": "csv", ".tsv": "csv", ".json": "json", ".jsonl": "json", ".ndjson": "json",
              ".parquet": "parquet", ".avro": "avro"}
MAX_LISTED = 200_000  # objects listed to find the folders


@dataclass(frozen=True)
class StoredFile:
    key: str  # the object's full name in the bucket
    size: int
    modified: datetime  # aware, UTC


def format_of(key: str) -> str | None:
    """The file format an object's name says (compression extensions such as .gz are skipped)."""
    p = PurePosixPath(key.lower())
    suffixes = [s for s in p.suffixes if s not in (".gz", ".snappy", ".zst", ".bz2")]
    return EXTENSIONS.get(suffixes[-1]) if suffixes else None


def _utc(t: datetime) -> datetime:
    return t.astimezone(timezone.utc) if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _scheme(conn: dict) -> str:
    return "https" if (conn.get("options") or {}).get("use_tls", True) else "http"


class Store:
    """One bucket or container."""

    def files(self, prefix: str = ""):
        """The objects under `prefix` (not "folder" markers), as StoredFile."""
        raise NotImplementedError

    def download(self, key: str, path: str) -> None:
        raise NotImplementedError


class S3Store(Store):
    def __init__(self, conn: dict):
        import boto3
        from botocore.config import Config

        options = conn.get("options") or {}
        host, port = conn["host"], int(conn["port"])
        aws = host.endswith("amazonaws.com")
        self.bucket = conn["database"]
        self.client = boto3.client(
            "s3", aws_access_key_id=conn.get("user") or None, aws_secret_access_key=conn.get("password") or None,
            region_name=options.get("region") or "us-east-1",
            endpoint_url=None if aws else f"{_scheme(conn)}://{host}:{port}",
            config=Config(connect_timeout=10, read_timeout=60, retries={"max_attempts": 3},
                          s3={"addressing_style": "virtual" if aws else "path"}))

    def files(self, prefix: str = ""):
        for page in self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
            for o in page.get("Contents", []):
                if not o["Key"].endswith("/"):
                    yield StoredFile(o["Key"], int(o["Size"]), _utc(o["LastModified"]))

    def download(self, key: str, path: str) -> None:
        self.client.download_file(self.bucket, key, path)


class AzureStore(Store):
    def __init__(self, conn: dict):
        from azure.storage.blob import BlobServiceClient

        host, account = conn["host"], conn.get("user") or ""
        if host.endswith(".core.windows.net"):
            url = f"https://{host}"
        else:  # an emulator (Azurite): the account is in the path
            url = f"{_scheme(conn)}://{host}:{int(conn['port'])}/{account}"
        credential = {"account_name": account, "account_key": conn["password"]} if conn.get("password") else None
        self.container = BlobServiceClient(account_url=url, credential=credential,
                                           connection_timeout=10, read_timeout=60).get_container_client(conn["database"])

    def files(self, prefix: str = ""):
        for b in self.container.list_blobs(name_starts_with=prefix or None):
            if not b.name.endswith("/") and (b.size or 0) >= 0:
                yield StoredFile(b.name, int(b.size or 0), _utc(b.last_modified))

    def download(self, key: str, path: str) -> None:
        with open(path, "wb") as f:
            self.container.download_blob(key).readinto(f)


class GcsStore(Store):
    def __init__(self, conn: dict):
        from google.cloud import storage

        host = conn["host"]
        if conn.get("password"):
            from google.oauth2 import service_account

            info = json.loads(conn["password"])
            client = storage.Client(project=info.get("project_id"),
                                    credentials=service_account.Credentials.from_service_account_info(info))
        else:  # an emulator, or the server's own credentials
            from google.auth.credentials import AnonymousCredentials

            options = {} if host == "storage.googleapis.com" else {
                "api_endpoint": f"{_scheme(conn)}://{host}:{int(conn['port'])}"}
            client = storage.Client(project="prooflix", credentials=AnonymousCredentials(), client_options=options)
        self.bucket = client.bucket(conn["database"])

    def files(self, prefix: str = ""):
        for b in self.bucket.client.list_blobs(self.bucket, prefix=prefix or None):
            if not b.name.endswith("/"):
                yield StoredFile(b.name, int(b.size or 0), _utc(b.updated))

    def download(self, key: str, path: str) -> None:
        self.bucket.blob(key).download_to_filename(path)


class LocalStore(Store):
    """A folder of this server (the files uploaded in the Ingestion tab, ``uploads.py``)."""

    def __init__(self, root):
        from pathlib import Path

        self.root = Path(root)

    def files(self, prefix: str = ""):
        base = self.root / prefix if prefix else self.root
        if not base.is_dir():
            return
        for p in sorted(base.rglob("*")):
            if p.is_file() and not p.name.startswith("."):  # .part: a file still being uploaded
                st = p.stat()
                yield StoredFile(p.relative_to(self.root).as_posix(), st.st_size,
                                 datetime.fromtimestamp(st.st_mtime, timezone.utc))

    def download(self, key: str, path: str) -> None:
        import shutil

        shutil.copyfile(self.root / key, path)


STORES = {"s3": S3Store, "azure": AzureStore, "gcs": GcsStore}


def open_store(conn: dict) -> Store:
    """The store of a storage connection (as ``Connection.for_task()`` gives it)."""
    return STORES[conn["kind"]](conn)


def folders(conn: dict) -> list[dict]:
    """The bucket's folders that hold files: [{name, files, bytes, format, modified}], each a possible table.

    ``name`` is the folder's prefix ("" for files at the top); ``format`` the most common file format in it.
    """
    groups: dict[str, dict] = {}
    for i, f in enumerate(open_store(conn).files()):
        if i >= MAX_LISTED:
            break
        parent = f.key.rsplit("/", 1)[0] if "/" in f.key else ""
        g = groups.setdefault(parent, {"name": parent, "files": 0, "bytes": 0, "formats": Counter(), "modified": None})
        g["files"] += 1
        g["bytes"] += f.size
        if fmt := format_of(f.key):
            g["formats"][fmt] += 1
        g["modified"] = max(g["modified"] or f.modified, f.modified)
    out = []
    for g in sorted(groups.values(), key=lambda g: g["name"]):
        fmt = g.pop("formats").most_common(1)
        out.append({**g, "format": fmt[0][0] if fmt else None,
                    "modified": g["modified"].isoformat() if g["modified"] else None})
    return out
