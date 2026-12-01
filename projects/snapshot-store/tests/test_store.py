"""Repository CLI: round trip, dedup, verify, and passphrase unlock."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from snapshot_store.errors import SnapshotError
from snapshot_store.fastcdc import iter_chunks
from snapshot_store.repo import Repository, safe_join

ROOT = Path(__file__).resolve().parents[1]


def run(*args: object) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    previous = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(ROOT) if not previous else str(ROOT) + os.pathsep + previous
    return subprocess.run(
        [sys.executable, "-m", "snapshot_store", *[str(arg) for arg in args]],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def check(result: subprocess.CompletedProcess[str]) -> subprocess.CompletedProcess[str]:
    assert result.returncode == 0, f"stdout={result.stdout!r}\nstderr={result.stderr!r}"
    return result


def chunk_files(repo: Path) -> list[Path]:
    root = repo / "chunks"
    if not root.exists():
        return []
    return [path for path in root.rglob("*") if path.is_file() and not path.name.startswith(".")]


def test_cli_help():
    result = check(run("--help"))
    for name in ("init", "backup", "restore", "verify", "snapshots"):
        assert name in result.stdout


def test_init_key_file_and_validation(tmp_path: Path):
    repo = tmp_path / "repo"
    key = tmp_path / "keys" / "store.key"
    short = tmp_path / "short.key"
    short.write_bytes(b"x" * 16)
    rejected = run("init", repo, "--key-file", short)
    assert rejected.returncode != 0

    created = check(run("init", repo, "--key-file", key))
    assert "initialized" in created.stdout
    assert key.is_file()
    assert len(key.read_bytes()) == 32
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    header = json.loads((repo / "header.json").read_text(encoding="utf-8"))
    assert header["magic"] == "snapshot-store"
    assert header["kdf"]["method"] == "key-file"
    assert header["chunking"]["algorithm"] == "fastcdc"
    assert (repo / "chunks").is_dir()
    assert (repo / "snapshots").is_dir()
    again = run("init", repo, "--key-file", key)
    assert again.returncode != 0

    other = tmp_path / "other"
    existing = tmp_path / "existing.key"
    raw = os.urandom(32)
    existing.write_bytes(raw)
    os.chmod(existing, 0o600)
    check(run("init", other, "--key-file", existing))
    assert existing.read_bytes() == raw

    bad_sizes = tmp_path / "bad-sizes"
    refused = run(
        "init",
        bad_sizes,
        "--key-file",
        tmp_path / "k2.key",
        "--min-size",
        "4096",
        "--avg-size",
        "1024",
        "--max-size",
        "8192",
    )
    assert refused.returncode != 0


def test_roundtrip_nested_empty_symlink_and_skips(tmp_path: Path):
    repo = tmp_path / "repo"
    key = tmp_path / "key.bin"
    src = tmp_path / "src"
    nested = src / "nested" / "dir"
    nested.mkdir(parents=True)
    (src / "nested" / "empty-dir").mkdir()
    empty = src / "empty"
    empty.write_bytes(b"")
    os.chmod(empty, 0o640)
    payload = b"hello nested\nUNIQUE-PLAINTEXT-MARKER-9f3a"
    text = nested / "file.txt"
    text.write_bytes(payload)
    os.chmod(text, 0o664)
    os.chmod(nested, 0o750)
    stamp = 1_700_000_000_123456789
    os.utime(text, ns=(stamp, stamp))
    recorded_mtime = text.stat().st_mtime_ns
    binary = src / "top.bin"
    binary.write_bytes(bytes(range(256)) * 4)
    os.chmod(binary, 0o600)
    (src / "nested" / "dirlink").symlink_to("dir")
    (src / "nested" / "filelink").symlink_to("dir/file.txt")
    (src / "nested" / "broken").symlink_to("missing-target")
    (src / "café.txt").write_text("café", encoding="utf-8")
    devices = src / "devices"
    devices.mkdir()
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(os.fspath(devices / "app.sock"))
    os.mkfifo(devices / "pipe")
    try:
        check(run("init", repo, "--key-file", key))
        backed = check(run("backup", repo, src, "--key-file", key))
    finally:
        sock.close()
    snapshot_id = backed.stdout.strip()
    assert len(snapshot_id) == 64
    assert "skipped socket: devices/app.sock" in backed.stderr
    assert "skipped fifo: devices/pipe" in backed.stderr
    assert b"UNIQUE-PLAINTEXT-MARKER-9f3a" not in (repo / "snapshots" / snapshot_id).read_bytes()
    for blob in chunk_files(repo):
        assert b"UNIQUE-PLAINTEXT-MARKER-9f3a" not in blob.read_bytes()

    opened = Repository.open(repo, key=key.read_bytes())
    manifest = opened.load_snapshot(snapshot_id)
    assert manifest["root"] == str(src)
    assert any(item.startswith("skipped socket:") for item in manifest["warnings"])
    assert any(item.startswith("skipped fifo:") for item in manifest["warnings"])
    stored = {entry["path"]: entry for entry in manifest["files"]}
    assert stored["empty"]["type"] == "file"
    assert stored["empty"]["size"] == 0
    assert stored["empty"]["chunks"] == []
    assert stored["nested/dirlink"]["type"] == "symlink"
    assert stored["nested/dirlink"]["target"] == "dir"
    assert "nested/dirlink/file.txt" not in stored

    checked = check(run("verify", repo, snapshot_id, "--key-file", key))
    assert snapshot_id in checked.stdout
    listed = check(run("snapshots", repo, "--key-file", key))
    assert snapshot_id in listed.stdout

    dest = tmp_path / "dest"
    check(run("restore", repo, snapshot_id, dest, "--key-file", key))
    assert (dest / "empty").read_bytes() == b""
    assert stat.S_IMODE((dest / "empty").stat().st_mode) & 0o777 == 0o640
    assert (dest / "nested" / "dir" / "file.txt").read_bytes() == payload
    assert stat.S_IMODE((dest / "nested" / "dir" / "file.txt").stat().st_mode) & 0o777 == 0o664
    assert (dest / "nested" / "dir" / "file.txt").stat().st_mtime_ns == recorded_mtime
    assert stat.S_IMODE((dest / "nested" / "dir").stat().st_mode) & 0o777 == 0o750
    assert (dest / "top.bin").read_bytes() == bytes(range(256)) * 4
    assert stat.S_IMODE((dest / "top.bin").stat().st_mode) & 0o777 == 0o600
    assert (dest / "nested" / "empty-dir").is_dir()
    assert (dest / "café.txt").read_text(encoding="utf-8") == "café"
    link = dest / "nested" / "dirlink"
    assert stat.S_ISLNK(link.lstat().st_mode)
    assert os.readlink(link) == "dir"
    assert os.readlink(dest / "nested" / "filelink") == "dir/file.txt"
    assert os.readlink(dest / "nested" / "broken") == "missing-target"
    walked: list[str] = []
    for dirpath, _dirnames, filenames in os.walk(dest, followlinks=False):
        for name in filenames:
            walked.append((Path(dirpath) / name).relative_to(dest).as_posix())
    assert "nested/dirlink/file.txt" not in walked
    assert not (dest / "devices" / "app.sock").exists()
    assert not (dest / "devices" / "pipe").exists()
    assert (dest / "devices").is_dir()


def test_dedup_identical_files_and_second_snapshot(tmp_path: Path):
    repo = tmp_path / "repo"
    key = tmp_path / "key.bin"
    src = tmp_path / "src"
    src.mkdir()
    data = b"UNIQUE-PLAINTEXT-MARKER-0123456789abcdef" + os.urandom(50_000)
    (src / "a.bin").write_bytes(data)
    check(
        run(
            "init",
            repo,
            "--key-file",
            key,
            "--min-size",
            "64",
            "--avg-size",
            "256",
            "--max-size",
            "1024",
        )
    )
    header = json.loads((repo / "header.json").read_text(encoding="utf-8"))
    assert header["chunking"]["min"] == 64
    assert header["chunking"]["avg"] == 256
    assert header["chunking"]["max"] == 1024
    parts = list(iter_chunks(data, min_size=64, avg_size=256, max_size=1024))
    expect = [hashlib.sha256(part).hexdigest() for part in parts]
    assert len(expect) >= 10

    first = check(run("backup", repo, src, "--key-file", key)).stdout.strip()
    names = {path.name for path in chunk_files(repo)}
    assert names == set(expect)
    for part in parts:
        digest = hashlib.sha256(part).hexdigest()
        blob_path = repo / "chunks" / digest[:2] / digest[2:4] / digest
        blob = blob_path.read_bytes()
        assert part not in blob
        assert len(blob) == len(part) + 28
    manifest = Repository.open(repo, key=key.read_bytes()).load_snapshot(first)
    stored = next(entry for entry in manifest["files"] if entry["path"] == "a.bin")
    assert stored["chunks"] == expect
    assert stored["size"] == len(data)

    before = {path.relative_to(repo).as_posix(): path.read_bytes() for path in chunk_files(repo)}
    (src / "copy.bin").write_bytes(data)
    second = check(run("backup", repo, src, "--key-file", key)).stdout.strip()
    assert second != first
    after = {path.relative_to(repo).as_posix(): path.read_bytes() for path in chunk_files(repo)}
    assert after == before

    third = check(run("backup", repo, src, "--key-file", key)).stdout.strip()
    assert third not in (first, second)
    assert {path.relative_to(repo).as_posix(): path.read_bytes() for path in chunk_files(repo)} == before
    snapshots = [path for path in (repo / "snapshots").iterdir() if path.is_file()]
    assert len(snapshots) == 3
    listed = check(run("snapshots", repo, "--key-file", key)).stdout
    assert first in listed and second in listed and third in listed

    dest = tmp_path / "dest"
    check(run("restore", repo, second, dest, "--key-file", key))
    assert (dest / "a.bin").read_bytes() == data
    assert (dest / "copy.bin").read_bytes() == data


def test_verify_fails_when_chunk_flipped(tmp_path: Path):
    repo = tmp_path / "repo"
    key = tmp_path / "key.bin"
    src = tmp_path / "src"
    src.mkdir()
    (src / "note.txt").write_bytes(b"please authenticate this payload\n" + os.urandom(2048))
    check(run("init", repo, "--key-file", key))
    snapshot_id = check(run("backup", repo, src, "--key-file", key)).stdout.strip()
    check(run("verify", repo, snapshot_id, "--key-file", key))

    target = chunk_files(repo)[0]
    original = bytearray(target.read_bytes())
    original[len(original) // 2] ^= 0x01
    target.write_bytes(original)
    failed = run("verify", repo, snapshot_id, "--key-file", key)
    assert failed.returncode != 0
    assert "error:" in failed.stderr
    refused = run("restore", repo, snapshot_id, tmp_path / "dest", "--key-file", key)
    assert refused.returncode != 0


def test_passphrase_backup_restore_fresh_process(tmp_path: Path):
    repo = tmp_path / "repo"
    src = tmp_path / "src"
    src.mkdir()
    (src / "hello.txt").write_bytes(b"hello snapshot-store plaintext")
    passphrase = tmp_path / "pass.txt"
    passphrase.write_bytes(b"s3cret-passphrase\n")

    check(run("init", repo, "--passphrase-file", passphrase))
    header_bytes = (repo / "header.json").read_bytes()
    assert b"s3cret-passphrase" not in header_bytes
    header = json.loads(header_bytes.decode("utf-8"))
    assert header["kdf"]["method"] == "scrypt"
    assert header["kdf"]["n"] == 16384
    assert len(bytes.fromhex(header["kdf"]["salt"])) == 32

    snapshot_id = check(run("backup", repo, src, "--passphrase-file", passphrase)).stdout.strip()
    check(run("verify", repo, snapshot_id, "--passphrase-file", passphrase))
    listed = check(run("snapshots", repo, "--passphrase-file", passphrase))
    assert snapshot_id in listed.stdout
    dest = tmp_path / "dest"
    check(run("restore", repo, snapshot_id, dest, "--passphrase-file", passphrase))
    assert (dest / "hello.txt").read_bytes() == b"hello snapshot-store plaintext"

    wrong = tmp_path / "wrong.txt"
    wrong.write_text("nope\n", encoding="utf-8")
    rejected = run("restore", repo, snapshot_id, tmp_path / "nope", "--passphrase-file", wrong)
    assert rejected.returncode != 0
    assert "error:" in rejected.stderr


def test_hardlink_restores_same_inode_and_one_chunk_sequence(tmp_path: Path):
    repo = tmp_path / "repo"
    key = tmp_path / "key.bin"
    src = tmp_path / "src"
    src.mkdir()
    payload = b"HARDLINK-MARKER-9c1e" + os.urandom(8000)
    original = src / "original.bin"
    original.write_bytes(payload)
    os.chmod(original, 0o640)
    link = src / "nested" / "link.bin"
    link.parent.mkdir()
    os.link(original, link)
    assert os.path.samefile(original, link)

    check(
        run(
            "init",
            repo,
            "--key-file",
            key,
            "--min-size",
            "64",
            "--avg-size",
            "256",
            "--max-size",
            "1024",
        )
    )
    backed = check(run("backup", repo, src, "--key-file", key))
    snapshot_id = backed.stdout.strip()
    manifest = Repository.open(repo, key=key.read_bytes()).load_snapshot(snapshot_id)
    files = [entry for entry in manifest["files"] if entry["type"] == "file"]
    hardlinks = [entry for entry in manifest["files"] if entry["type"] == "hardlink"]
    assert len(files) == 1
    assert len(hardlinks) == 1
    assert {files[0]["path"], hardlinks[0]["path"]} == {"original.bin", "nested/link.bin"}
    assert hardlinks[0]["chunks"] == []
    assert hardlinks[0]["target"] == files[0]["path"]
    assert files[0]["size"] == len(payload)
    assert hardlinks[0]["size"] == len(payload)
    sequence = files[0]["chunks"]
    assert sequence
    assert [entry["chunks"] for entry in manifest["files"] if entry["chunks"]] == [sequence]
    assert {path.name for path in chunk_files(repo)} == set(sequence)
    snapshot_blob = (repo / "snapshots" / snapshot_id).read_bytes()
    assert b"HARDLINK-MARKER-9c1e" not in snapshot_blob
    for blob in chunk_files(repo):
        assert b"HARDLINK-MARKER-9c1e" not in blob.read_bytes()

    check(run("verify", repo, snapshot_id, "--key-file", key))
    dest = tmp_path / "dest"
    check(run("restore", repo, snapshot_id, dest, "--key-file", key))
    restored_original = dest / "original.bin"
    restored_link = dest / "nested" / "link.bin"
    assert restored_original.read_bytes() == payload
    assert restored_link.read_bytes() == payload
    assert os.path.samefile(restored_original, restored_link)
    assert restored_original.stat().st_ino == restored_link.stat().st_ino
    assert restored_original.stat().st_nlink == 2
    assert stat.S_IMODE(restored_original.stat().st_mode) & 0o777 == 0o640
    assert stat.S_IMODE(restored_link.stat().st_mode) & 0o777 == 0o640


def test_safe_join_rejects_escape(tmp_path: Path):
    dest = tmp_path / "dest"
    dest.mkdir()
    with pytest.raises(SnapshotError):
        safe_join(dest, "../etc/passwd")
    with pytest.raises(SnapshotError):
        safe_join(dest, "/etc/passwd")
    with pytest.raises(SnapshotError):
        safe_join(dest, "foo/../../x")
    assert safe_join(dest, "a/b.txt") == dest.resolve() / "a" / "b.txt"
