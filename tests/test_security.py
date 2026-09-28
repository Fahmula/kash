"""Unit tests for cryptographic credential security and AES-GCM encryption."""

import base64
import os

import pytest

from kash.services.security import (
    _derive_aes_key,
    decrypt_credentials,
    encrypt_credentials,
)


def test_derive_aes_key_deterministic():
    """Verify that key derivation is deterministic for a given secret."""
    key1 = _derive_aes_key("my_custom_secret")
    key2 = _derive_aes_key("my_custom_secret")
    assert key1 == key2
    assert len(key1) == 32  # 256 bits

    # Different secrets produce different keys
    key3 = _derive_aes_key("different_secret")
    assert key1 != key3


def test_derive_aes_key_bytes():
    """Verify key derivation accepting raw bytes."""
    raw = os.urandom(32)
    key = _derive_aes_key(raw)
    assert len(key) == 32


def test_encrypt_decrypt_roundtrip():
    """Test encrypting and decrypting arbitrary credentials string."""
    plain = "https://user:pass123@bridge.simplefin.org/simplefin"
    ciphertext = encrypt_credentials(plain)

    assert ciphertext != plain
    assert isinstance(ciphertext, str)

    decrypted = decrypt_credentials(ciphertext)
    assert decrypted == plain


def test_encrypt_decrypt_with_explicit_key():
    """Test encrypting and decrypting with a specified key."""
    key = "master_encryption_key_phase5"
    plain = "mock_secret_token_wells_fargo_99"

    ciphertext = encrypt_credentials(plain, key=key)
    decrypted = decrypt_credentials(ciphertext, key=key)
    assert decrypted == plain

    # Fails decryption if different key is used
    with pytest.raises(ValueError, match="Failed to decrypt credentials"):
        decrypt_credentials(ciphertext, key="wrong_key")


def test_encrypt_empty_string():
    """Empty string returns empty string without error."""
    assert encrypt_credentials("") == ""
    assert decrypt_credentials("") == ""


def test_decrypt_invalid_base64():
    """Tampered or invalid base64 string raises ValueError."""
    with pytest.raises(ValueError, match="(Invalid base64|too short)"):
        decrypt_credentials("===invalid-padding===")


def test_decrypt_truncated_payload():
    """Payload smaller than 28 bytes (12 nonce + 16 tag) raises ValueError."""
    short_payload = base64.urlsafe_b64encode(b"short").decode("ascii")
    with pytest.raises(ValueError, match="too short"):
        decrypt_credentials(short_payload)


def test_decrypt_tampered_ciphertext():
    """Tampered ciphertext fails authentication tag verification."""
    plain = "sensitive_bank_access_url"
    ciphertext = encrypt_credentials(plain)

    raw = bytearray(base64.urlsafe_b64decode(ciphertext.encode("ascii")))
    # Flip a bit in the ciphertext / tag
    raw[-1] ^= 0xFF
    tampered_b64 = base64.urlsafe_b64encode(raw).decode("ascii")

    with pytest.raises(ValueError, match="Failed to decrypt credentials"):
        decrypt_credentials(tampered_b64)
