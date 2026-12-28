
import re
import os, shutil
import json
import logging
import tempfile
from contextlib import contextmanager
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import serialization

from cipher import CryptoManager
from backup import BackupManager, OldDataLeftError
from locking import data_lock
from models import Secret, ContainerInfo, ContainerManager, SecretNotFoundError

class FileCorruptedException(Exception):
    """Exception raised for errors when a file is corrupted.

    Attributes:
        message (str): Explanation of the error.
    """
    def __init__(self, message="File corrupted"):
        self.message = message
        super().__init__(self.message)

class MissingFileError(FileCorruptedException):
    """Raised when a file needed to log in does not exist."""

    def __init__(self, path):
        super().__init__(f"{path} is missing. If you have a backup, restore it "
                         "to recover the data")

class DeletionError(Exception):
    """Raised when the files of a user could not be deleted."""

class SaveError(Exception):
    """Raised when the data could not be written. The previous one is kept."""

    def __init__(self, error):
        super().__init__(f"The data could not be saved: {error}")

class UserDeletedError(Exception):
    """Raised when another session has deleted the user."""

    def __init__(self):
        super().__init__("The data of this user has been deleted.")

class VaultFileManager:
    """Manages file operations for PyCryptoVault.

    Attributes:
        PROJECT_ROOT (str): The root directory of the project.
        DATA_PATH (str): The path to the PyCryptoVault directory.
    """
    # Determine the project's root directory
    PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
    DATA_PATH = os.path.join(PROJECT_ROOT, ".pycryptovault/vaults")


    @staticmethod
    @contextmanager
    def _explain_write_errors():
        try:
            yield
        except OSError as e:
            raise SaveError(e) from e

    @classmethod
    def _write_file(cls, path: str, data: bytes):
        """Replaces a file atomically. Only the owner can read it.

        If the program stops halfway, the previous file is kept intact.

        Raises:
            SaveError: If it cannot be written, for example with a full disk.
        """
        with cls._explain_write_errors():
            # mkstemp creates the file with permissions 0600
            fd, temp_path = tempfile.mkstemp(dir=os.path.dirname(path),
                                             prefix=".tmp-")
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(temp_path, path)
            except BaseException:
                os.remove(temp_path)
                raise

    @staticmethod
    def _context(kind: str, identifier: str) -> bytes:
        """Binds an encrypted file to its type and owner, so that files
        cannot be swapped with each other."""
        return f"pycryptovault:v1:{kind}:{identifier}".encode('utf-8')

    @staticmethod
    def _decrypt(path: str, key: bytes, data: bytes, context: bytes) -> bytes:
        try:
            return CryptoManager.symmetric_decrypt(key, data, context)
        except InvalidTag:
            raise FileCorruptedException(
                f"{path} has been modified, is damaged or was created with an "
                "incompatible version") from None

    @classmethod
    def encrypt_main_data(cls, username, sym_key, c_manager: ContainerManager):
        return CryptoManager.symmetric_encrypt(
            sym_key, json.dumps(c_manager.to_dict()).encode('utf-8'),
            cls._context("main", username))

    @classmethod
    def encrypt_key(cls, username, private_key, sym_key: bytes) -> bytes:
        """Encrypts the user's symmetric key and signs the result.

        Anyone can encrypt with the public key. The signature proves that
        the key was written by the owner of the private key.
        """
        encrypted = CryptoManager.rsa_encrypt(private_key.public_key(), sym_key)
        signature = CryptoManager.sign(
            private_key, cls._context("key", username) + encrypted)
        return signature + encrypted

    @classmethod
    def get_user_dir(cls, username: str) -> str:
        user_dir = os.path.join(os.path.expanduser(cls.DATA_PATH), username)
        return user_dir
    
    @classmethod
    def has_user_data(cls, username: str) -> bool:
        """Whether registering this user would destroy something.

        A folder with only the keys was left by an interrupted registration of
        a previous version. It has nothing to recover.
        """
        try:
            names = os.listdir(cls.get_user_dir(username))
        except FileNotFoundError:
            return False
        return any(name != ".keys" and not name.startswith(".tmp-")
                   for name in names)

    @classmethod
    def get_filepaths(cls, username):
        user_dir = cls.get_user_dir(username)
        keys_dir = os.path.join(user_dir, ".keys")

        salt_file = os.path.join(keys_dir, f"{username}_salt")
        private_key_file = os.path.join(keys_dir, f"{username}_private_key")
        public_key_file = os.path.join(keys_dir, f"{username}_public_key")

        key_file = os.path.join(user_dir, f"key")
        main_file = os.path.join(user_dir, f"main")

        return {
            'user_dir': user_dir,
            'keys_dir': keys_dir,
            'salt': salt_file,
            'private_key': private_key_file,
            'public_key': public_key_file,
            'key': key_file,
            'main': main_file
        }
    
    @classmethod
    def get_container_filepath(cls, username, container: ContainerInfo):
        files = cls.get_filepaths(username)
        user_dir = files['user_dir']
        # The name is chosen by the user, so it must not be part of the path
        return os.path.join(user_dir, container.id)

    @classmethod
    def init_user_dir(cls, username, salt, pem_private_key,
                      pem_public_key, c_manager_enc, keys_enc):
        """Creates a user. The data must be locked.

        The files are written in another folder and moved at the end, so the
        user never stays half created.
        """
        files = cls.get_filepaths(username)
        user_dir = files['user_dir']
        contents = {
            files['salt']: salt,
            files['private_key']: pem_private_key,
            files['public_key']: pem_public_key,
            files['key']: keys_enc,
            files['main']: c_manager_enc
        }

        data_dir = os.path.dirname(user_dir)
        with cls._explain_write_errors():
            os.makedirs(data_dir, mode=0o700, exist_ok=True)
            # mkdtemp creates the folder with permissions 0700
            temp_dir = tempfile.mkdtemp(dir=os.path.dirname(data_dir),
                                        prefix=".register-")
            try:
                new_dir = os.path.join(temp_dir, "new")
                os.mkdir(new_dir, 0o700)
                os.mkdir(os.path.join(new_dir, ".keys"), 0o700)
                for path, data in contents.items():
                    cls._write_file(
                        os.path.join(new_dir, os.path.relpath(path, user_dir)), data)
                if os.path.exists(user_dir):    # See has_user_data
                    os.rename(user_dir, os.path.join(temp_dir, "old"))
                os.rename(new_dir, user_dir)
                logging.debug("User directory created: %s", user_dir)
            finally:
                # If something is left, it has nothing useful
                shutil.rmtree(temp_dir, ignore_errors=True)

    @classmethod
    def read_salt(cls, username):
        files = cls.get_filepaths(username)
        salt_file = files['salt']
        
        try:
            with open(salt_file, 'rb') as f:
                salt = f.read()
        except FileNotFoundError:
            raise MissingFileError(salt_file) from None

        return salt
    
    @classmethod
    def read_private_key(cls, username, password_key):
        files = cls.get_filepaths(username)
        private_key_file = files['private_key']

        try:
            with open(private_key_file, 'rb') as pem_file:
                pem = pem_file.read()
        except FileNotFoundError:
            raise MissingFileError(private_key_file) from None

        return serialization.load_pem_private_key(pem, password=password_key)

    @classmethod
    def read_key_file(cls, username, private_key):
        files = cls.get_filepaths(username)
        key_file = files['key']

        try:
            with open(key_file, 'rb') as f:
                data = f.read()
        except FileNotFoundError:
            raise MissingFileError(key_file) from None

        signature_length = private_key.key_size // 8
        signature = data[:signature_length]
        encrypted = data[signature_length:]
        if not CryptoManager.verify_signature(
                private_key.public_key(),
                cls._context("key", username) + encrypted, signature):
            raise FileCorruptedException(
                f"{key_file} has been modified, is damaged or was created with "
                "an incompatible version")

        return CryptoManager.rsa_decrypt(private_key, encrypted)
    
    @classmethod
    def read_main_file(cls, username, sym_key):
        logging.debug("Reading main file for user: %s", username)
        files = cls.get_filepaths(username)
        main_file = files['main']

        try:
            with open(main_file, 'rb') as f:
                main_enc = f.read()
        except FileNotFoundError:
            raise MissingFileError(main_file) from None
        except Exception as e:
            raise FileCorruptedException(f"Error reading main file: {main_file}")

        main_data = cls._decrypt(
            main_file, sym_key, main_enc, cls._context("main", username))
        main_data = json.loads(main_data)

        c_manager = ContainerManager.from_dict(main_data)

        # Check if all files are still there
        user_files = os.listdir(files['user_dir'])
        valid = all(container.id in user_files
                     for container in c_manager.containers.values())
        if not valid:
            logging.warning("Some containers are missing in %s", main_file)
        logging.debug("Main file read successfully: %s", main_file)
        return c_manager

    @classmethod
    def read_container(cls, username, container_info: ContainerInfo):
        path = cls.get_container_filepath(username, container_info)
        if not os.path.exists(path):
            raise FileCorruptedException(f"Container file is missing: {path}")
        
        with open(path, 'rb') as f:
            container_encrypted = f.read()
        
        container_decrypted = cls._decrypt(
            path, container_info.key, container_encrypted,
            cls._context("container", container_info.id)
        ).decode('utf-8')
        container_json = json.loads(container_decrypted)

        if (container_info.id != container_json['id']
            or container_info.name != container_json['name']):
            raise FileCorruptedException(f"Error reading Container {path}")
        
        secrets = [Secret.from_dict(s) for s in container_json['secrets']]
        return secrets
    
    @classmethod
    def update_main_file(cls, username, sym_key, c_manager: ContainerManager):
        path = cls.get_filepaths(username)['main']

        c_manager_encrypted = cls.encrypt_main_data(
            username, sym_key, c_manager)

        # Warning: Overwrites file
        cls._write_file(path, c_manager_encrypted)

    ### CONTAINER ONLY METHODS
    @classmethod
    def save_container(cls, username, container_info: ContainerInfo, 
                       secrets: list[Secret]):
        path = cls.get_container_filepath(username, container_info)

        # print("Secrets", secrets)
        # for secret in secrets:
        #     print("Secret type=", type(secret))
        file_data = {
            "id": container_info.id,
            "name": container_info.name,
            "secrets": [secret.to_dict() for secret in secrets]
        }
        file_json = json.dumps(file_data).encode('utf-8')
        file_data_encrypted = CryptoManager.symmetric_encrypt(
            container_info.key, file_json,
            cls._context("container", container_info.id)
        )

        # Warning: Overwrites file
        cls._write_file(path, file_data_encrypted)
    
    @classmethod
    def add_new_container(cls, username, container: ContainerInfo):
        path = cls.get_container_filepath(username, container)
        if os.path.exists(path):
            raise ValueError("Container already exists")
        cls.save_container(username, container, [])
    
    @classmethod
    def delete_container(cls, username, container_info: ContainerInfo,
                         raise_error=False):
        path = cls.get_container_filepath(username, container_info)

        try:
            os.remove(path)
        except FileNotFoundError:
            if raise_error:
                raise FileNotFoundError(f"Container file not found: {path}")
        except OSError as e:
            raise DeletionError("The container has been deleted, but its "
                                f"encrypted file is still in {path}: {e}") from e

    @classmethod
    def delete_user(cls, username):
        """Deletes all the files of a user.

        Raises:
            DeletionError: If it could not be completed.
        """
        user_dir = cls.get_user_dir(username)
        # Moved first, so that the user never stays half deleted
        temp_dir = None
        try:
            temp_dir = tempfile.mkdtemp(
                dir=os.path.dirname(os.path.expanduser(cls.DATA_PATH)),
                prefix=".deleted-")
            os.rename(user_dir, os.path.join(temp_dir, "user"))
        except OSError as e:
            if temp_dir:
                os.rmdir(temp_dir)
            raise DeletionError(f"The user could not be deleted: {e}") from e
        try:
            shutil.rmtree(temp_dir)
        except OSError as e:
            raise DeletionError("The user has been deleted, but some encrypted "
                                f"files are still in {temp_dir}: {e}") from e

