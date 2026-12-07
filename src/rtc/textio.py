from __future__ import annotations

BOM_UTF16_LE = b"\xff\xfe"
BOM_UTF16_BE = b"\xfe\xff"
BOM_UTF8 = b"\xef\xbb\xbf"


def decode_text(data: bytes) -> str:
    if data.startswith(BOM_UTF16_LE):
        return data.decode("utf-16-le").lstrip("\ufeff")
    if data.startswith(BOM_UTF16_BE):
        return data.decode("utf-16-be").lstrip("\ufeff")
    if data.startswith(BOM_UTF8):
        return data.decode("utf-8-sig")
    for enc in ("utf-8", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("无法解码文本")
