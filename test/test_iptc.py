"""Repair of the IPTC-NAA tag in synthetic TIFF files."""

import struct

import pytest

from omeka2dsp.iptc import IPTC, PHOTOSHOP, IptcError, repair

RECORDS = b"\x1c\x02\x00\x00\x02\x00\x02\x1c\x02\x05\x00\x03abc"  # 15 bytes


def tiff(order, payload, kind=4, tag=IPTC, others=()):
    """A TIFF with one IFD. Each entry is a tag, with the IPTC entry in tag order."""
    big = order == ">"
    tags = sorted([*others, tag])
    start = 8 + 2 + 12 * len(tags) + 4
    data = bytearray(b"MM\x00*" if big else b"II*\x00")
    data += struct.pack(order + "IH", 8, len(tags))
    for item in tags:
        if item == tag:
            size = len(payload) // {1: 1, 2: 1, 4: 4, 7: 1}[kind]
            data += struct.pack(order + "HHII", item, kind, size, start)
        else:
            data += struct.pack(order + "HHII", item, 3, 1, 0)
    data += struct.pack(order + "I", 0) + payload
    return bytes(data)


def entry_range(content):
    """The byte range of the IPTC entry in a one-IFD file."""
    order = ">" if content[:2] == b"MM" else "<"
    (count,) = struct.unpack_from(order + "H", content, 8)
    for i in range(count):
        at = 10 + 12 * i
        if struct.unpack_from(order + "H", content, at)[0] == IPTC:
            return range(at, at + 12)
    raise AssertionError("no IPTC entry")


PAYLOAD = RECORDS + b"\x00"  # 16 bytes: valid for LONG


def test_big_endian_long_is_patched_in_the_entry_only():
    content = tiff(">", PAYLOAD)
    fixed, change = repair(content)
    assert change and "LONG -> UNDEFINED" in change
    assert len(fixed) == len(content)
    differing = [i for i, (a, b) in enumerate(zip(content, fixed)) if a != b]
    assert differing and set(differing) <= set(entry_range(content))
    assert struct.unpack_from(">HHI", fixed, entry_range(content).start) == (
        IPTC,
        7,
        16,
    )
    assert repair(content)[0] == fixed


def test_little_endian_long_is_unchanged():
    content = tiff("<", PAYLOAD)
    assert repair(content) == (content, None)
    assert repair(content)[0] is content


@pytest.mark.parametrize("kind", [1, 2, 7])
def test_big_endian_types_other_than_long_are_unchanged(kind):
    content = tiff(">", PAYLOAD, kind=kind)
    fixed, change = repair(content)
    assert fixed is content and change is None


@pytest.mark.parametrize(
    "content", [b"%PDF-1.7 text", b"\xff\xd8\xff\xe0jpeg", b"", b"II*\x00", b"MM\x00*"]
)
def test_other_files_are_unchanged(content):
    fixed, change = repair(content)
    assert fixed is content and change is None


def test_truncated_tiff_is_unchanged():
    content = tiff(">", PAYLOAD)
    for cut in (9, 12, 30, len(content) - 4):
        assert repair(content[:cut])[1] is None


def test_photoshop_data_moves_to_the_photoshop_tag():
    content = tiff("<", b"8BIM" + bytes(12), kind=1)
    fixed, change = repair(content)
    assert change and "Photoshop" in change
    assert struct.unpack_from("<HHI", fixed, 10) == (PHOTOSHOP, 1, 16)
    again, second = repair(fixed)
    assert again == fixed and second is None


def test_photoshop_data_with_taken_photoshop_tag_is_an_error():
    content = tiff("<", b"8BIM" + bytes(12), kind=1, others=(PHOTOSHOP,))
    with pytest.raises(IptcError, match="by hand"):
        repair(content)


def test_photoshop_data_that_breaks_the_tag_order_is_an_error():
    content = tiff("<", b"8BIM" + bytes(12), kind=1, others=(0x8500,))
    with pytest.raises(IptcError):
        repair(content)


def test_garbage_payload_is_an_error():
    with pytest.raises(IptcError, match="no IPTC records"):
        repair(tiff(">", b"garbage!" * 2))


def test_repair_is_idempotent():
    fixed, change = repair(tiff(">", PAYLOAD))
    again, second = repair(fixed)
    assert change and again == fixed and second is None
