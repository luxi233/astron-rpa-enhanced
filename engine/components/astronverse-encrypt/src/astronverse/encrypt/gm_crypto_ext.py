"""Chinese National Cryptography (SM3 digest & SM4-ECB/CBC symmetric encryption) using OpenSSL/cryptography."""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
from typing import Any

from astronverse.actionlib import AtomicLevel
from astronverse.actionlib.atomic import atomicMg
from cryptography.hazmat.primitives import hashes, padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

# Official GB/T 32918 sm2p256v1 domain parameters
_SM2_P = 0xFFFFFFFEFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF00000000FFFFFFFFFFFFFFFF
_SM2_A = 0xFFFFFFFEFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF00000000FFFFFFFFFFFFFFFC
_SM2_B = 0x28E9FA9E9D9F5E344D5A9E4BCF6509A7F39789F515AB8F92DDBCBD414D940E93
_SM2_N = 0xFFFFFFFEFFFFFFFFFFFFFFFFFFFFFFFF7203DF6B21C6052B53BBF40939D54123
_SM2_GX = 0x32C4AE2C1F1981195F9904466A39C9948FE30BBFF2660BE1715A4589334C74C7
_SM2_GY = 0xBC3736A2F4F6779C59BDCEE36B692153D0A9877CC62A474002DF32E52139F0A0
_SM2_G = (_SM2_GX, _SM2_GY)


def _ec_add(p1: tuple[int, int] | None, p2: tuple[int, int] | None) -> tuple[int, int] | None:
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2:
        if (y1 + y2) % _SM2_P == 0:
            return None
        lam = ((3 * x1 * x1 + _SM2_A) * pow((2 * y1) % _SM2_P, -1, _SM2_P)) % _SM2_P
    else:
        lam = ((y2 - y1) * pow((x2 - x1) % _SM2_P, -1, _SM2_P)) % _SM2_P
    x3 = (lam * lam - x1 - x2) % _SM2_P
    y3 = (lam * (x1 - x3) - y1) % _SM2_P
    return (x3, y3)


def _ec_mul(k: int, point: tuple[int, int]) -> tuple[int, int] | None:
    res: tuple[int, int] | None = None
    addend: tuple[int, int] | None = point
    scalar = k % _SM2_N
    while scalar > 0:
        if scalar & 1:
            res = _ec_add(res, addend)
        addend = _ec_add(addend, addend)
        scalar >>= 1
    return res


def _sm2_compute_za(pub_x: int, pub_y: int, user_id: str = "1234567812345678") -> bytes:
    uid = user_id.encode("utf-8")
    entl = (len(uid) * 8).to_bytes(2, "big")
    data = (
        entl
        + uid
        + _SM2_A.to_bytes(32, "big")
        + _SM2_B.to_bytes(32, "big")
        + _SM2_GX.to_bytes(32, "big")
        + _SM2_GY.to_bytes(32, "big")
        + pub_x.to_bytes(32, "big")
        + pub_y.to_bytes(32, "big")
    )
    return _sm3_digest_bytes(data)


def _parse_sm2_pubkey(public_key_hex: str) -> tuple[int, int]:
    h = str(public_key_hex or "").strip().lower()
    if h.startswith("04") and len(h) == 130:
        h = h[2:]
    if len(h) != 128:
        raise ValueError("SM2 public_key_hex must be 128 hex chars (or 130 chars starting with '04')")
    return int(h[:64], 16), int(h[64:], 16)


def _normalize_sm4_key(key: str | bytes) -> bytes:
    raw = key if isinstance(key, (bytes, bytearray)) else str(key).encode("utf-8")
    if len(raw) == 16:
        return bytes(raw)
    # If hex-encoded 32 chars -> 16 bytes
    if isinstance(key, str) and len(key.strip()) == 32:
        try:
            return bytes.fromhex(key.strip())
        except ValueError:
            pass
    return hashlib.sha256(raw).digest()[:16]


def _sm3_digest_bytes(data: bytes) -> bytes:
    try:
        h = hashes.Hash(hashes.SM3())
        h.update(data)
        return h.finalize()
    except Exception:
        return hashlib.new("sm3", data).digest()


