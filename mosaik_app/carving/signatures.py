# -*- coding: utf-8 -*-
"""Signatures recherchées sur le disque : (préfixe, décalage, famille de carveur)."""

from .generiques import SIGNATURES_GENERIQUES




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
    # 8.0 : caméras, drones, photos, audio, mails, bases et sauvegardes
    (b"\x47\x40\x00", 4, "mts"), (b"\x47\x40\x00", 0, "mts"), (b"\x00\x00\x01\xba", 0, "mpg"),
    (b"moov", 4, "mov"), (b"mdat", 4, "mov"), (b"wide", 4, "mov"),
    (b"FOVb", 0, "x3f"), (b"\x00MRM", 0, "mrw"),
    (b"#!AMR", 0, "amr"), (b"MThd\x00\x00\x00\x06", 0, "midi"),
    (b"\xff\xfb", 0, "mpa"), (b"\xff\xfa", 0, "mpa"), (b"\xff\xf3", 0, "mpa"), (b"\xff\xf2", 0, "mpa"),
    (b"Return-Path: ", 0, "eml"), (b"Received: ", 0, "eml"), (b"Delivered-To: ", 0, "eml"),
    (b"MIME-Version: ", 0, "eml"), (b"Message-ID: ", 0, "eml"), (b"From: ", 0, "eml"), (b"Date: ", 0, "eml"),
    (b"X-Mozilla-Status: ", 0, "eml"), (b"From ", 0, "mbox"),
    (b"\x37\x7f\x06\x82", 0, "sqlwal"), (b"\x37\x7f\x06\x83", 0, "sqlwal"),
    (b"bplist00", 0, "ibackup"), (b"mbdb\x05\x00", 0, "ibackup"), (b"<?xml version=", 0, "ibackup"),
    (b"\x03\xd9\xa2\x9a\x67\xfb\x4b\xb5", 0, "kdbx"),
]

# 10.0 : formats décrits par la table generiques.FORMATS (après les carveurs dédiés, prioritaires)
SIGNATURES += SIGNATURES_GENERIQUES