class User:
    """User information of the PyCryptoVault file.

    Attributes:
        username (str): The username.
        key (bytes): The symmetric key.
        private_key: The private key.
    """

    def __init__(self, username, key, private_key):
        self.username = username
        self.key = key
        self.private_key = private_key
        #self.path = path

class AuthException(Exception):
    """Exception raised for errors in the authentication process.

    Attributes:
        message -- explanation of the error
    """

    def __init__(self, message="Authentication error occurred"):
        self.message = message
        super().__init__(self.message)

class AuthSystem:
    """Manages the user authentication system.

    Attributes:
        USERNAME_VALID_CHARS (str): Regular expression for valid username characters.
        USERNAME_RULES (dict): What a valid username needs, and how to check it.
        PASSWORD_MIN_LENGTH (int): Minimum length for passwords.
        SPECIAL_CHARS (str): Regular expression for special characters in passwords.
        PASSWORD_RULES (dict): What a valid password needs, and how to check it.
    """
    @classmethod
    def register(cls, username: str, password: str) -> User:
        logging.debug("AuthSystem registering user: %s", username)
        # Check valid data
        if not cls.validate_username(username):
            logging.debug("Invalid username: %s", username)
            raise AuthException("Invalid username")
        if VaultFileManager.has_user_data(username):
            logging.debug("User already exists: %s", username)
            raise AuthException("User already exists")
        if not cls.validate_password(password, username):
            logging.debug("Invalid password")
            raise AuthException("Password is too weak. ")
        
        # Initialize data
        salt = CryptoManager.generate_salt()
        password_key = CryptoManager.derive_key(password, salt)
        private_key, public_key = CryptoManager.generate_key_rsa()

        pem_private_key = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.BestAvailableEncryption(
                password_key)
        )
        pem_public_key = public_key.public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo
        )

        c_manager = ContainerManager()
        sym_key = CryptoManager.generate_key_symmetric()
        c_manager_encrypted = VaultFileManager.encrypt_main_data(
            username, sym_key, c_manager)
        keys_encrypted = VaultFileManager.encrypt_key(username, private_key, sym_key)

        with data_lock(VaultFileManager.DATA_PATH):
            # Another session may have registered it while creating the keys
            if VaultFileManager.has_user_data(username):
                raise AuthException("User already exists")
            VaultFileManager.init_user_dir(username=username,
                                        salt=salt,
                                        pem_private_key=pem_private_key,
                                        pem_public_key=pem_public_key,
                                        c_manager_enc=c_manager_encrypted,
                                        keys_enc=keys_encrypted)

        return User(username, sym_key, private_key), c_manager
        
    @classmethod
    def login(cls, username: str, password: str) -> User:
        # Check valid data
        if not cls.validate_username(username):
            raise AuthException("Invalid username, or corrupted directory")

        with data_lock(VaultFileManager.DATA_PATH):
            if not cls.user_exists(username):
                raise AuthException("User does not exist")
            salt = VaultFileManager.read_salt(username)

        # Slow on purpose, so other sessions do not have to wait for it
        password_key = CryptoManager.derive_key(password, salt)

        with data_lock(VaultFileManager.DATA_PATH):
            if not cls.user_exists(username):
                raise AuthException("User does not exist")
            try:
                private_key = VaultFileManager.read_private_key(username, password_key)
            except MissingFileError:
                raise
            except Exception:
                raise AuthException("Password is incorrect")
            sym_key = VaultFileManager.read_key_file(username, private_key)
        return User(username, sym_key, private_key)

    USERNAME_VALID_CHARS = r'^(?![0-9])[\w-]+$'
    USERNAME_RULES = {
        "Only letters, numbers, '_' and '-'":
            lambda name: bool(re.fullmatch(r"[\w-]+", name)),
        "It cannot start with a number":
            lambda name: not re.match(r"[0-9]", name),
    }
    @classmethod
    def validate_username(cls, username: str) -> bool:
        # Unlike match, it does not accept a line break at the end
        return bool(re.fullmatch(cls.USERNAME_VALID_CHARS, username))

    PASSWORD_MIN_LENGTH = 10
    SPECIAL_CHARS = r'[!@#$%^&*()_+[\]{};:\'",.<>?/`~]'
    PASSWORD_RULES = {
        f"At least {PASSWORD_MIN_LENGTH} characters":
            lambda password, _: len(password) >= AuthSystem.PASSWORD_MIN_LENGTH,
        "At least one lowercase letter":
            lambda password, _: bool(re.search(r'[a-z]', password)),
        "At least one uppercase letter":
            lambda password, _: bool(re.search(r'[A-Z]', password)),
        "At least one digit":
            lambda password, _: bool(re.search(r'[0-9]', password)),
        "At least one special character, such as ! @ # $ % & * ( ) _ . , ?":
            lambda password, _: bool(re.search(AuthSystem.SPECIAL_CHARS, password)),
        "It cannot contain the username":
            lambda password, username: username.lower() not in password.lower(),
    }
    @classmethod
    def validate_password(cls, password: str, username: str) -> bool:
        return all(rule(password, username) for rule in cls.PASSWORD_RULES.values())

    @staticmethod
    def user_exists(username: str) -> bool:
        """A user with missing files also exists: see MissingFileError."""
        return os.path.isdir(VaultFileManager.get_user_dir(username))

