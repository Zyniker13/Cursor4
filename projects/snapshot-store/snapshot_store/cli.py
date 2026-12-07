"""Command-line interface for snapshot-store."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from snapshot_store import __version__
from snapshot_store.errors import SnapshotError
from snapshot_store.fastcdc import DEFAULT_AVG_SIZE, DEFAULT_MAX_SIZE, DEFAULT_MIN_SIZE
from snapshot_store.repo import Repository, read_key_file, read_passphrase_file


def build_parser() -> argparse.ArgumentParser:
    auth = argparse.ArgumentParser(add_help=False)
    group = auth.add_mutually_exclusive_group()
    group.add_argument("--key-file", type=Path, help="32-byte repository key file")
    group.add_argument(
        "--passphrase-file",
        type=Path,
        help="file containing the passphrase (one trailing newline is ignored)",
    )
    group.add_argument("--passphrase", help="passphrase string (prefer --passphrase-file)")

    parser = argparse.ArgumentParser(
        prog="snapshot_store",
        description="Content-addressed encrypted directory snapshots (FastCDC + AES-GCM).",
    )
    parser.add_argument("--version", action="version", version=f"snapshot-store {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", parents=[auth], help="create a repository")
    p_init.add_argument("repo", type=Path, metavar="REPO")
    p_init.add_argument("--min-size", type=int, default=DEFAULT_MIN_SIZE)
    p_init.add_argument("--avg-size", type=int, default=DEFAULT_AVG_SIZE)
    p_init.add_argument("--max-size", type=int, default=DEFAULT_MAX_SIZE)
    p_init.set_defaults(func=cmd_init)

    p_backup = sub.add_parser("backup", parents=[auth], help="snapshot a file or directory")
    p_backup.add_argument("repo", type=Path, metavar="REPO")
    p_backup.add_argument("src", type=Path, metavar="SRC")
    p_backup.set_defaults(func=cmd_backup)

    p_restore = sub.add_parser("restore", parents=[auth], help="restore a snapshot")
    p_restore.add_argument("repo", type=Path, metavar="REPO")
    p_restore.add_argument("snapshot_id", metavar="SNAPSHOT_ID")
    p_restore.add_argument("dest", type=Path, metavar="DEST")
    p_restore.set_defaults(func=cmd_restore)

    p_verify = sub.add_parser("verify", parents=[auth], help="re-hash decrypted chunks")
    p_verify.add_argument("repo", type=Path, metavar="REPO")
    p_verify.add_argument("snapshot_id", metavar="SNAPSHOT_ID")
    p_verify.set_defaults(func=cmd_verify)

    p_snaps = sub.add_parser("snapshots", parents=[auth], help="list snapshots")
    p_snaps.add_argument("repo", type=Path, metavar="REPO")
    p_snaps.set_defaults(func=cmd_snapshots)
    return parser


def _passphrase_bytes(args: argparse.Namespace) -> bytes | None:
    if args.passphrase_file is not None:
        return read_passphrase_file(args.passphrase_file)
    if args.passphrase is not None:
        data = args.passphrase.encode("utf-8")
        if data == b"":
            raise SnapshotError("passphrase is empty")
        return data
    return None


def _open_repo(args: argparse.Namespace) -> Repository:
    passphrase = _passphrase_bytes(args)
    key = read_key_file(args.key_file) if args.key_file is not None else None
    if key is None and passphrase is None:
        raise SnapshotError("a --key-file or --passphrase-file is required")
    return Repository.open(args.repo, key=key, passphrase=passphrase)


def cmd_init(args: argparse.Namespace) -> int:
    passphrase = _passphrase_bytes(args)
    if args.key_file is None and passphrase is None:
        raise SnapshotError("init requires --key-file, --passphrase-file, or --passphrase")
    Repository.initialize(
        args.repo,
        key_file=args.key_file,
        passphrase=passphrase,
        min_size=args.min_size,
        avg_size=args.avg_size,
        max_size=args.max_size,
    )
    print(f"initialized {args.repo}")
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    repo = _open_repo(args)
    snapshot_id, warnings = repo.backup(args.src, label=str(args.src))
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    print(snapshot_id)
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    repo = _open_repo(args)
    repo.restore(args.snapshot_id, args.dest)
    print(f"restored {args.snapshot_id}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    repo = _open_repo(args)
    repo.verify(args.snapshot_id)
    print(f"ok {args.snapshot_id}")
    return 0


def cmd_snapshots(args: argparse.Namespace) -> int:
    repo = _open_repo(args)
    for snap in repo.list_snapshots():
        file_count = sum(
            1 for entry in snap["files"] if entry["type"] in ("file", "hardlink")
        )
        print(f"{snap['id']} {snap['time']} {file_count} {snap['root']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except SnapshotError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"error: {exc.strerror or exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        return 130


def console_main() -> None:
    raise SystemExit(main())


if __name__ == "__main__":
    raise SystemExit(main())
