# snapshot-store

Content-addressed encrypted directory snapshots. Files are split with FastCDC, each plaintext chunk is named by its SHA-256, and the bytes on disk are AES-256-GCM. A second backup of the same bytes does not store a second copy of the ciphertext. Names that share an inode in one backup are stored once and restored as hard links.

Python 3.11+. The only runtime dependency is `cryptography` (AES-GCM and scrypt). FastCDC and the snapshot format are implemented here; this project does not wrap restic, borg, or duplicacy.

## Install

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

## Commands

```bash
.venv/bin/python -m snapshot_store init REPO --passphrase-file pass.txt
.venv/bin/python -m snapshot_store init REPO --key-file /secure/store.key
.venv/bin/python -m snapshot_store backup REPO SRC --passphrase-file pass.txt
.venv/bin/python -m snapshot_store snapshots REPO --passphrase-file pass.txt
.venv/bin/python -m snapshot_store verify REPO SNAPSHOT_ID --passphrase-file pass.txt
.venv/bin/python -m snapshot_store restore REPO SNAPSHOT_ID DEST --passphrase-file pass.txt
```

`init` takes exactly one of `--key-file`, `--passphrase-file`, or `--passphrase`. Later commands need the same secret the repository was created with. `--passphrase-file` is the file's bytes with one trailing newline removed. An existing `--key-file` must already be 32 bytes and is left unchanged; a missing one is created mode `0600` and is not copied into the repository.

Chunk bounds are fixed at `init` (defaults `16 KiB / 64 KiB / 256 KiB`):

```bash
.venv/bin/python -m snapshot_store init REPO --key-file key.bin \
  --min-size 65536 --avg-size 262144 --max-size 1048576
```

`backup` prints the new snapshot id on stdout and any skip warnings on stderr. `snapshots` prints one line per snapshot:

```text
<snapshot-id> <unix-time> <file-count> <root-label>
```

`file-count` counts regular files and hard link names. Directories and symlinks are not included.

`verify` prints `ok <snapshot-id>` or exits 1. `restore` recreates the tree under `DEST`.

Passing `SRC` as a directory stores paths relative to that directory. Passing a single file or symlink stores that one name. The root label recorded in the snapshot is the path you passed.

## On-disk layout

```text
REPO/
  header.json                 plaintext repository header
  chunks/ab/cd/<64-hex>       one encrypted chunk
  snapshots/<64-hex>          one encrypted snapshot manifest
```

`header.json` is the header. `chunks/` is the chunk directory (two hex-digit levels, then the full plaintext SHA-256 as the filename). `snapshots/` is the snapshot list; each filename is the snapshot id. Snapshot files are not JSON. They use the same AES-GCM envelope as chunks.

Nothing under `chunks/` or `snapshots/` is readable without the store key. Identical plaintext is still visible: the chunk filename is the plaintext hash.

### header.json

Pretty-printed JSON. Either a key file or scrypt:

```json
{
  "magic": "snapshot-store",
  "version": 1,
  "cipher": "aes-256-gcm",
  "kdf": { "method": "key-file" },
  "chunking": {
    "algorithm": "fastcdc",
    "normalization": 1,
    "gear": "md5-64byte-seed",
    "min": 16384,
    "avg": 65536,
    "max": 262144
  },
  "verifier": "<hex nonce||ciphertext||tag>",
  "created": 1733012345
}
```

Passphrase repositories replace `kdf` with:

```json
{
  "method": "scrypt",
  "salt": "<64 hex chars, 32 random bytes>",
  "n": 16384,
  "r": 8,
  "p": 1,
  "length": 32
}
```

The passphrase is never written down. The salt is only in the header. `verifier` is an AES-GCM blob of the ASCII string `snapshot-store-ok` under the associated data `snapshot-store/verifier`. Opening the repository decrypts it and rejects the wrong key.

### Chunk and manifest envelope

```text
offset 0  : 12-byte random nonce
offset 12 : AES-256-GCM ciphertext, including the 16-byte tag
```

Associated data binds the role:

| object | associated data |
| --- | --- |
| chunk | `snapshot-store/chunk/` + lowercase hex SHA-256 of the plaintext |
| manifest | `snapshot-store/manifest/` + snapshot id |
| verifier | `snapshot-store/verifier` |

The chunk id is SHA-256 of the plaintext chunk. `backup` does not rewrite a chunk file that is already stored under that id, so a later snapshot reuses the ciphertext bytes. If `verify` reports a corrupt chunk, delete that file and run `backup` again; an existing filename is not replaced automatically.

### Snapshot manifest