class PyCryptoVault:

    def __init__(self):
        self.user = None
        self.c_manager = None
        self.backup_manager = None

    @contextmanager
    def __open_index(self):
        """Locks the data and reads the index of containers again.

        Another session may have changed it. Saving an old copy would lose the
        keys of the containers created meanwhile.
        """
        if not self.user:
            raise AuthException('User must be log in.')
        with data_lock(VaultFileManager.DATA_PATH):
            try:
                self.c_manager = VaultFileManager.read_main_file(
                    username=self.user.username,
                    sym_key=self.user.key)
            except MissingFileError:
                if AuthSystem.user_exists(self.user.username):
                    raise
                raise UserDeletedError() from None
            yield

    def __save_index(self):
        VaultFileManager.update_main_file(
            username=self.user.username,
            sym_key=self.user.key,
            c_manager=self.c_manager
        )

    ### Auth functions
    def is_username_valid(self, username, is_a_new_user=False):
        if not AuthSystem.validate_username(username):
            return False, False     # It must not be used as a path
        if is_a_new_user:
            # (VALID CHARACTERS?, NOT ALREADY EXIST?=VALID?)
            return True, not VaultFileManager.has_user_data(username)
        else:
            # (VALID CHARACTERS?, ALREADY EXIST?=VALID?)
            return True, AuthSystem.user_exists(username)
    
    def is_password_valid(self, password, username):
        return AuthSystem.validate_password(password, username)

    def register(self, username, password):
        logging.debug("PyCryptoVault registering user %s", username)
        self.user, self.c_manager = AuthSystem.register(username, password)

    def login(self, username, password):
        logging.debug("PyCryptoVault logging in user %s", username)
        self.user = AuthSystem.login(username, password)
        try:
            with self.__open_index():
                pass
        except UserDeletedError:
            self.logout()
            raise AuthException("User does not exist") from None

    def logout(self):
        """Forgets the user, their keys and the linked Drive account."""
        self.user = None
        self.c_manager = None
        self.backup_manager = None

    ### USER MENU
    def list_containers(self, search=None):
        with self.__open_index():
            if search:
                return self.c_manager.list_container_search(search)
            return self.c_manager.list_containers()

    def create_container(self, name):
        key = CryptoManager.generate_key_symmetric()
        new = ContainerInfo(name=name, key=key)
        with self.__open_index():
            self.c_manager.add_new_container(new)
            VaultFileManager.add_new_container(self.user.username, container=new)
            self.__save_index()
        return new

    def __read_container(self, id):
        """Returns the container and its secrets. The index must be open."""
        container_info = self.c_manager.get_container(id)
        secrets = VaultFileManager.read_container(self.user.username,
                                               container_info)
        return container_info, secrets

    def show_container(self, id):
        with self.__open_index():
            return self.__read_container(id)[1]

    def show_container_search(self, search):
        return self.show_container(self.list_containers(search).id)

    def add_secret(self, id, secret_name, secret_content):
        with self.__open_index():
            container_info, secrets = self.__read_container(id)
            secrets.append(Secret(secret_name, secret_content))
            VaultFileManager.save_container(self.user.username,
                                         container_info=container_info,
                                         secrets=secrets)
        return container_info
    
    def add_secret_search(self, search, secret_name, secret_content):
        return self.add_secret(self.list_containers(search).id,
                               secret_name, secret_content)

    def __replace_secret(self, id, old: Secret, new: list[Secret]):
        """Replaces a secret with a list of secrets, empty to delete it.

        The secret is searched by its content and not by its position, which
        could be another secret if the file has changed since it was read.
        """
        with self.__open_index():
            container_info, secrets = self.__read_container(id)
            for i, secret in enumerate(secrets):
                if secret.to_dict() == old.to_dict():
                    secrets[i:i + 1] = new
                    break
            else:
                raise SecretNotFoundError()
            VaultFileManager.save_container(self.user.username,
                                         container_info=container_info,
                                         secrets=secrets)

    def edit_secret(self, id, secret: Secret, new_name, new_content):
        self.__replace_secret(id, secret, [Secret(new_name, new_content)])

    def delete_secret(self, id, secret: Secret):
        self.__replace_secret(id, secret, [])

    def delete_container(self, id):
        with self.__open_index():
            c_info = self.c_manager.delete_container(id)
            # The index goes first: if this stops halfway, it never points to
            # a file that does not exist
            self.__save_index()
            VaultFileManager.delete_container(self.user.username,
                                           container_info=c_info)
    
    def delete_container_search(self, search):
        return self.delete_container(self.list_containers(search).id)

    def delete_user(self):
        # The data is not read, so that a damaged account can be deleted
        if not self.user:
            raise AuthException('User must be log in.')

        with data_lock(VaultFileManager.DATA_PATH):
            if not os.path.exists(VaultFileManager.get_user_dir(self.user.username)):
                raise UserDeletedError()
            VaultFileManager.delete_user(self.user.username)
        self.logout()

    ### GOOGLE DRIVE
    def __get_backup_manager(self, linked=True):
        if not self.backup_manager:
            self.backup_manager = BackupManager(VaultFileManager.DATA_PATH)
        if linked and not self.backup_manager.drive:
            self.backup_manager.link_account()
        return self.backup_manager

    def has_local_data(self):
        return self.__get_backup_manager(linked=False).has_local_data()

    def link_google_drive(self):
        self.__get_backup_manager(linked=False).link_account()

    def find_backup(self):
        """See BackupManager.find_backup."""
        return self.__get_backup_manager().find_backup()

    def upload_backup(self, replaces=None):
        """See BackupManager.upload_backup."""
        self.__get_backup_manager().upload_backup(replaces)

    def backup_to_google_drive(self, confirm):
        """See BackupManager.save_backup."""
        return self.__get_backup_manager().save_backup(confirm)

    def is_google_drive_linked(self):
        return self.__get_backup_manager(linked=False).drive is not None

    def cancel_google_login(self):
        """Stops waiting for the browser, if it is. The only method that can be
        called while another one is running in a different thread."""
        if self.backup_manager:
            self.backup_manager.cancel_login()

    def download_backup(self):
        """See BackupManager.download_backup."""
        return self.__get_backup_manager().download_backup()

    def restore_backup(self, backup):
        """Restores the data of all the users, which ends the session."""
        try:
            self.__get_backup_manager().restore_backup(backup)
        except OldDataLeftError:
            self.logout()
            raise
        self.logout()

    def load_backup_from_google_drive(self, confirm):
        """Restores the data of all the users. See BackupManager.load_backup.

        The session ends if the data is replaced, because the keys in memory
        may not be valid for the restored files.
        """
        try:
            result = self.__get_backup_manager().load_backup(confirm)
        except OldDataLeftError:
            self.logout()
            raise
        if result == "restored":
            self.logout()
        return result
