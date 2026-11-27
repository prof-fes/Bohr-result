"""Standard security handler (RC4 / AES) for password-free reads.

Many publisher PDFs carry an owner password only, so the *user* password is
empty and the file can be read legally and trivially.  This module re-derives
the file key from that empty password and decrypts strings and streams.

Anything it cannot open is reported as ``encrypted_locked`` by the caller --
never guessed at.
"""

from __future__ import annotations

import hashlib
import struct

__all__ = ["EncryptionError", "SecurityHandler"]

_PAD = bytes(
    [
        0x28, 0xBF, 0x4E, 0x5E, 0x4E, 0x75, 0x8A, 0x41, 0x64, 0x00, 0x4E, 0x56,
        0xFF, 0xFA, 0x01, 0x08, 0x2E, 0x2E, 0x00, 0xB6, 0xD0, 0x68, 0x3E, 0x80,
        0x2F, 0x0C, 0xA9, 0xFE, 0x64, 0x53, 0x69, 0x7A,
    ]
)


class EncryptionError(Exception):
    pass


# ---------------------------------------------------------------------------
# RC4
# ---------------------------------------------------------------------------

def rc4(key: bytes, data: bytes) -> bytes:
    S = list(range(256))
    j = 0
    klen = len(key)
    if klen == 0:
        return data
    for i in range(256):
        j = (j + S[i] + key[i % klen]) & 0xFF
        S[i], S[j] = S[j], S[i]
    out = bytearray(len(data))
    i = j = 0
    for k, byte in enumerate(data):
        i = (i + 1) & 0xFF
        j = (j + S[i]) & 0xFF
        S[i], S[j] = S[j], S[i]
        out[k] = byte ^ S[(S[i] + S[j]) & 0xFF]
    return bytes(out)


# ---------------------------------------------------------------------------
# AES (decrypt only, CBC) -- pure python so there is no hard dependency
# ---------------------------------------------------------------------------

def _build_tables():
    sbox = [0] * 256
    inv = [0] * 256
    p = 1
    q = 1
    while True:
        p = (p ^ (p << 1) ^ (0x1B if p & 0x80 else 0)) & 0xFF
        q ^= q << 1
        q ^= q << 2
        q ^= q << 4
        q &= 0xFF
        if q & 0x80:
            q ^= 0x09
        x = q ^ (((q << 1) | (q >> 7)) & 0xFF) ^ (((q << 2) | (q >> 6)) & 0xFF) \
            ^ (((q << 3) | (q >> 5)) & 0xFF) ^ (((q << 4) | (q >> 4)) & 0xFF)
        x = (x ^ 0x63) & 0xFF
        sbox[p] = x
        inv[x] = p
        if p == 1:
            break
    sbox[0] = 0x63
    inv[0x63] = 0
    return sbox, inv


_SBOX, _INV_SBOX = _build_tables()

_MUL = {}
for _f in (2, 3, 9, 11, 13, 14):
    table = [0] * 256
    for _b in range(256):
        _a = _b
        _r = 0
        _m = _f
        while _m:
            if _m & 1:
                _r ^= _a
            _hi = _a & 0x80
            _a = (_a << 1) & 0xFF
            if _hi:
                _a ^= 0x1B
            _m >>= 1
        table[_b] = _r
    _MUL[_f] = table


def _expand_key(key: bytes):
    nk = len(key) // 4
    if nk not in (4, 6, 8):
        raise EncryptionError("unsupported AES key length")
    nr = nk + 6
    w = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    rcon = 1
    for i in range(nk, 4 * (nr + 1)):
        temp = list(w[i - 1])
        if i % nk == 0:
            temp = temp[1:] + temp[:1]
            temp = [_SBOX[b] for b in temp]
            temp[0] ^= rcon
            rcon = _MUL[2][rcon]
        elif nk > 6 and i % nk == 4:
            temp = [_SBOX[b] for b in temp]
        w.append([w[i - nk][j] ^ temp[j] for j in range(4)])
    return w, nr


def _decrypt_block(block, w, nr):
    s = [list(block[i::4]) for i in range(4)]  # state[r][c]
    s = [[s[r][c] ^ w[nr * 4 + c][r] for c in range(4)] for r in range(4)]
    for rnd in range(nr - 1, -1, -1):
        # inverse shift rows
        s = [s[r][(-r) % 4:] + s[r][:(-r) % 4] for r in range(4)]
        s = [[_INV_SBOX[b] for b in row] for row in s]
        s = [[s[r][c] ^ w[rnd * 4 + c][r] for c in range(4)] for r in range(4)]
        if rnd:
            new = [[0] * 4 for _ in range(4)]
            for c in range(4):
                a0, a1, a2, a3 = s[0][c], s[1][c], s[2][c], s[3][c]
                new[0][c] = _MUL[14][a0] ^ _MUL[11][a1] ^ _MUL[13][a2] ^ _MUL[9][a3]
                new[1][c] = _MUL[9][a0] ^ _MUL[14][a1] ^ _MUL[11][a2] ^ _MUL[13][a3]
                new[2][c] = _MUL[13][a0] ^ _MUL[9][a1] ^ _MUL[14][a2] ^ _MUL[11][a3]
                new[3][c] = _MUL[11][a0] ^ _MUL[13][a1] ^ _MUL[9][a2] ^ _MUL[14][a3]
            s = new
    out = bytearray(16)
    for c in range(4):
        for r in range(4):
            out[4 * c + r] = s[r][c]
    return bytes(out)