Manifests are JSON, then encrypted with the envelope above. The snapshot id is the SHA-256 of the canonical JSON of every field except `id` (`sort_keys`, no extra whitespace, non-ASCII escaped). Plaintext shape:

```json
{
  "version": 1,
  "id": "<64 hex>",
  "time": 1733012345,
  "time_ns": 1733012345123456789,
  "root": "/data/photos",
  "warnings": ["skipped socket: run/app.sock"],
  "files": [
    {
      "path": "album",
      "type": "dir",
      "mode": 16877,
      "size": 0,
      "mtime": 1733012000000000000,
      "chunks": []
    },
    {
      "path": "album/cat.jpg",
      "type": "file",
      "mode": 33188,
      "size": 12011,
      "mtime": 1733012000000000000,
      "chunks": ["<sha256 hex of plaintext chunk>", "<sha256 hex>"]
    },
    {
      "path": "album/alias.jpg",
      "type": "symlink",
      "mode": 41471,
      "size": 7,
      "mtime": 1733012000000000000,
      "target": "cat.jpg",
      "chunks": []
    },
    {
      "path": "album/cat-link.jpg",
      "type": "hardlink",
      "mode": 33188,
      "size": 12011,
      "mtime": 1733012000000000000,
      "target": "album/cat.jpg",
      "chunks": []
    }
  ]
}
```

* `time` is Unix seconds. `time_ns` is Unix nanoseconds and keeps two backups of the same tree distinct.
* `root` is the source path label, not a path used during restore.
* `mode` is the raw `st_mode` from `lstat` (type bits included).
* `mtime` is `st_mtime_ns` (nanoseconds since the Unix epoch).
* `chunks` is ordered. Concatenating those plaintext chunks is the file. An empty file has an empty list and no chunk object.
* Paths are relative, use `/`, and never contain `..`.

`restore` writes regular files byte for byte, recreates directories, symlinks, and hard links, and applies `mode & 0o777` on regular files and directories. Symlink permissions are left to the operating system. File and directory mtimes are restored. Symlink targets are stored and recreated as given; they are not followed while reading or writing the snapshot. Hard links are recreated with `link` to the file entry named by `target`, so those paths are one inode again. Sockets, block devices, character devices, and FIFOs are skipped. A warning is stored in the manifest and printed to stderr. Backup still exits 0.

### Hard links

Within one backup, regular files that share `(st_dev, st_ino)` are one object. The first name visited (sorted directory order, depth-first) is a `file` and owns the chunk list. Each later name is a `hardlink` with an empty `chunks` list and `target` set to that file path. `mode`, `size`, and `mtime` on the hard link entry repeat the file entry, so permission bits round-trip through the shared inode. A name whose other links sit outside the source tree stays a normal file. Two files with identical bytes but different inodes still share chunk objects and remain separate files after restore.

## FastCDC

Gear table, for `i` in `0..255`: MD5 of 64 bytes of value `i`, first 8 digest bytes as a big-endian integer.

Masks are the spread-bit FastCDC table (the same constants as the destor reference and fastcdc-rs), indexed by `bits = round(log2(avg))`. Normalization level 1 uses the stricter mask `MASKS[bits + 1]` below the average and the looser mask `MASKS[bits - 1]` from the average through the maximum. A position is a cut when `(gear & mask) == 0`.

Allowed sizes, matching that table: `min` in `[64, 1 MiB]`, `avg` in `[256, 4 MiB]`, `max` in `[1024, 16 MiB]`, with `min <= avg <= max`.

The cut of a buffer is:

1. If the buffer is shorter than or equal to `min`, it is one chunk (or empty).
2. Otherwise the gear hash starts at index `min` with fingerprint 0. The center is `avg`, unless the buffer is shorter than `avg`, in which case the center is the buffer length. The scan itself stops at `max`.
3. While the index is below the center, a hit on the strict mask ends the chunk at that index.
4. From the center to the scan end, a hit on the loose mask ends the chunk at that index.
5. If nothing hits, the chunk runs to the scan end.

A hit at index `i` produces a chunk of length `i`. That byte was mixed into the fingerprint and is the first byte of the next chunk. This is the 2016 FastCDC cut, including sub-minimum skipping.

## Tests

```bash
.venv/bin/pytest
```

## Deferred

These are not implemented:

* Extended attributes (xattrs)
* Sparse files (holes are read and stored as ordinary zero bytes)
* Windows ACLs
* Live database or application-consistent snapshots (no filesystem freeze, VSS, or table lock)

There is also no compression, remote backend, or pack file. Each chunk is its own object.
