
import os
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives.asymmetric import rsa, padding
from cryptography.exceptions import InvalidSignature, InvalidTag


class CryptoManager:
    """Handles all the cryptography related functions.
    """

    # Information parameters (no other purpose than information)
    INFO = {
        'SYMMETRIC_ALGORITHM': 'AES256-GCM',
        'key_derivation': 'PBKDF2HMAC-SHA256',
    }

    # Symmetric encryption parameters
    _AES_KEY_LENGTH = 32    # Bytes
    _GCM_NONCE_LENGTH = 12
    _SALT_LENGTH = 16
    _PBKDF2_ITERATIONS = 1_000_000

    # RSA encryption parameters
    _RSA_KEY_LENGTH = 3072

    ### Hash functions
    @staticmethod
    def hash_data(data: bytes) -> bytes:
        """Calculates the hash SHA256 of a given data.

        Args:
            data (bytes): Data to hash.

        Returns:
            bytes: Hashed data.
        """
        digest = hashes.Hash(hashes.SHA256())
        digest.update(data)
        return digest.finalize()
    
    ### Symmetric functions
    @staticmethod
    def generate_key_symmetric() -> bytes:
        """Generates a random symmetric key.

        Returns:
            bytes: Key.
        """
        return os.urandom(CryptoManager._AES_KEY_LENGTH)
    
    @staticmethod
    def generate_salt() -> bytes:
        """Generates a random salt.

        Returns:
            bytes: Random salt.
        """
        return os.urandom(CryptoManager._SALT_LENGTH)

    @staticmethod
    def derive_key(password: str, salt: bytes) -> bytes:
        """Derive a symmetric key from a password and salt.

        Args:
            password (str): Password to derive key from.
            salt (bytes): Random salt.

        Returns:
            bytes: Derived key.
        """
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=CryptoManager._AES_KEY_LENGTH,
            salt=salt,
            iterations=CryptoManager._PBKDF2_ITERATIONS
        )
        return kdf.derive(password.encode())
    
    @staticmethod
    def symmetric_encrypt(key: bytes, plaintext: bytes, aad: bytes) -> bytes:
        """Encrypts and authenticates data using AES-GCM.

        A new random nonce is used in every call and stored before the
        ciphertext, so the same key can be used to save a file many times.

        Args:
            key (bytes): Symmetric key.
            plaintext (bytes): Data to encrypt.
            aad (bytes): Context of the data. It is authenticated but not
                encrypted, and must be the same when decrypting.

        Returns:
            bytes: Nonce followed by the encrypted data and its tag.
        """
        nonce = os.urandom(CryptoManager._GCM_NONCE_LENGTH)
        return nonce + AESGCM(key).encrypt(nonce, plaintext, aad)
    
    @staticmethod
    def symmetric_decrypt(key: bytes, data: bytes, aad: bytes) -> bytes:
        """Decrypts data and checks that it has not been modified.

        Args:
            key (bytes): Symmetric key.
            data (bytes): Output of symmetric_encrypt.
            aad (bytes): Context used when encrypting.

        Returns:
            bytes: Decrypted data.

        Raises:
            InvalidTag: If the key, the data or the context do not match.
        """
        length = CryptoManager._GCM_NONCE_LENGTH
        if len(data) < length:
            raise InvalidTag()
        return AESGCM(key).decrypt(data[:length], data[length:], aad)
    

    ### RSA functions
    @staticmethod
    def generate_key_rsa() -> tuple[rsa.RSAPrivateKey, rsa.RSAPublicKey]:
        """Generates a RSA private key.

        Returns:
            tuple[rsa.RSAPrivateKey, rsa.RSAPublicKey]: Private and public key.
        """
        private_key = rsa.generate_private_key(
            public_exponent=65537,  # Either 3 or 65537 (Legacy purposes)
            key_size=CryptoManager._RSA_KEY_LENGTH
        )

        public_key = private_key.public_key()

        return private_key, public_key
    
    @staticmethod
    def rsa_encrypt(public_key: rsa.RSAPublicKey, plaintext: bytes) -> bytes:
        """Encrypts data using RSA.

        Args:
            public_key (rsa.RSAPublicKey): RSA public key.
            plaintext (bytes): Data to encrypt.

        Returns:
            bytes: Encrypted data.
        """
        ciphertext = public_key.encrypt(
            plaintext,
            padding.OAEP(
                mgf=padding.MGF1(algorithm=hashes.SHA256()),
                algorithm=hashes.SHA256(),
                label=None
            )
        )

        return ciphertext
    
    @staticmethod
    def rsa_decrypt(private_key: rsa.RSAPrivateKey, ciphertext: bytes) -> bytes:
        """Decrypts data using RSA.

        Args:
            private_key (rsa.RSAPrivateKey): RSA private key.
            ciphertext (bytes): Data to decrypt.

        Returns:
            bytes: Decrypted data.
        """
        plaintext = private_key.decrypt(
            ciphertext,
            padding.OAEP(
                mgf=padding.MGF1(algorithm=hashes.SHA256()),
                algorithm=hashes.SHA256(),
                label=None
            )
        )

        return plaintext

    @staticmethod
    def sign(private_key: rsa.RSAPrivateKey, data: bytes) -> bytes:
        """Signs data using RSA.

        Args:
            private_key (rsa.RSAPrivateKey): RSA private key.
            data (bytes): Data to sign.

        Returns:
            bytes: Signature.
        """
        signature = private_key.sign(
            data,
            padding.PSS(
                mgf=padding.MGF1(hashes.SHA256()),
                salt_length=padding.PSS.MAX_LENGTH
            ),
            hashes.SHA256()
        )

        return signature
    
    @staticmethod
    def verify_signature(public_key: rsa.RSAPublicKey, data: bytes, signature: bytes) -> bool:
        """Verifies the signature of data.

        Args:
            public_key (rsa.RSAPublicKey): RSA public key.
            data (bytes): Data to verify.
            signature (bytes): Signature to verify.

        Returns:
            bool: True if the signature is valid, False otherwise.
        """
        try:
            public_key.verify(
                signature,
                data,
                padding.PSS(
                    mgf=padding.MGF1(hashes.SHA256()),
                    salt_length=padding.PSS.MAX_LENGTH
                ),
                hashes.SHA256()
            )
            return True
        except InvalidSignature:
            return False