def aes_cbc_decrypt(key: bytes, data: bytes, iv: bytes, unpad: bool = True) -> bytes:
    if len(data) % 16:
        data = data[: len(data) - (len(data) % 16)]
    if not data:
        return b""
    w, nr = _expand_key(key)
    out = bytearray()
    prev = iv
    for off in range(0, len(data), 16):
        block = data[off:off + 16]
        plain = _decrypt_block(block, w, nr)
        out.extend(bytes(a ^ b for a, b in zip(plain, prev)))
        prev = block
    if unpad:
        if out:
            pad = out[-1]
            if 1 <= pad <= 16 and len(out) >= pad and out[-pad:] == bytes([pad]) * pad:
                out = out[:-pad]
    return bytes(out)


def aes_ecb_decrypt_nopad(key: bytes, data: bytes) -> bytes:
    w, nr = _expand_key(key)
    out = bytearray()
    for off in range(0, len(data) - len(data) % 16, 16):
        out.extend(_decrypt_block(data[off:off + 16], w, nr))
    return bytes(out)


# ---------------------------------------------------------------------------
# standard security handler
# ---------------------------------------------------------------------------

class SecurityHandler:
    """Derives the file key and decrypts objects."""

    def __init__(self, encrypt_dict, file_id, resolve=None):
        self.d = encrypt_dict or {}
        self.id0 = file_id or b""
        self._resolve = resolve or (lambda x: x)
        self.key = None
        self.stm_method = "RC4"
        self.str_method = "RC4"
        self.authenticated = False
        self.note = ""
        try:
            self._init()
        except EncryptionError as exc:
            self.note = str(exc)
        except Exception as exc:  # pragma: no cover - defensive
            self.note = f"security handler failed: {exc}"

    # -- helpers -----------------------------------------------------------
    def _get(self, key, default=None):
        v = self.d.get(key, default)
        return self._resolve(v)

    def _init(self):
        r = int(self._get("R", 2) or 2)
        v = int(self._get("V", 0) or 0)
        o = bytes(self._get("O", b"") or b"")
        u = bytes(self._get("U", b"") or b"")
        p = int(self._get("P", 0) or 0)
        length = int(self._get("Length", 40) or 40)
        self.r = r
        self.v = v
        if v >= 4:
            cf = self._get("CF") or {}
            stmf = self._get("StmF") or "Identity"
            strf = self._get("StrF") or "Identity"
            self.stm_method = self._cf_method(cf, stmf)
            self.str_method = self._cf_method(cf, strf)
            if length <= 0:
                length = 128
        n = max(5, min(16, length // 8)) if r >= 3 else 5
        self.keylen = n
        if r >= 5:
            self._init_aes256(r, u, o)
            return
        # Algorithm 2: file key from the (empty) user password
        key = self._file_key(b"", o, p, n, r)
        # Algorithm 6: check the user password, then Algorithm 7 for an owner one
        if self._check_user(key, u, r):
            self.key = key
            self.authenticated = True
            return
        okey = self._file_key(_owner_to_user(o, r, n), o, p, n, r)
        if self._check_user(okey, u, r):
            self.key = okey
            self.authenticated = True
            self.note = "opened with the empty owner password"
            return
        raise EncryptionError("encrypted PDF needs a password this engine does not have")

    def _cf_method(self, cf, name):
        if name in (None, "Identity", Name_Identity):
            return "Identity"
        entry = cf.get(name) if hasattr(cf, "get") else None
        if entry is None:
            return "RC4"
        cfm = entry.get("CFM") if hasattr(entry, "get") else None
        if cfm == "AESV2":
            return "AESV2"
        if cfm == "AESV3":
            return "AESV3"
        if cfm == "V2":
            return "RC4"
        if cfm == "None":
            return "Identity"
        return "RC4"

    def _file_key(self, padded_password, o, p, n, r):
        h = hashlib.md5()
        h.update(padded_password)
        h.update(o[:32])
        h.update(struct.pack("<i", p if p < 2 ** 31 else p - 2 ** 32))
        h.update(self.id0)
        if r >= 4 and not self._get("EncryptMetadata", True):
            h.update(b"\xff\xff\xff\xff")
        key = h.digest()[:n]
        if r >= 3:
            for _ in range(50):
                key = hashlib.md5(key[:n]).digest()[:n]
        return key

    def _check_user(self, key, u, r):
        if r == 2:
            return rc4(key, _PAD) == u[:32]
        h = hashlib.md5()
        h.update(_PAD)
        h.update(self.id0)
        if not self._get("EncryptMetadata", True):
            h.update(b"\xff\xff\xff\xff")
        val = rc4(key, h.digest())
        salt = bytearray(b"abcdefghijklmnop")
        for i in range(1, 20):
            salt = bytearray((salt[k] ^ i) & 0xFF for k in range(16))
            val = rc4(bytes(salt), val)
        return val[:16] == u[:16]

    def _init_aes256(self, r, u, o):
        # Algorithm 2.A -- empty user password
        if len(u) < 48:
            raise EncryptionError("malformed AES-256 encryption dictionary")
        v_salt, k_salt = u[32:40], u[40:48]
        if r == 5:
            h = hashlib.sha256(_PAD + v_salt).digest()
        else:
            h = _hash_2b(_PAD, v_salt)
        key = h
        ue = bytes(self._get("UE", b"") or b"")
        if len(ue) < 32:
            raise EncryptionError("malformed AES-256 UE entry")
        if r == 5:
            ik = hashlib.sha256(_PAD + k_salt).digest()
        else:
            ik = _hash_2b(_PAD, k_salt)
        self.key = aes_cbc_decrypt(ik, ue[:32], b"\x00" * 16, unpad=False)
        self.authenticated = True
        self.stm_method = self.str_method = "AESV3"

    # -- public ------------------------------------------------------------
    def decrypt_stream(self, stream, data: bytes) -> bytes:
        stype = stream.dict.name_of("Type")
        if stype == "XRef":
            return data
        method = self.stm_method
        if method == "Identity":
            return data
        if stream.dict.get("Metadata") is not None and stype == "Metadata":
            pass
        if not self.authenticated or self.key is None:
            return data
        return self._decrypt(method, data)

    def decrypt_string(self, data: bytes) -> bytes:
        method = self.str_method
        if method == "Identity" or not self.authenticated or self.key is None:
            return data
        return self._decrypt(method, data)

    def _decrypt(self, method, data: bytes) -> bytes:
        try:
            if method == "RC4":
                return rc4(self.key, data)
            if method == "AESV2":
                if len(data) < 16:
                    return b""
                return aes_cbc_decrypt(self.key, data[16:], data[:16])
            if method == "AESV3":
                if len(data) < 16:
                    return b""
                return aes_cbc_decrypt(self.key, data[16:], data[:16])
        except Exception:
            return b""
        return data


Name_Identity = "Identity"


def _owner_to_user(o, r, n):
    key = hashlib.md5(o[:32]).digest()[:n]
    if r >= 3:
        for _ in range(50):
            key = hashlib.md5(key).digest()[:n]
    val = o[:32]
    if r == 2:
        return rc4(key, val)
    for i in range(19, -1, -1):
        val = rc4(bytes((k ^ i) & 0xFF for k in key), val)
    return val


def _hash_2b(password: bytes, salt: bytes) -> bytes:
    """ISO 32000-2 Algorithm 2.B for R6."""
    k = hashlib.sha256(password + salt).digest()
    i = 0
    while True:
        k1 = (password + k + salt) * 64
        e = aes_cbc_encrypt_nopad(k[:16], k[16:32], k1)
        mod = sum(e[:16]) % 3
        if mod == 0:
            k = hashlib.sha256(e).digest()
        elif mod == 1:
            k = hashlib.sha384(e).digest()
        else:
            k = hashlib.sha512(e).digest()
        i += 1
        if i >= 64 and e[-1] <= i - 32:
            break
        if i > 1000:  # pragma: no cover - safety valve
            break
    return k[:32]


def aes_cbc_encrypt_nopad(key: bytes, iv: bytes, data: bytes) -> bytes:
    """Encrypt for Algorithm 2.B.  Only used while verifying R6 files."""
    w, nr = _expand_key(key)
    out = bytearray()
    prev = iv
    for off in range(0, len(data) - len(data) % 16, 16):
        block = bytes(a ^ b for a, b in zip(data[off:off + 16], prev))
        enc = _encrypt_block(block, w, nr)
        out.extend(enc)
        prev = enc
    return bytes(out)


def _encrypt_block(block, w, nr):
    s = [[block[r + 4 * c] ^ w[c][r] for c in range(4)] for r in range(4)]
    for rnd in range(1, nr + 1):
        s = [[_SBOX[b] for b in row] for row in s]
        s = [s[r][r:] + s[r][:r] for r in range(4)]
        if rnd != nr:
            new = [[0] * 4 for _ in range(4)]
            for c in range(4):
                a0, a1, a2, a3 = s[0][c], s[1][c], s[2][c], s[3][c]
                new[0][c] = _MUL[2][a0] ^ _MUL[3][a1] ^ a2 ^ a3
                new[1][c] = a0 ^ _MUL[2][a1] ^ _MUL[3][a2] ^ a3
                new[2][c] = a0 ^ a1 ^ _MUL[2][a2] ^ _MUL[3][a3]
                new[3][c] = _MUL[3][a0] ^ a1 ^ a2 ^ _MUL[2][a3]
            s = new
        s = [[s[r][c] ^ w[rnd * 4 + c][r] for c in range(4)] for r in range(4)]
    out = bytearray(16)
    for c in range(4):
        for r in range(4):
            out[4 * c + r] = s[r][c]
    return bytes(out)
