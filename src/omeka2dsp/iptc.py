"""Repair a malformed IPTC tag in a TIFF file before the DSP ingest.

Sipi reads the tag IPTC-NAA (0x83bb) with libtiff, which declares it LONG.
In a big-endian TIFF with type LONG, libtiff swaps the payload in 4-byte words.
Exiv2 then rejects or garbles the IPTC records. The fix changes only the
type and count in the IFD entry. The payload bytes stay as they are.
"""

import struct

IPTC = 0x83BB
PHOTOSHOP = 0x8649
BYTE, LONG, UNDEFINED = 1, 4, 7
TYPE_SIZES = {1: 1, 2: 1, 4: 4, 7: 1}


class IptcError(Exception):
    """The IPTC-NAA tag holds data that this module cannot repair."""


def repair(content: bytes) -> tuple[bytes, str | None]:
    """Return (content, change). Same object and None when nothing changes."""
    try:
        return _repair(content)
    except struct.error, IndexError:
        return content, None  # Unreadable structure: let Sipi judge.


def _repair(content: bytes) -> tuple[bytes, str | None]:
    if content[:4] not in (b"II*\x00", b"MM\x00*"):
        return content, None
    big = content[:2] == b"MM"
    order = ">" if big else "<"
    (ifd,) = struct.unpack_from(order + "I", content, 4)
    (count,) = struct.unpack_from(order + "H", content, ifd)
    entries = [ifd + 2 + 12 * i for i in range(count)]
    tags = [struct.unpack_from(order + "H", content, at)[0] for at in entries]
    if IPTC not in tags:
        return content, None
    index = tags.index(IPTC)
    entry = entries[index]
    _, kind, items = struct.unpack_from(order + "HHI", content, entry)
    if kind not in TYPE_SIZES:
        return content, None
    size = TYPE_SIZES[kind] * items
    if size <= 4:
        start = entry + 8
    else:
        (start,) = struct.unpack_from(order + "I", content, entry + 8)
    if start + size > len(content):
        return content, None
    payload = content[start : start + size]

    if payload[:1] == b"\x1c":
        if not big or kind != LONG:
            return content, None
        change = "IPTC-NAA type LONG -> UNDEFINED (big-endian TIFF)"
        new = (IPTC, UNDEFINED, size)
    elif payload[:4] == b"8BIM":
        following = tags[index + 1 :]
        if PHOTOSHOP in tags or (following and following[0] < PHOTOSHOP):
            raise IptcError(
                "IPTC-NAA tag holds Photoshop data, but the Photoshop tag is "
                "taken or the IFD would lose its order; fix the file by hand"
            )
        change = "Photoshop data moved from IPTC-NAA to the Photoshop tag"
        new = (PHOTOSHOP, BYTE, size)
    else:
        raise IptcError(
            "IPTC-NAA tag holds no IPTC records and no Photoshop data; "
            "fix the file by hand"
        )
    patched = bytearray(content)
    struct.pack_into(order + "HHI", patched, entry, *new)
    return bytes(patched), change
