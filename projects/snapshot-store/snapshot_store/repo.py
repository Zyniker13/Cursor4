"""On-disk repository: header, encrypted chunks, encrypted snapshots."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import stat
import time
from pathlib import Path, PurePosixPath

from snapshot_store.crypto import (
    SCRYPT_N,
    SCRYPT_P,
    SCRYPT_R,
    derive_scrypt,
    random_key,
    seal,
    unseal,
)
from snapshot_store.errors import IntegrityError, SnapshotError
from snapshot_store.fastcdc import (
    DEFAULT_AVG_SIZE,
    DEFAULT_MAX_SIZE,
    DEFAULT_MIN_SIZE,
    iter_file_chunks,
    validate_sizes,
)

MAGIC = "snapshot-store"
FORMAT_VERSION = 1
HEADER_NAME = "header.json"
CHUNKS_DIR = "chunks"
SNAPSHOTS_DIR = "snapshots"
_ID_RE_TEXT = r"^[0-9a-f]{64}$"
VERIFIER_AAD = b"snapshot-store/verifier"
VERIFIER_PLAINTEXT = b"snapshot-store-ok"
MAX_MANIFEST_BYTES = 64 * 1024 * 1024


def _check_id(value: object, what: str) -> str:
    if not isinstance(value, str) or len(value) != 64:
        raise IntegrityError(f"invalid {what}")
    try:
        raw = bytes.fromhex(value)
    except ValueError as exc:
        raise IntegrityError(f"invalid {what}") from exc
    if len(raw) != 32 or value != raw.hex():
        raise IntegrityError(f"invalid {what}")
    return value


def _chunk_aad(chunk_id: str) -> bytes:
    return b"snapshot-store/chunk/" + chunk_id.encode("ascii")


def _manifest_aad(snapshot_id: str) -> bytes:
    return b"snapshot-store/manifest/" + snapshot_id.encode("ascii")


def _canonical(body: dict) -> bytes:
    payload = {key: value for key, value in body.items() if key != "id"}
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")


def manifest_id(body: dict) -> str:
    return hashlib.sha256(_canonical(body)).hexdigest()


def read_passphrase_file(path: Path) -> bytes:
    """Passphrase bytes with one trailing newline removed."""
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise SnapshotError(f"cannot read passphrase file: {exc.strerror}") from exc
    if data.endswith(b"\r\n"):
        data = data[:-2]
    elif data.endswith(b"\n"):
        data = data[:-1]
    if data == b"":
        raise SnapshotError("passphrase is empty")
    return data


def read_key_file(path: Path) -> bytes:
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise SnapshotError(f"cannot read key file: {exc.strerror}") from exc
    if len(data) != 32:
        raise SnapshotError(f"key file must be exactly 32 bytes (got {len(data)})")
    return data


def prepare_key_file(path: Path) -> bytes:
    """Return a 32-byte key, creating ``path`` with mode 0600 if needed."""
    path = Path(path)
    if path.exists():
        return read_key_file(path)
    if path.parent and not path.parent.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
    key = random_key()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, key)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    return key


def safe_join(dest: Path, rel: str) -> Path:
    """Join a manifest path onto ``dest`` and refuse escapes."""
    if not isinstance(rel, str) or rel == "" or "\x00" in rel or rel.startswith(("/", "\\")):
        raise SnapshotError(f"unsafe path: {rel!r}")
    parts = PurePosixPath(rel).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise SnapshotError(f"unsafe path: {rel!r}")
    dest_root = dest.resolve()
    current = dest_root
    for part in parts[:-1]:
        current = current / part
        if current.is_symlink():
            raise SnapshotError(f"refusing to follow symlink: {rel}")
        if current.exists() and not current.is_dir():
            raise SnapshotError(f"destination component is not a directory: {current}")
    final = current / parts[-1]
    try:
        final.resolve().relative_to(dest_root)
    except ValueError as exc:
        raise SnapshotError(f"path escapes destination: {rel}") from exc
    return final


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    try:
        with open(tmp, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


def _fsync_dir(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _require_int(value: object, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise IntegrityError(f"{what} must be an integer")
    return value


def _check_rel_path(rel: object, what: str) -> str:
    """Require a relative manifest path with no empty, current, or parent parts."""
    if not isinstance(rel, str) or rel == "" or "\x00" in rel or rel.startswith(("/", "\\")):
        raise IntegrityError(f"invalid {what}")
    parts = PurePosixPath(rel).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise IntegrityError(f"invalid {what}")
    return rel


def _validate_manifest(obj: object, snapshot_id: str) -> dict:
    if not isinstance(obj, dict):
        raise IntegrityError("snapshot manifest is not an object")
    if obj.get("version") != FORMAT_VERSION:
        raise IntegrityError("unsupported snapshot version")
    if obj.get("id") != snapshot_id:
        raise IntegrityError("snapshot id does not match the manifest")
    if manifest_id(obj) != snapshot_id:
        raise IntegrityError("snapshot id does not match manifest contents")
    _require_int(obj.get("time"), "time")
    _require_int(obj.get("time_ns"), "time_ns")
    if not isinstance(obj.get("root"), str):
        raise IntegrityError("snapshot root must be a string")
    warnings = obj.get("warnings")
    if not isinstance(warnings, list) or any(not isinstance(item, str) for item in warnings):
        raise IntegrityError("snapshot warnings must be a list of strings")
    files = obj.get("files")
    if not isinstance(files, list):
        raise IntegrityError("snapshot files must be a list")
    seen: set[str] = set()
    for entry in files:
        if not isinstance(entry, dict):
            raise IntegrityError("snapshot file entry must be an object")
        path = entry.get("path")
        if not isinstance(path, str) or path == "":
            raise IntegrityError("snapshot file path is missing")
        if path in seen:
            raise IntegrityError(f"duplicate path in snapshot: {path}")
        seen.add(path)
        kind = entry.get("type")
        if kind not in ("file", "dir", "symlink", "hardlink"):
            raise IntegrityError(f"unsupported entry type for {path}")
        _require_int(entry.get("mode"), f"{path} mode")
        size = _require_int(entry.get("size"), f"{path} size")
        if size < 0:
            raise IntegrityError(f"{path} size is negative")
        _require_int(entry.get("mtime"), f"{path} mtime")
        chunks = entry.get("chunks")
        if not isinstance(chunks, list):
            raise IntegrityError(f"{path} chunks must be a list")
        for chunk_id in chunks:
            _check_id(chunk_id, f"chunk id for {path}")
        if kind == "symlink":
            if not isinstance(entry.get("target"), str):
                raise IntegrityError(f"{path} symlink target is missing")
            if chunks:
                raise IntegrityError(f"{path} symlink must not reference chunks")
        elif kind == "dir":
            if chunks or size != 0:
                raise IntegrityError(f"{path} directory must be empty")
        elif kind == "hardlink":
            _check_rel_path(entry.get("target"), f"hardlink target for {path}")
            if chunks:
                raise IntegrityError(f"{path} hardlink must not reference chunks")
        elif size == 0 and chunks:
            raise IntegrityError(f"{path} empty file must not reference chunks")
    by_path = {entry["path"]: entry for entry in files}
    for entry in files:
        if entry["type"] != "hardlink":
            continue
        target_entry = by_path.get(entry["target"])
        if target_entry is None or target_entry["type"] != "file":
            raise IntegrityError(
                f"{entry['path']} hardlink target is not a file in this snapshot"
            )
        if entry["size"] != target_entry["size"]:
            raise IntegrityError(
                f"{entry['path']} hardlink size does not match {entry['target']}"
            )
    return obj


class Repository:
    """An encrypted content-addressed snapshot repository."""

    def __init__(self, root: Path, key: bytes, header: dict) -> None:
        self.root = Path(root)
        self.key = key
        self.header = header
        chunking = header["chunking"]
        self.min_size = int(chunking["min"])
        self.avg_size = int(chunking["avg"])
        self.max_size = int(chunking["max"])

    @classmethod
    def initialize(
        cls,
        root: Path,
        *,
        key_file: Path | None = None,
        passphrase: bytes | None = None,
        min_size: int = DEFAULT_MIN_SIZE,
        avg_size: int = DEFAULT_AVG_SIZE,
        max_size: int = DEFAULT_MAX_SIZE,
    ) -> Repository:
        root = Path(root)
        if key_file is not None and passphrase is not None:
            raise SnapshotError("pass only one of --key-file or --passphrase")
        if key_file is None and passphrase is None:
            raise SnapshotError("init requires --key-file, --passphrase-file, or --passphrase")
        if (root / HEADER_NAME).exists():
            raise SnapshotError(f"repository already exists: {root}")
        try:
            validate_sizes(min_size, avg_size, max_size)
        except ValueError as exc:
            raise SnapshotError(str(exc)) from exc
        if root.exists() and not root.is_dir():
            raise SnapshotError(f"repository path is not a directory: {root}")
        root.mkdir(parents=True, exist_ok=True)
        (root / CHUNKS_DIR).mkdir(exist_ok=True)
        (root / SNAPSHOTS_DIR).mkdir(exist_ok=True)

        if key_file is not None:
            key = prepare_key_file(key_file)
            kdf: dict = {"method": "key-file"}
        else:
            assert passphrase is not None
            salt = os.urandom(32)
            key = derive_scrypt(passphrase, salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
            kdf = {
                "method": "scrypt",
                "salt": salt.hex(),
                "n": SCRYPT_N,
                "r": SCRYPT_R,
                "p": SCRYPT_P,
                "length": 32,
            }
        header = {
            "magic": MAGIC,
            "version": FORMAT_VERSION,
            "cipher": "aes-256-gcm",
            "kdf": kdf,
            "chunking": {
                "algorithm": "fastcdc",
                "normalization": 1,
                "gear": "md5-64byte-seed",
                "min": min_size,
                "avg": avg_size,
                "max": max_size,
            },
            "verifier": seal(key, VERIFIER_PLAINTEXT, VERIFIER_AAD).hex(),
            "created": int(time.time()),
        }
        _atomic_write(
            root / HEADER_NAME,
            (json.dumps(header, indent=2) + "\n").encode("utf-8"),
        )
        _fsync_dir(root)
        if key_file is not None:
            return cls.open(root, key=key)
        return cls.open(root, passphrase=passphrase)

    @classmethod
    def open(
        cls,
        root: Path,
        *,
        key: bytes | None = None,
        passphrase: bytes | None = None,
    ) -> Repository:
        root = Path(root)
        header = _read_header(root)
        method = header.get("kdf", {}).get("method")
        if method == "scrypt":
            if passphrase is None:
                raise SnapshotError("this repository uses a passphrase; pass --passphrase-file")
            if key is not None:
                raise SnapshotError("this repository uses a passphrase, not a key file")
            kdf = header["kdf"]
            try:
                salt = bytes.fromhex(kdf["salt"])
                n = int(kdf["n"])
                r = int(kdf["r"])
                p = int(kdf["p"])
            except (KeyError, ValueError, TypeError) as exc:
                raise SnapshotError("repository header has an invalid scrypt block") from exc
            if (n, r, p) != (SCRYPT_N, SCRYPT_R, SCRYPT_P) or len(salt) != 32:
                raise SnapshotError("unsupported scrypt parameters")
            key = derive_scrypt(passphrase, salt, n=n, r=r, p=p)
        elif method == "key-file":
            if key is None:
                raise SnapshotError("this repository uses a key file; pass --key-file")
            if passphrase is not None:
                raise SnapshotError("this repository uses a key file, not a passphrase")
            if len(key) != 32:
                raise SnapshotError("key file must be exactly 32 bytes")
        else:
            raise SnapshotError("unsupported key derivation method")
        _check_verifier(key, header)
        chunking = header.get("chunking") or {}
        if chunking.get("algorithm") != "fastcdc" or int(chunking.get("normalization", 0)) != 1:
            raise SnapshotError("unsupported chunking parameters")
        try:
            validate_sizes(int(chunking["min"]), int(chunking["avg"]), int(chunking["max"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise SnapshotError(f"invalid chunking parameters: {exc}") from exc
        return cls(root, key, header)

    def chunk_path(self, chunk_id: str) -> Path:
        chunk_id = _check_id(chunk_id, "chunk id")
        return self.root / CHUNKS_DIR / chunk_id[:2] / chunk_id[2:4] / chunk_id

    def snapshot_path(self, snapshot_id: str) -> Path:
        snapshot_id = _check_id(snapshot_id, "snapshot id")
        return self.root / SNAPSHOTS_DIR / snapshot_id

    def put_chunk(self, data: bytes) -> str:
        chunk_id = hashlib.sha256(data).hexdigest()
        path = self.chunk_path(chunk_id)
        if path.is_file():
            return chunk_id
        blob = seal(self.key, data, _chunk_aad(chunk_id))
        _atomic_write(path, blob)
        return chunk_id

    def read_chunk(self, chunk_id: str) -> bytes:
        """Decrypt a chunk and require sha256(plaintext) to equal ``chunk_id``."""
        path = self.chunk_path(chunk_id)
        if not path.is_file():
            raise IntegrityError(f"missing chunk {chunk_id} ({path})")
        blob = path.read_bytes()
        if len(blob) > self.max_size + 12 + 16:
            raise IntegrityError(f"chunk {chunk_id} is too large ({path})")
        try:
            plain = unseal(self.key, blob, _chunk_aad(chunk_id))
        except IntegrityError as exc:
            raise IntegrityError(
                f"chunk {chunk_id} ciphertext failed authentication ({path})"
            ) from exc
        digest = hashlib.sha256(plain).hexdigest()
        if digest != chunk_id:
            raise IntegrityError(f"chunk {chunk_id} plaintext hash is {digest} ({path})")
        if len(plain) == 0 or len(plain) > self.max_size:
            raise IntegrityError(f"chunk {chunk_id} has invalid length {len(plain)}")
        return plain

    def backup(self, src: Path, *, label: str | None = None) -> tuple[str, list[str]]:
        src = Path(src)
        try:
            root_stat = src.lstat()
        except FileNotFoundError as exc:
            raise SnapshotError(f"source does not exist: {src}") from exc
        label = str(src) if label is None else label
        warnings: list[str] = []
        entries: list[dict] = []
        seen_inodes: dict[tuple[int, int], dict] = {}
        if stat.S_ISDIR(root_stat.st_mode) and not stat.S_ISLNK(root_stat.st_mode):
            src_res = src.resolve()
            root_res = self.root.resolve()
            if root_res == src_res or root_res.is_relative_to(src_res):
                raise SnapshotError("repository must not live inside the source tree")
            self._walk(src, src, warnings, entries, seen_inodes)
        else:
            self._record(src, src.name, root_stat, warnings, entries, seen_inodes)
            if not entries and not warnings:
                raise SnapshotError(f"unsupported source: {src}")
        entries.sort(key=lambda entry: entry["path"])
        warnings.sort()
        paths = [entry["path"] for entry in entries]
        if len(paths) != len(set(paths)):
            raise SnapshotError("duplicate paths in snapshot")
        now = time.time_ns()
        body = {
            "version": FORMAT_VERSION,
            "time": now // 1_000_000_000,
            "time_ns": now,
            "root": label,
            "warnings": warnings,
            "files": entries,
        }
        snapshot_id = manifest_id(body)
        stored = dict(body)
        stored["id"] = snapshot_id
        if manifest_id(stored) != snapshot_id:
            raise SnapshotError("internal error computing snapshot id")
        raw = json.dumps(
            stored,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        ).encode("utf-8")
        blob = seal(self.key, raw, _manifest_aad(snapshot_id))
        _atomic_write(self.snapshot_path(snapshot_id), blob)
        _fsync_dir(self.root / SNAPSHOTS_DIR)
        return snapshot_id, warnings

    def load_snapshot(self, snapshot_id: str) -> dict:
        snapshot_id = _check_id(snapshot_id, "snapshot id")
        path = self.snapshot_path(snapshot_id)
        if not path.is_file():
            raise SnapshotError(f"unknown snapshot: {snapshot_id}")
        blob = path.read_bytes()
        if len(blob) > MAX_MANIFEST_BYTES:
            raise SnapshotError("snapshot manifest is too large")
        try:
            raw = unseal(self.key, blob, _manifest_aad(snapshot_id))
        except IntegrityError as exc:
            raise IntegrityError(f"snapshot {snapshot_id} failed authentication") from exc
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise IntegrityError(f"snapshot {snapshot_id} manifest is not valid JSON") from exc
        return _validate_manifest(obj, snapshot_id)

    def list_snapshots(self) -> list[dict]:
        directory = self.root / SNAPSHOTS_DIR
        if not directory.is_dir():
            return []
        snapshots = []
        for path in sorted(directory.iterdir()):
            if path.is_file() and len(path.name) == 64:
                try:
                    bytes.fromhex(path.name)
                except ValueError:
                    continue
                snapshots.append(self.load_snapshot(path.name))
        snapshots.sort(key=lambda snap: (snap["time_ns"], snap["id"]))
        return snapshots

    def verify(self, snapshot_id: str) -> None:
        """Decrypt every file chunk and re-hash it against the manifest id."""
        snap = self.load_snapshot(snapshot_id)
        for entry in snap["files"]:
            if entry["type"] != "file":
                continue
            total = 0
            chunks = entry["chunks"]
            for index, chunk_id in enumerate(chunks):
                plain = self.read_chunk(chunk_id)
                digest = hashlib.sha256(plain).hexdigest()
                if digest != chunk_id:
                    raise IntegrityError(f"chunk {chunk_id} re-hash is {digest}")
                is_last = index == len(chunks) - 1
                if not is_last and len(plain) < self.min_size:
                    raise IntegrityError(
                        f"chunk {chunk_id} for {entry['path']} is shorter than the minimum"
                    )
                total += len(plain)
            if total != entry["size"]:
                raise IntegrityError(
                    f"{entry['path']} size is {entry['size']} but chunks total {total}"
                )

    def restore(self, snapshot_id: str, dest: Path) -> None:
        snap = self.load_snapshot(snapshot_id)
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        if dest.is_symlink() or not dest.is_dir():
            raise SnapshotError("destination is not a directory")
        dest_root = dest.resolve()
        repo_root = self.root.resolve()
        if dest_root == repo_root or dest_root.is_relative_to(repo_root):
            raise SnapshotError("refusing to restore into the repository directory")

        dirs = [entry for entry in snap["files"] if entry["type"] == "dir"]
        files = [entry for entry in snap["files"] if entry["type"] == "file"]
        links = [entry for entry in snap["files"] if entry["type"] == "symlink"]
        hardlinks = [entry for entry in snap["files"] if entry["type"] == "hardlink"]

        for entry in dirs:
            path = safe_join(dest_root, entry["path"])
            if path.is_symlink():
                raise SnapshotError(f"refusing to replace symlink with directory: {entry['path']}")
            path.mkdir(parents=True, exist_ok=True)
            _ensure_within(dest_root, path)

        for entry in files:
            path = safe_join(dest_root, entry["path"])
            path.parent.mkdir(parents=True, exist_ok=True)
            _ensure_within(dest_root, path.parent)
            self._write_file(path, entry)

        for entry in links:
            path = safe_join(dest_root, entry["path"])
            path.parent.mkdir(parents=True, exist_ok=True)
            _ensure_within(dest_root, path.parent)
            target = entry["target"]
            if "\x00" in target:
                raise SnapshotError(f"symlink target contains NUL: {entry['path']}")
            if path.is_symlink() or path.exists():
                if path.is_dir() and not path.is_symlink():
                    raise SnapshotError(f"refusing to replace directory {entry['path']}")
                path.unlink()
            try:
                os.symlink(target, path)
            except OSError as exc:
                raise SnapshotError(f"cannot create symlink {entry['path']}: {exc.strerror}") from exc

        for entry in files:
            path = safe_join(dest_root, entry["path"])
            os.chmod(path, entry["mode"] & 0o777)
            os.utime(path, ns=(entry["mtime"], entry["mtime"]))
        for entry in hardlinks:
            self._restore_hardlink(dest_root, entry)
        for entry in links:
            path = safe_join(dest_root, entry["path"])
            try:
                os.utime(path, ns=(entry["mtime"], entry["mtime"]), follow_symlinks=False)
            except OSError:
                pass
        for entry in sorted(dirs, key=lambda item: len(PurePosixPath(item["path"]).parts), reverse=True):
            path = safe_join(dest_root, entry["path"])
            os.chmod(path, entry["mode"] & 0o777)
            os.utime(path, ns=(entry["mtime"], entry["mtime"]))

    def _write_file(self, path: Path, entry: dict) -> None:
        if path.is_dir() and not path.is_symlink():
            raise SnapshotError(f"refusing to replace directory {entry['path']}")
        if path.is_symlink():
            path.unlink()
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
        fd = os.open(path, flags, 0o600)
        total = 0
        try:
            for chunk_id in entry["chunks"]:
                plain = self.read_chunk(chunk_id)
                view = memoryview(plain)
                while view:
                    written = os.write(fd, view)
                    if written <= 0:
                        raise SnapshotError(f"short write restoring {entry['path']}")
                    view = view[written:]
                total += len(plain)
            os.fsync(fd)
        except Exception:
            os.close(fd)
            try:
                path.unlink()
            except OSError:
                pass
            raise
        os.close(fd)
        if total != entry["size"]:
            path.unlink(missing_ok=True)
            raise IntegrityError(
                f"{entry['path']} size is {entry['size']} but restored {total} bytes"
            )

    def _restore_hardlink(self, dest_root: Path, entry: dict) -> None:
        path = safe_join(dest_root, entry["path"])
        target = safe_join(dest_root, entry["target"])
        path.parent.mkdir(parents=True, exist_ok=True)
        _ensure_within(dest_root, path.parent)
        if target.is_symlink() or not target.is_file():
            raise SnapshotError(f"hardlink target is missing: {entry['target']}")
        if path.is_symlink() or path.exists():
            if path.is_dir() and not path.is_symlink():
                raise SnapshotError(f"refusing to replace directory {entry['path']}")
            path.unlink()
        try:
            os.link(target, path, follow_symlinks=False)
        except OSError as exc:
            raise SnapshotError(
                f"cannot hardlink {entry['path']} to {entry['target']}: {exc.strerror}"
            ) from exc
        os.chmod(path, entry["mode"] & 0o777)
        os.utime(path, ns=(entry["mtime"], entry["mtime"]))

    def _walk(
        self,
        root: Path,
        directory: Path,
        warnings: list[str],
        entries: list[dict],
        seen_inodes: dict[tuple[int, int], dict],
    ) -> None:
        try:
            children = list(os.scandir(directory))
        except OSError as exc:
            rel = "." if directory == root else directory.relative_to(root).as_posix()
            warnings.append(f"unreadable directory: {rel}: {exc.strerror}")
            return
        children.sort(key=lambda entry: entry.name)
        for child in children:
            path = Path(child.path)
            rel = path.relative_to(root).as_posix()
            try:
                info = child.stat(follow_symlinks=False)
            except OSError as exc:
                warnings.append(f"unreadable path: {rel}: {exc.strerror}")
                continue
            kind = self._record(path, rel, info, warnings, entries, seen_inodes)
            if kind == "dir":
                self._walk(root, path, warnings, entries, seen_inodes)

    def _record(
        self,
        path: Path,
        rel: str,
        info: os.stat_result,
        warnings: list[str],
        entries: list[dict],
        seen_inodes: dict[tuple[int, int], dict],
    ) -> str:
        mode = info.st_mode
        if stat.S_ISLNK(mode):
            entries.append(
                {
                    "path": rel,
                    "type": "symlink",
                    "mode": mode,
                    "size": info.st_size,
                    "mtime": info.st_mtime_ns,
                    "target": os.readlink(path),
                    "chunks": [],
                }
            )
            return "symlink"
        if stat.S_ISDIR(mode):
            entries.append(
                {
                    "path": rel,
                    "type": "dir",
                    "mode": mode,
                    "size": 0,
                    "mtime": info.st_mtime_ns,
                    "chunks": [],
                }
            )
            return "dir"
        if stat.S_ISREG(mode):
            inode_key = (info.st_dev, info.st_ino)
            # A second name for an inode already chunked in this backup is a hardlink.
            if info.st_nlink > 1 and inode_key in seen_inodes:
                canonical = seen_inodes[inode_key]
                entries.append(
                    {
                        "path": rel,
                        "type": "hardlink",
                        "mode": canonical["mode"],
                        "size": canonical["size"],
                        "mtime": canonical["mtime"],
                        "target": canonical["path"],
                        "chunks": [],
                    }
                )
                return "hardlink"
            chunks, size, warning = self._chunk_regular(path, rel, info.st_size)
            if warning:
                warnings.append(warning)
            entry = {
                "path": rel,
                "type": "file",
                "mode": mode,
                "size": size,
                "mtime": info.st_mtime_ns,
                "chunks": chunks,
            }
            entries.append(entry)
            if info.st_nlink > 1:
                seen_inodes[inode_key] = entry
            return "file"
        if stat.S_ISSOCK(mode):
            warnings.append(f"skipped socket: {rel}")
            return "skip"
        if stat.S_ISCHR(mode) or stat.S_ISBLK(mode):
            warnings.append(f"skipped device: {rel}")
            return "skip"
        if stat.S_ISFIFO(mode):
            warnings.append(f"skipped fifo: {rel}")
            return "skip"
        warnings.append(f"skipped unsupported file: {rel}")
        return "skip"

    def _chunk_regular(self, path: Path, rel: str, expected_size: int) -> tuple[list[str], int, str | None]:
        fd = -1
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise SnapshotError(f"not a regular file: {rel}")
            handle = os.fdopen(fd, "rb")
            fd = -1
        except OSError as exc:
            raise SnapshotError(f"cannot read {rel}: {exc.strerror}") from exc
        finally:
            if fd >= 0:
                os.close(fd)
        chunks: list[str] = []
        total = 0
        with handle:
            for piece in iter_file_chunks(
                handle,
                min_size=self.min_size,
                avg_size=self.avg_size,
                max_size=self.max_size,
            ):
                total += len(piece)
                chunks.append(self.put_chunk(piece))
        warning = None
        if total != expected_size:
            warning = f"file changed while reading: {rel}"
        return chunks, total, warning


def _read_header(root: Path) -> dict:
    path = root / HEADER_NAME
    if not path.is_file():
        raise SnapshotError(f"not a snapshot-store repository: {root}")
    try:
        header = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SnapshotError("header.json is not valid JSON") from exc
    if not isinstance(header, dict) or header.get("magic") != MAGIC or header.get("version") != 1:
        raise SnapshotError("unsupported repository header")
    if header.get("cipher") != "aes-256-gcm":
        raise SnapshotError("unsupported cipher")
    return header


def _check_verifier(key: bytes, header: dict) -> None:
    try:
        blob = bytes.fromhex(header["verifier"])
    except (KeyError, ValueError, TypeError) as exc:
        raise SnapshotError("repository header is missing a key verifier") from exc
    try:
        plain = unseal(key, blob, VERIFIER_AAD)
    except IntegrityError as exc:
        raise SnapshotError("wrong passphrase or key") from exc
    if len(plain) != len(VERIFIER_PLAINTEXT) or not hmac.compare_digest(plain, VERIFIER_PLAINTEXT):
        raise SnapshotError("wrong passphrase or key")


def _ensure_within(dest_root: Path, path: Path) -> None:
    try:
        path.resolve().relative_to(dest_root)
    except ValueError as exc:
        raise SnapshotError(f"path escapes destination: {path}") from exc
