"""Look up cs2inspects.com `!g` crafts that carry their sticker placement server-side.

The site's short `!g <id> ...` code does not contain sticker positions: the id is
a row in cs2inspects' database and the full placement is only in the `!gens`
code its API returns for that craft. The response is AES-256-CBC encrypted with
a fixed key and IV, both shipped in the site's own JavaScript; decrypting it
here lets CS2 Rigs place cs2inspects crafts as the site intends without any
third-party libraries. Any network or decoding error falls back to the plain
code, so offline use still works.
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

API_URL = "https://api.cs2inspects.com/getGenCode2?url="
AES_KEY = b"cs2inspects.com-is-awesome112023"
AES_IV = b"cs2inspects--com"
LOOKUP_COMMANDS = ("g", "gen", "s")
LOOKUP_TIMEOUT = 5.0
_CACHE: dict[str, str] = {}

_SBOX = (
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16,
)
_INV_SBOX = [0] * 256
for _index, _value in enumerate(_SBOX):
    _INV_SBOX[_value] = _index
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _xtime(value: int) -> int:
    return ((value << 1) ^ 0x1B) & 0xFF if value & 0x80 else (value << 1) & 0xFF


def _mul(value: int, factor: int) -> int:
    result = 0
    while factor:
        if factor & 1:
            result ^= value
        value = _xtime(value)
        factor >>= 1
    return result & 0xFF


def _expand_key(key: bytes) -> list[int]:
    if len(key) not in (16, 24, 32):
        raise ValueError("AES key must be 16, 24 or 32 bytes")
    nk = len(key) // 4
    nr = nk + 6
    words = [list(key[4 * index:4 * index + 4]) for index in range(nk)]
    for index in range(nk, 4 * (nr + 1)):
        temp = list(words[index - 1])
        if index % nk == 0:
            temp = temp[1:] + temp[:1]
            temp = [_SBOX[byte] for byte in temp]
            temp[0] ^= _RCON[index // nk - 1]
        elif nk > 6 and index % nk == 4:
            temp = [_SBOX[byte] for byte in temp]
        words.append([words[index - nk][byte] ^ temp[byte] for byte in range(4)])
    return [byte for word in words for byte in word]


def _decrypt_block(block: bytes, round_keys: list[int], nr: int) -> bytes:
    state = list(block)

    def add_round_key(round_index: int) -> None:
        offset = round_index * 16
        for position in range(16):
            state[position] ^= round_keys[offset + position]

    def inv_shift_rows() -> None:
        # State is column-major: index = column * 4 + row.
        original = list(state)
        for column in range(4):
            for row in range(4):
                source_column = (column - row) % 4
                state[column * 4 + row] = original[source_column * 4 + row]

    def inv_sub_bytes() -> None:
        for position in range(16):
            state[position] = _INV_SBOX[state[position]]

    def inv_mix_columns() -> None:
        for column in range(4):
            a0, a1, a2, a3 = state[column * 4:column * 4 + 4]
            state[column * 4] = _mul(a0, 14) ^ _mul(a1, 11) ^ _mul(a2, 13) ^ _mul(a3, 9)
            state[column * 4 + 1] = _mul(a0, 9) ^ _mul(a1, 14) ^ _mul(a2, 11) ^ _mul(a3, 13)
            state[column * 4 + 2] = _mul(a0, 13) ^ _mul(a1, 9) ^ _mul(a2, 14) ^ _mul(a3, 11)
            state[column * 4 + 3] = _mul(a0, 11) ^ _mul(a1, 13) ^ _mul(a2, 9) ^ _mul(a3, 14)

    add_round_key(nr)
    for round_index in range(nr - 1, 0, -1):
        inv_shift_rows()
        inv_sub_bytes()
        add_round_key(round_index)
        inv_mix_columns()
    inv_shift_rows()
    inv_sub_bytes()
    add_round_key(0)
    return bytes(state)


def aes_cbc_decrypt(data: bytes, key: bytes = AES_KEY, iv: bytes = AES_IV) -> bytes:
    """PKCS#7-padded AES-CBC decryption."""
    if not data or len(data) % 16:
        raise ValueError("ciphertext is not a whole number of AES blocks")
    round_keys = _expand_key(key)
    nr = len(key) // 4 + 6
    previous = bytes(iv)
    out = bytearray()
    for start in range(0, len(data), 16):
        block = data[start:start + 16]
        plain = _decrypt_block(block, round_keys, nr)
        out.extend(a ^ b for a, b in zip(plain, previous))
        previous = block
    pad = out[-1]
    if pad < 1 or pad > 16 or any(byte != pad for byte in out[-pad:]):
        raise ValueError("invalid padding")
    return bytes(out[:-pad])


def decrypt_api_response(text: str) -> dict:
    """Decrypt the hex-wrapped JSON body of a getGenCode2 response."""
    raw = text.strip().strip('"')
    if raw.startswith("{"):
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    hex_text = re.sub(r"[^0-9a-fA-F]", "", raw)
    if not hex_text or len(hex_text) % 2:
        raise ValueError("response is not encrypted hex")
    plain = aes_cbc_decrypt(bytes.fromhex(hex_text))
    data = json.loads(plain.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("response did not decode to an object")
    return data


def _find_gens_code(value) -> str:
    """The first `!gens ...` code anywhere in a decoded response."""
    if isinstance(value, str):
        return value.strip() if value.strip().startswith("!gens ") else ""
    if isinstance(value, dict):
        preferred = (
            value.get("gencode2"),
            value.get("genCode2"),
            value.get("genCode"),
            value.get("gencode"),
        )
        for item in preferred:
            found = _find_gens_code(item)
            if found:
                return found
        for item in value.values():
            found = _find_gens_code(item)
            if found:
                return found
    elif isinstance(value, list):
        for item in value:
            found = _find_gens_code(item)
            if found:
                return found
    return ""


def looks_like_lookup(text: str) -> bool:
    """True for a cs2inspects `!g <code id> ...` line that carries its placement server-side."""
    body = text.strip()
    if not body.startswith("!"):
        return False
    parts = body.split()
    if len(parts) < 2:
        return False
    command = parts[0][1:].lower()
    if command not in LOOKUP_COMMANDS:
        return False
    if not re.fullmatch(r"\d+", parts[1]):
        return False
    return int(parts[1]) > 100000


def resolve_code(text: str, timeout: float = LOOKUP_TIMEOUT) -> str:
    """Look up the full `!gens` code for a cs2inspects `!g` code, or '' when unavailable."""
    body = text.strip()
    if not looks_like_lookup(body):
        return ""
    if body in _CACHE:
        return _CACHE[body]
    try:
        url = API_URL + urllib.parse.quote(body, safe="")
        request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "cs2-rigs"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read().decode("utf-8", errors="replace")
        data = decrypt_api_response(payload)
        resolved = _find_gens_code(data)
    except Exception:
        resolved = ""
    _CACHE[body] = resolved
    return resolved
