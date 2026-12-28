"""Chinese National Cryptography (SM3 digest & SM4-ECB/CBC symmetric encryption) using OpenSSL/cryptography."""

from __future__ import annotations

import base64
import hashlib
import os
from typing import Any

from astronverse.actionlib.atomic import atomicMg
from cryptography.hazmat.primitives import hashes, padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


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
