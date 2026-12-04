# -*- coding: utf-8 -*-
"""Signatures recherchées sur le disque : (préfixe, décalage, famille de carveur)."""




# Signatures : (préfixe, décalage, famille)
SIGNATURES = [
    (b"\xff\xd8\xff", 0, "jpg"), (b"\x89PNG\r\n\x1a\n", 0, "png"),
    (b"GIF87a", 0, "gif"), (b"GIF89a", 0, "gif"), (b"BM", 0, "bmp"),
    (b"%PDF-", 0, "pdf"), (b"PK\x03\x04", 0, "zip"), (b"RIFF", 0, "riff"),
    (b"ftyp", 4, "mp4"), (b"ID3", 0, "mp3"), (b"SQLite format 3\x00", 0, "sqlite"),
    # 4.0 : photos RAW, Photoshop, Office 97-2003, mails, archives, audio et vidéo
    (b"II*\x00", 0, "tiff"), (b"MM\x00*", 0, "tiff"), (b"IIRO", 0, "tiff"), (b"IIRS", 0, "tiff"),
    (b"IIU\x00", 0, "tiff"), (b"FUJIFILMCCD-RAW", 0, "raf"), (b"8BPS", 0, "psd"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", 0, "ole"), (b"{\\rtf1", 0, "rtf"), (b"!BDN", 0, "pst"),
    (b"7z\xbc\xaf\x27\x1c", 0, "sevenz"), (b"Rar!\x1a\x07", 0, "rar"), (b"\x1f\x8b\x08", 0, "gz"),
    (b"BZh", 0, "bz2"), (b"\xfd7zXZ\x00", 0, "xz"), (b"OggS\x00\x02", 0, "ogg"), (b"fLaC", 0, "flac"),
    (b"\x30\x26\xb2\x75\x8e\x66\xcf\x11", 0, "asf"), (b"FLV\x01", 0, "flv"), (b"\x1a\x45\xdf\xa3", 0, "mkv"),
    (b"FORM", 0, "aiff"),
]