class GmCryptoExt:
    """Enterprise SM3 / SM4 national cryptography atomics for Chinese banking, tax, and Xinchuang systems."""

    @staticmethod
    @atomicMg.atomic(
        "GmCryptoExt",
        inputList=[
            atomicMg.param("text", types="Str"),
            atomicMg.param("encoding", types="Str", required=False),
        ],
        outputList=[atomicMg.param("sm3_hex", types="Str")],
    )
    def sm3_hash(text: str, encoding: str = "utf-8") -> str:
        """Compute the GB/T 32905 SM3 cryptographic digest (64-char lowercase hex)."""
        raw = str(text or "").encode(encoding or "utf-8")
        return _sm3_digest_bytes(raw).hex()

    @staticmethod
    @atomicMg.atomic(
        "GmCryptoExt",
        inputList=[
            atomicMg.param("plaintext", types="Str"),
            atomicMg.param("secret_key", types="Str"),
            atomicMg.param("mode", types="Str", required=False),
            atomicMg.param("iv", types="Str", required=False),
        ],
        outputList=[atomicMg.param("cipher_result", types="Dict")],
    )
    def sm4_encrypt(
        plaintext: str,
        secret_key: str,
        mode: str = "cbc",
        iv: str = "",
    ) -> dict[str, Any]:
        """Encrypt plaintext with GB/T 32907 SM4 (CBC or ECB, PKCS7 padded) returning Base64 ciphertext."""
        k = _normalize_sm4_key(secret_key)
        m = str(mode or "cbc").strip().lower()
        padder = padding.PKCS7(128).padder()
        padded = padder.update(str(plaintext or "").encode("utf-8")) + padder.finalize()

        if m == "ecb":
            cipher = Cipher(algorithms.SM4(k), modes.ECB())
            iv_bytes = b""
        else:
            m = "cbc"
            iv_bytes = _normalize_sm4_key(iv) if iv else os.urandom(16)
            cipher = Cipher(algorithms.SM4(k), modes.CBC(iv_bytes))

        enc = cipher.encryptor()
        ct = enc.update(padded) + enc.finalize()
        return {
            "ok": True,
            "algorithm": f"SM4-{m.upper()}",
            "ciphertext_b64": base64.b64encode(ct).decode("ascii"),
            "iv_hex": iv_bytes.hex() if iv_bytes else "",
        }

    @staticmethod
    @atomicMg.atomic(
        "GmCryptoExt",
        inputList=[
            atomicMg.param("ciphertext_b64", types="Str"),
            atomicMg.param("secret_key", types="Str"),
            atomicMg.param("mode", types="Str", required=False),
            atomicMg.param("iv_hex", types="Str", required=False),
        ],
        outputList=[atomicMg.param("plaintext", types="Str")],
    )
    def sm4_decrypt(
        ciphertext_b64: str,
        secret_key: str,
        mode: str = "cbc",
        iv_hex: str = "",
    ) -> str:
        """Decrypt Base64 SM4-CBC or SM4-ECB ciphertext back to UTF-8 plaintext."""
        k = _normalize_sm4_key(secret_key)
        m = str(mode or "cbc").strip().lower()
        ct = base64.b64decode(str(ciphertext_b64 or "").strip())

        if m == "ecb":
            cipher = Cipher(algorithms.SM4(k), modes.ECB())
        else:
            if not iv_hex.strip():
                raise ValueError("iv_hex is required for SM4-CBC decryption")
            iv_bytes = bytes.fromhex(iv_hex.strip()) if len(iv_hex.strip()) == 32 else _normalize_sm4_key(iv_hex)
            cipher = Cipher(algorithms.SM4(k), modes.CBC(iv_bytes))

        dec = cipher.decryptor()
        padded = dec.update(ct) + dec.finalize()
        unpadder = padding.PKCS7(128).unpadder()
        plain = unpadder.update(padded) + unpadder.finalize()
        return plain.decode("utf-8")

    @staticmethod
    @atomicMg.atomic(
        "GmCryptoExt",
        inputList=[],
        outputList=[atomicMg.param("keypair", types="Dict")],
    )
    def sm2_generate_keypair() -> dict[str, Any]:
        """Generate a GB/T 32918 SM2 (sm2p256v1) private/public keypair in hex format."""
        d = secrets.randbelow(_SM2_N - 2) + 1
        pub = _ec_mul(d, _SM2_G)
        assert pub is not None
        px, py = pub
        return {
            "algorithm": "SM2-sm2p256v1",
            "private_key_hex": f"{d:064x}",
            "public_key_hex": f"04{px:064x}{py:064x}",
        }

    @staticmethod
    @atomicMg.atomic(
        "GmCryptoExt",
        inputList=[
            atomicMg.param("message", types="Str"),
            atomicMg.param("private_key_hex", types="Str"),
            atomicMg.param("user_id", types="Str", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("signature_info", types="Dict")],
    )
    def sm2_sign(
        message: str,
        private_key_hex: str,
        user_id: str = "1234567812345678",
    ) -> dict[str, Any]:
        """Sign a UTF-8 message using GB/T 32918 SM2 with SM3 ZA preprocessing, returning 128-char hex (r||s)."""
        d = int(str(private_key_hex or "").strip(), 16)
        if not (1 <= d < _SM2_N - 1):
            raise ValueError("Invalid SM2 private key scalar")
        pub = _ec_mul(d, _SM2_G)
        assert pub is not None
        za = _sm2_compute_za(pub[0], pub[1], user_id=user_id or "1234567812345678")
        e = int.from_bytes(_sm3_digest_bytes(za + str(message or "").encode("utf-8")), "big")

        inv_1_plus_d = pow((1 + d) % _SM2_N, -1, _SM2_N)
        while True:
            k = secrets.randbelow(_SM2_N - 1) + 1
            pt = _ec_mul(k, _SM2_G)
            if pt is None:
                continue
            r = (e + pt[0]) % _SM2_N
            if r == 0 or (r + k) % _SM2_N == 0:
                continue
            s = (inv_1_plus_d * ((k - r * d) % _SM2_N)) % _SM2_N
            if s != 0:
                break

        return {
            "algorithm": "SM2-WITH-SM3",
            "signature_hex": f"{r:064x}{s:064x}",
            "r_hex": f"{r:064x}",
            "s_hex": f"{s:064x}",
            "public_key_hex": f"04{pub[0]:064x}{pub[1]:064x}",
        }

    @staticmethod
    @atomicMg.atomic(
        "GmCryptoExt",
        inputList=[
            atomicMg.param("message", types="Str"),
            atomicMg.param("signature_hex", types="Str"),
            atomicMg.param("public_key_hex", types="Str"),
            atomicMg.param("user_id", types="Str", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("verify_result", types="Dict")],
    )
    def sm2_verify(
        message: str,
        signature_hex: str,
        public_key_hex: str,
        user_id: str = "1234567812345678",
    ) -> dict[str, Any]:
        """Verify a GB/T 32918 SM2 signature (128-char r||s hex) against message and public_key_hex."""
        sig = str(signature_hex or "").strip().lower()
        if len(sig) != 128:
            return {"valid": False, "reason": "signature_hex must be 128 hex chars"}
        try:
            r = int(sig[:64], 16)
            s = int(sig[64:], 16)
            px, py = _parse_sm2_pubkey(public_key_hex)
        except Exception as exc:
            return {"valid": False, "reason": str(exc)}

        if not (1 <= r < _SM2_N and 1 <= s < _SM2_N):
            return {"valid": False, "reason": "r or s out of curve order range"}
        t = (r + s) % _SM2_N
        if t == 0:
            return {"valid": False, "reason": "r + s mod n == 0"}

        za = _sm2_compute_za(px, py, user_id=user_id or "1234567812345678")
        e = int.from_bytes(_sm3_digest_bytes(za + str(message or "").encode("utf-8")), "big")
        pt = _ec_add(_ec_mul(s, _SM2_G), _ec_mul(t, (px, py)))
        if pt is None:
            return {"valid": False, "reason": "point at infinity"}
        valid = ((e + pt[0]) % _SM2_N) == r
        return {"valid": valid, "algorithm": "SM2-WITH-SM3"}
