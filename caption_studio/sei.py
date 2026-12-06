"""Insert ATSC A/53 caption SEI messages into an H.264 / HEVC Annex B stream.

The stream must have an access unit delimiter at the start of every access
unit (FFmpeg's ``h264_metadata=aud=insert`` / ``hevc_metadata=aud=insert``),
which makes access units map one-to-one onto the packets FFmpeg reported.
"""
from __future__ import annotations

import struct
from typing import BinaryIO, Callable, Iterator, Optional

_GA94 = b"\xB5\x00\x31GA94\x03"


def _escape(rbsp: bytes) -> bytes:
    """Add emulation prevention bytes."""
    if b"\x00\x00" not in rbsp:
        return rbsp
    out = bytearray()
    zeros = 0
    for b in rbsp:
        if zeros >= 2 and b <= 3:
            out.append(3)
            zeros = 0
        out.append(b)
        zeros = zeros + 1 if b == 0 else 0
    return bytes(out)


def _unescape(data: bytes) -> bytes:
    if b"\x00\x00\x03" not in data:
        return data
    out = bytearray()
    i, n = 0, len(data)
    while i < n:
        j = data.find(b"\x00\x00\x03", i)
        if j < 0:
            out += data[i:]
            break
        out += data[i:j + 2]
        i = j + 3
    return bytes(out)


def caption_sei(cc_data: bytes, hevc: bool) -> bytes:
    """Build a complete SEI NAL unit (with start code) carrying cc_data."""
    count = len(cc_data) // 3
    payload = _GA94 + bytes([0xC0 | (count & 0x1F), 0xFF]) + cc_data + b"\xFF"
    msg = bytearray([0x04])                      # user_data_registered_itu_t_t35
    size = len(payload)
    while size >= 255:
        msg.append(0xFF)
        size -= 255
    msg.append(size)
    msg += payload
    msg.append(0x80)                             # rbsp trailing bits
    header = b"\x4E\x01" if hevc else b"\x06"
    return b"\x00\x00\x00\x01" + header + _escape(bytes(msg))


def _strip_caption_messages(nal: bytes, hevc: bool) -> Optional[bytes]:
    """Remove existing A/53 caption messages from an SEI NAL.

    ``nal`` excludes the start code.  Returns the rewritten NAL, or None when
    nothing is left.  Returns the NAL untouched if it cannot be parsed.
    """
    hdr = 2 if hevc else 1
    body = _unescape(nal[hdr:])
    if _GA94[:7] not in body:
        return nal
    i, kept, changed = 0, bytearray(), False
    try:
        while i < len(body) - 1:                 # last byte is trailing bits
            start = i
            ptype = 0
            while body[i] == 0xFF:
                ptype += 255
                i += 1
            ptype += body[i]
            i += 1
            psize = 0
            while body[i] == 0xFF:
                psize += 255
                i += 1
            psize += body[i]
            i += 1
            if i + psize > len(body):
                return nal
            if ptype == 4 and body[i:i + 7] == _GA94[:7]:
                changed = True
            else:
                kept += body[start:i + psize]
            i += psize
    except IndexError:
        return nal
    if not changed:
        return nal
    if not kept:
        return None
    return nal[:hdr] + _escape(bytes(kept) + b"\x80")


class _NalReader:
    """Streaming Annex B reader that yields NAL units without start codes."""

    def __init__(self, fh: BinaryIO, chunk: int = 4 << 20):
        self.fh = fh
        self.chunk = chunk
        self.buf = bytearray()
        self.eof = False
        self.started = False

    def _fill(self) -> bool:
        if self.eof:
            return False
        data = self.fh.read(self.chunk)
        if not data:
            self.eof = True
            return False
        self.buf += data
        return True

    def __iter__(self):
        return self

    def __next__(self) -> bytes:
        if not self.started:
            while True:
                i = self.buf.find(b"\x00\x00\x01")
                if i >= 0:
                    del self.buf[:i + 3]
                    self.started = True
                    break
                if not self._fill():
                    raise StopIteration
        search = 0
        while True:
            i = self.buf.find(b"\x00\x00\x01", search)
            if i >= 0:
                end = i
                while end > 0 and self.buf[end - 1] == 0:   # trailing zero bytes
                    end -= 1
                nal = bytes(self.buf[:end])
                del self.buf[:i + 3]
                return nal
            search = max(0, len(self.buf) - 2)
            if not self._fill():
                if not self.buf:
                    raise StopIteration
                nal = bytes(self.buf)
                self.buf.clear()
                return nal


def access_units(src: BinaryIO, cc_for_au: Callable[[int], bytes],
                 hevc: bool = False) -> Iterator[bytes]:
    """Yield each access unit of ``src`` (Annex B) with a caption SEI added.

    ``cc_for_au(n)`` returns the cc_data for the n-th access unit in stream
    (decode) order.  Existing A/53 caption messages are removed.
    """
    START = b"\x00\x00\x00\x01"
    au = -1
    cur = bytearray()
    seen_vcl = True          # so the very first delimiter opens unit 0
    sei_done = True
    for nal in _NalReader(src):
        if not nal:
            continue
        if hevc:
            ntype = (nal[0] >> 1) & 0x3F
            is_aud, is_vcl, is_sei = ntype == 35, ntype < 32, ntype == 39
        else:
            ntype = nal[0] & 0x1F
            is_aud, is_vcl, is_sei = ntype == 9, 1 <= ntype <= 5, ntype == 6
        if is_aud:
            if not seen_vcl:
                continue                         # duplicate delimiter
            if cur:
                yield bytes(cur)
                cur.clear()
            au += 1
            seen_vcl = False
            sei_done = False
        elif is_sei:
            stripped = _strip_caption_messages(nal, hevc)
            if stripped is None:
                continue
            nal = stripped
        elif is_vcl:
            seen_vcl = True
            if not sei_done:
                cur += caption_sei(cc_for_au(max(au, 0)), hevc)
                sei_done = True
        cur += START
        cur += nal
    if cur:
        yield bytes(cur)


class IvfWriter:
    """Minimal IVF container: lets FFmpeg read back an elementary stream with
    the exact presentation timestamp of every access unit."""

    def __init__(self, fh: BinaryIO, hevc: bool, width: int, height: int,
                 tb_num: int, tb_den: int):
        self.fh = fh
        fourcc = b"HEVC" if hevc else b"H264"
        fh.write(b"DKIF" + struct.pack("<HH4sHHIIII", 0, 32, fourcc,
                                       width & 0xFFFF, height & 0xFFFF,
                                       tb_den, tb_num, 0, 0))

    def write(self, data: bytes, pts: int) -> None:
        self.fh.write(struct.pack("<IQ", len(data), pts & 0xFFFFFFFFFFFFFFFF))
        self.fh.write(data)
