"""FastCDC gear-hash chunking."""

from __future__ import annotations

import hashlib
import io
import random

import pytest

from snapshot_store.fastcdc import (
    GEAR,
    MASKS,
    find_cut,
    iter_chunks,
    iter_file_chunks,
    logarithm2,
    masks_for_avg,
)


def test_gear_table_matches_md5_construction():
    # High 8 bytes of MD5(bytes([i]) * 64), big-endian. First and last entries
    # are the published fastcdc-rs / destor values.
    assert len(GEAR) == 256
    assert len(set(GEAR)) == 256
    assert GEAR[0] == 0x3B5D3C7D207E37DC
    assert GEAR[1] == 0x784D68BA91123086
    assert GEAR[255] == 0xAABD2B2A451504E1
    # Low bits must vary. An all-odd table makes (fp & (2^k-1)) == 0 impossible
    # for the contiguous masks, and also biases the spread-bit masks.
    assert any(value & 1 == 0 for value in GEAR)
    assert any(value & 1 == 1 for value in GEAR)


def test_logarithm_and_normalization_masks():
    assert logarithm2(1024) == 10
    assert logarithm2(1500) == 11
    assert logarithm2(1100) == 10
    assert logarithm2(12288) == 14
    assert logarithm2(24576) == 15
    # avg 256 -> bits 8 -> strict MASKS[9], loose MASKS[7]
    assert masks_for_avg(256) == (MASKS[9], MASKS[7])
    assert masks_for_avg(16384) == (MASKS[15], MASKS[13])
    assert masks_for_avg(65536) == (MASKS[17], MASKS[15])


def test_reference_all_zero_cut():
    """Matches fastcdc-rs v2016: 1024-byte zero chunks and this gear hash."""
    data = bytes(10240)
    mask_s, mask_l = masks_for_avg(256)
    fingerprint, length = find_cut(data, 64, 256, 1024, mask_s, mask_l)
    assert length == 1024
    assert fingerprint == 14169102344523991076
    parts = list(iter_chunks(data, min_size=64, avg_size=256, max_size=1024))
    assert [len(part) for part in parts] == [1024] * 10


@pytest.mark.parametrize("size", [0, 1, 63, 64, 65, 256, 1024, 1025, 5000])
def test_reassembly_and_bounds(size: int):
    data = bytes(i % 256 for i in range(size))
    parts = list(iter_chunks(data, min_size=64, avg_size=256, max_size=1024))
    assert b"".join(parts) == data
    if size == 0:
        assert parts == []
        return
    assert all(1 <= len(part) <= 1024 for part in parts)
    if len(parts) > 1:
        assert all(len(part) >= 64 for part in parts[:-1])


def test_average_is_near_target():
    data = random.Random(5).randbytes(200_000)
    parts = list(iter_chunks(data, min_size=128, avg_size=512, max_size=8192))
    assert b"".join(parts) == data
    lengths = [len(part) for part in parts[:-1]]
    assert len(lengths) > 20
    mean = sum(lengths) / len(lengths)
    assert 200 <= mean <= 2000, mean
    assert min(lengths) >= 128
    assert max(len(part) for part in parts) <= 8192


def test_streaming_matches_buffer():
    data = random.Random(4).randbytes(20_000)
    direct = list(iter_chunks(data, min_size=64, avg_size=256, max_size=1024))
    for read_size in (1, 3, 64, 100, 1024, 99_999):
        streamed = list(
            iter_file_chunks(
                io.BytesIO(data),
                min_size=64,
                avg_size=256,
                max_size=1024,
                read_size=read_size,
            )
        )
        assert streamed == direct


def test_identical_region_yields_shared_plaintext_chunk():
    """Two different prefixes plus one long shared region share a chunk hash.

    Prefix lengths differ by 333, which is not a multiple of the min, average,
    or max size, so a fixed-size chunker would not line the shared bytes up.
    """
    min_size, avg_size, max_size = 64, 256, 1024
    rng = random.Random(20260328)
    prefix_a = rng.randbytes(3000)
    prefix_b = rng.randbytes(3000 + 333)
    shared = rng.randbytes(150_000)
    assert prefix_a != prefix_b

    def pieces(data: bytes) -> list[bytes]:
        return list(
            iter_chunks(data, min_size=min_size, avg_size=avg_size, max_size=max_size)
        )

    chunks_a = pieces(prefix_a + shared)
    chunks_b = pieces(prefix_b + shared)
    assert b"".join(chunks_a) == prefix_a + shared
    assert b"".join(chunks_b) == prefix_b + shared
    hashes_a = [hashlib.sha256(chunk).hexdigest() for chunk in chunks_a]
    hashes_b = [hashlib.sha256(chunk).hexdigest() for chunk in chunks_b]
    assert hashes_a != hashes_b
    by_hash = dict(zip(hashes_a, chunks_a))
    common = set(hashes_a) & set(hashes_b)
    inside = [by_hash[digest] for digest in common if by_hash[digest] in shared]
    assert inside, (
        f"no identical chunk from the shared region "
        f"(chunks {len(chunks_a)} vs {len(chunks_b)}, common hashes {len(common)})"
    )


def test_identical_inputs_are_deterministic():
    data = random.Random(9).randbytes(10_000)
    kwargs = {"min_size": 64, "avg_size": 256, "max_size": 1024}
    assert list(iter_chunks(data, **kwargs)) == list(iter_chunks(data, **kwargs))


def test_reject_bad_sizes():
    with pytest.raises(ValueError):
        list(iter_chunks(b"abc", min_size=1000, avg_size=256, max_size=4096))
    with pytest.raises(ValueError):
        list(iter_chunks(b"abc", min_size=32, avg_size=256, max_size=1024))
