import hashlib
import os

import pytest
from cryptography.exceptions import InvalidTag

from cipher import CryptoManager


@pytest.fixture(scope="module")
def rsa_keys():
    return CryptoManager.generate_key_rsa()


@pytest.mark.parametrize("size", [0, 1, 15, 16, 17, 10_000])
def test_aes_roundtrip(size):
    key = CryptoManager.generate_key_symmetric()
    data = os.urandom(size)
    encrypted = CryptoManager.symmetric_encrypt(key, data, b"contexto")
    assert CryptoManager.symmetric_decrypt(key, encrypted, b"contexto") == data


def test_aes_uses_a_new_nonce_each_time():
    key = CryptoManager.generate_key_symmetric()
    first, second = (
        CryptoManager.symmetric_encrypt(key, b"datos", b"") for _ in range(2))
    assert first[:12] != second[:12]
    assert first[12:] != second[12:]


def test_aes_rejects_any_modification():
    key = CryptoManager.generate_key_symmetric()
    encrypted = CryptoManager.symmetric_encrypt(key, b"datos", b"a")
    for position in range(len(encrypted)):
        modified = bytearray(encrypted)
        modified[position] ^= 1
        with pytest.raises(InvalidTag):
            CryptoManager.symmetric_decrypt(key, bytes(modified), b"a")
    for truncated in (b"", encrypted[:5], encrypted[:12], encrypted[:-1]):
        with pytest.raises(InvalidTag):
            CryptoManager.symmetric_decrypt(key, truncated, b"a")
    with pytest.raises(InvalidTag):
        CryptoManager.symmetric_decrypt(key, encrypted, b"b")


def test_aes_gcm_reference_vector():
    """Test case 16 of the GCM specification (McGrew and Viega), AES-256."""
    key = bytes.fromhex("feffe9928665731c6d6a8f9467308308" * 2)
    nonce = bytes.fromhex("cafebabefacedbaddecaf888")
    aad = bytes.fromhex("feedfacedeadbeeffeedfacedeadbeefabaddad2")
    ciphertext = bytes.fromhex(
        "522dc1f099567d07f47f37a32a84427d643a8cdcbfe5c0c97598a2bd2555d1aa"
        "8cb08e48590dbb3da7b08b1056828838c5f61e6393ba7a0abcc9f662")
    tag = bytes.fromhex("76fc6ece0f4e1768cddf8853bb2d551b")
    assert CryptoManager.symmetric_decrypt(
        key, nonce + ciphertext + tag, aad).hex() == (
        "d9313225f88406e5a55909c5aff5269a86a7a9531534f7da2e4c303d8a318a72"
        "1c3c0c95956809532fcf0e2449a6b525b16aedf5aa0de657ba637b39")


def test_hash_data_matches_standard_library():
    assert CryptoManager.hash_data(b"datos") == hashlib.sha256(b"datos").digest()


def test_derive_key_matches_standard_library():
    salt = bytes(range(16))
    expected = hashlib.pbkdf2_hmac("sha256", b"Contrasena1!", salt, 1_000_000, 32)
    assert CryptoManager.derive_key("Contrasena1!", salt) == expected


def test_rsa_roundtrip(rsa_keys):
    private_key, public_key = rsa_keys
    encrypted = CryptoManager.rsa_encrypt(public_key, b"clave")
    assert CryptoManager.rsa_decrypt(private_key, encrypted) == b"clave"


def test_signature_rejects_modified_data(rsa_keys):
    private_key, public_key = rsa_keys
    signature = CryptoManager.sign(private_key, b"datos")
    assert CryptoManager.verify_signature(public_key, b"datos", signature)
    assert not CryptoManager.verify_signature(public_key, b"otros", signature)
