# -*- coding: utf-8 -*-
"""Lecture d'entiers et repérage des en-têtes de fichiers connus."""

import struct


def u16be(b, o=0): return struct.unpack_from(">H", b, o)[0]
def u32be(b, o=0): return struct.unpack_from(">I", b, o)[0]
def u16le(b, o=0): return struct.unpack_from("<H", b, o)[0]
def u32le(b, o=0): return struct.unpack_from("<I", b, o)[0]


HEADER_SIGS = [b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a", b"%PDF-",
               b"PK\x03\x04", b"RIFF", b"ID3", b"SQLite format 3\x00", b"8BPS\x00",
               b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07", b"OggS\x00\x02",
               b"fLaC\x00", b"FUJIFILMCCD-RAW", b"!BDN", b"\xfd7zXZ\x00", b"{\\rtf1"]


def looks_like_header(b):
    if len(b) >= 8 and b[4:8] == b"ftyp":
        return True
    return any(b.startswith(s) for s in HEADER_SIGS)
