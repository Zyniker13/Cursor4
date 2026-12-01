"""FastCDC content-defined chunking (Gear hash, normalized masks).

This follows the 2016 FastCDC algorithm used by the destor reference and by
fastcdc-rs v2016, normalization level 1:

* Gear hash ``fp = (fp << 1) + gear[byte]`` over 64-bit wrapping arithmetic.
* Bytes before ``min_size`` are not eligible cut points and are not hashed.
* From ``min_size`` until the center (the average size, or the end of a short
  buffer) the stricter mask is used.
* From the center until ``max_size`` the looser mask is used.
* If no mask hits, the chunk ends at ``max_size`` or at EOF.
* A mask hit at index ``i`` yields a chunk of length ``i``. The byte at ``i``
  was mixed into the hash and is the first byte of the next chunk.

The gear table is the usual MD5 construction: for ``i`` in 0..255, MD5 of 64
bytes of value ``i``, then the first 8 digest bytes as a big-endian integer.
Masks are the spread-bit table indexed by ``round(log2(avg_size))``.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Iterator
from typing import BinaryIO

# Indexed by round(log2(average)). Entries 0-4 are padding. Normalization
# level 1 uses MASKS[bits + 1] below the average and MASKS[bits - 1] above it.
MASKS: tuple[int, ...] = (
    0x0000000000000000,
    0x0000000000000000,
    0x0000000000000000,
    0x0000000000000000,
    0x0000000000000000,
    0x0000000001804110,
    0x0000000001803110,
    0x0000000018035100,
    0x0000001800035300,
    0x0000019000353000,
    0x0000590003530000,
    0x0000D90003530000,
    0x0000D90103530000,
    0x0000D90303530000,
    0x0000D90313530000,
    0x0000D90F03530000,
    0x0000D90303537000,
    0x0000D90703537000,
    0x0000D90707537000,
    0x0000D91707537000,
    0x0000D91747537000,
    0x0000D91767537000,
    0x0000D93767537000,
    0x0000D93777537000,
    0x0000D93777577000,
    0x0000DB3777577000,
)

NORMALIZATION = 1
MIN_MIN_SIZE = 64
MAX_MIN_SIZE = 1_048_576
MIN_AVG_SIZE = 256
MAX_AVG_SIZE = 4_194_304
MIN_MAX_SIZE = 1024
MAX_MAX_SIZE = 16_777_216

# 16 KiB / 64 KiB / 256 KiB. Within the mask table, min <= avg <= max.
DEFAULT_MIN_SIZE = 16 * 1024
DEFAULT_AVG_SIZE = 64 * 1024
DEFAULT_MAX_SIZE = 256 * 1024

_MASK64 = (1 << 64) - 1


def _build_gear() -> tuple[int, ...]:
    table: list[int] = []
    for index in range(256):
        digest = hashlib.md5(bytes([index]) * 64, usedforsecurity=False).digest()
        table.append(int.from_bytes(digest[:8], "big"))
    return tuple(table)


GEAR: tuple[int, ...] = _build_gear()


def logarithm2(value: int) -> int:
    """Round(log2(value)), matching FastCDC mask-bucket selection."""
    return int(round(math.log2(value)))


def masks_for_avg(avg_size: int, normalization: int = NORMALIZATION) -> tuple[int, int]:
    """Return ``(mask_s, mask_l)`` for normalized FastCDC."""
    if isinstance(avg_size, bool) or not isinstance(avg_size, int) or avg_size < 2:
        raise ValueError("avg_size must be an integer >= 2")
    if normalization not in (0, 1, 2, 3):
        raise ValueError("normalization must be 0, 1, 2, or 3")
    bits = logarithm2(avg_size)
    strict = bits + normalization
    loose = bits - normalization
    if loose < 0 or strict >= len(MASKS) or MASKS[strict] == 0 or MASKS[loose] == 0:
        raise ValueError(f"average chunk size {avg_size} is outside the FastCDC mask table")
    return MASKS[strict], MASKS[loose]


def validate_sizes(min_size: int, avg_size: int, max_size: int) -> None:
    sizes = (min_size, avg_size, max_size)
    if any(isinstance(value, bool) or not isinstance(value, int) for value in sizes):
        raise ValueError("chunk sizes must be integers")
    if not (MIN_MIN_SIZE <= min_size <= MAX_MIN_SIZE):
        raise ValueError(f"min_size must be between {MIN_MIN_SIZE} and {MAX_MIN_SIZE}")
    if not (MIN_AVG_SIZE <= avg_size <= MAX_AVG_SIZE):
        raise ValueError(f"avg_size must be between {MIN_AVG_SIZE} and {MAX_AVG_SIZE}")
    if not (MIN_MAX_SIZE <= max_size <= MAX_MAX_SIZE):
        raise ValueError(f"max_size must be between {MIN_MAX_SIZE} and {MAX_MAX_SIZE}")
    if not (min_size <= avg_size <= max_size):
        raise ValueError("chunk sizes must satisfy min <= avg <= max")
    masks_for_avg(avg_size)


def find_cut(
    source: bytes | bytearray | memoryview,
    min_size: int,
    avg_size: int,
    max_size: int,
    mask_s: int,
    mask_l: int,
) -> tuple[int, int]:
    """Return ``(gear_hash, length)`` of the next chunk in ``source``.

    ``length`` is 0 only when ``source`` is empty. The hash is 0 when the
    slice is shorter than ``min_size`` (no bytes were hashed).
    """
    remaining = len(source)
    if remaining <= min_size:
        return 0, remaining
    center = avg_size
    if remaining > max_size:
        remaining = max_size
    elif remaining < center:
        center = remaining
    index = min_size
    gear = GEAR
    fingerprint = 0
    while index < center:
        fingerprint = ((fingerprint << 1) + gear[source[index]]) & _MASK64
        if (fingerprint & mask_s) == 0:
            return fingerprint, index
        index += 1
    last = remaining
    while index < last:
        fingerprint = ((fingerprint << 1) + gear[source[index]]) & _MASK64
        if (fingerprint & mask_l) == 0:
            return fingerprint, index
        index += 1
    return fingerprint, index


def iter_chunks(
    data: bytes,
    *,
    min_size: int,
    avg_size: int,
    max_size: int,
) -> Iterator[bytes]:
    """Yield plaintext chunks of an in-memory buffer."""
    validate_sizes(min_size, avg_size, max_size)
    mask_s, mask_l = masks_for_avg(avg_size)
    view = memoryview(data)
    offset = 0
    total = len(view)
    while offset < total:
        _fingerprint, length = find_cut(
            view[offset:], min_size, avg_size, max_size, mask_s, mask_l
        )
        if length <= 0:
            raise RuntimeError("FastCDC made no progress")
        yield data[offset : offset + length]
        offset += length


def iter_file_chunks(
    fileobj: BinaryIO,
    *,
    min_size: int,
    avg_size: int,
    max_size: int,
    read_size: int = 1024 * 1024,
) -> Iterator[bytes]:
    """Yield chunks from a binary file object.

    The buffer is filled to ``max_size`` (or EOF) before a cut, which is the
    same decision the in-memory chunker makes.
    """
    validate_sizes(min_size, avg_size, max_size)
    if isinstance(read_size, bool) or not isinstance(read_size, int) or read_size < 1:
        raise ValueError("read_size must be an integer >= 1")
    mask_s, mask_l = masks_for_avg(avg_size)
    buf = bytearray()
    eof = False
    while True:
        if not eof and len(buf) < max_size:
            block = fileobj.read(read_size)
            if block:
                buf += block
            else:
                eof = True
            if not eof and len(buf) < max_size:
                continue
        if not buf:
            break
        _fingerprint, length = find_cut(buf, min_size, avg_size, max_size, mask_s, mask_l)
        if length <= 0 or length > len(buf):
            raise RuntimeError("FastCDC produced an invalid cut")
        yield bytes(buf[:length])
        del buf[:length]
