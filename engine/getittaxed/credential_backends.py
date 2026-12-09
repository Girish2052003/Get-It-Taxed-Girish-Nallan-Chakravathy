"""Native per-user credential storage; an unavailable store is never plaintext.

Status and metadata reads do not request an unlock. Only the explicit unlock
action may display the operating system's own authentication UI. Profile keys
are scoped to the canonical application data directory, including isolated
test installations. No external error text or secret is included in errors.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import sys
from contextlib import closing, contextmanager
from pathlib import Path


class CredentialError(RuntimeError):
    def __init__(self, message, *, state="unavailable"):
        super().__init__(message)
        self.state = state


def store_scope(directory):
    return hashlib.sha256(os.fsencode(str(Path(directory).resolve()))).hexdigest()


def status_value(backend, *, available, locked=None, persistent=True, message=""):
    return {"backend": backend, "persistent": persistent, "available": available,
            "locked": locked, "requires_unlock": locked is True, "message": message}


class MemoryCredentials:
    """Explicit unpackaged development mode; never selected by availability."""
    name = "development_session"

    def __init__(self):
        self.values = {}

    def status(self):
        return status_value(self.name, available=True, locked=False, persistent=False,
                            message="Explicit development mode: keys last only for this process.")

    def get(self, identity):
        return self.values.get(identity, "")

    def set(self, identity, secret):
        if secret:
            self.values[identity] = secret
        else:
            self.values.pop(identity, None)

    def contains(self, identity):
        return identity in self.values

    def unlock(self):
        return self.status()


class LinuxSecretService:
    name = "linux_secret_service"

    def __init__(self, scope):
        self.scope = scope

    @contextmanager
    def _collection(self, *, create=False):
        try:
            import secretstorage
            with closing(secretstorage.dbus_init()) as connection:
                if not secretstorage.check_service_availability(connection):
                    raise CredentialError("Linux Secret Service is unavailable. Start a desktop keyring service and try again.")
                # get_default_collection may create a collection and show a
                # prompt. It is reserved for the explicit unlock action.
                if create:
                    secretstorage.get_default_collection(connection)
                collection = secretstorage.get_collection_by_alias(connection, "default")
                # Never use the session collection: it is not persistent.
                if collection.collection_path == "/org/freedesktop/secrets/collection/session":
                    raise CredentialError("The Secret Service default collection is temporary; choose a persistent desktop keyring.")
                yield collection
        except CredentialError:
            raise
        except Exception as exc:
            try:
                from secretstorage.exceptions import LockedException, PromptDismissedException
                locked = isinstance(exc, (LockedException, PromptDismissedException))
            except ImportError:
                locked = False
            if locked:
                raise CredentialError("The desktop keyring is locked. Use Unlock secure storage and complete its prompt.", state="locked") from None
            raise CredentialError("Linux Secret Service is unavailable or has no persistent default keyring. Open your desktop keyring application, then use Unlock secure storage.") from None

    def _attributes(self, identity):
        return {"application": "org.getittaxed", "scope": self.scope, "profile": identity}

    @staticmethod
    def _unlocked(collection):
        if collection.is_locked():
            raise CredentialError("The desktop keyring is locked. Use Unlock secure storage and complete its prompt.", state="locked")

    def status(self):
        try:
            with self._collection() as collection:
                locked = collection.is_locked()
            return status_value(self.name, available=True, locked=locked,
                                message="Unlock the desktop keyring to access saved keys." if locked else "Keys are protected by the desktop Secret Service.")
        except CredentialError as exc:
            return status_value(self.name, available=False, locked=True if exc.state == "locked" else None, message=str(exc))

    def contains(self, identity):
        with self._collection() as collection:
            # SearchItems is metadata only; no secret is decrypted here.
            return next(collection.search_items(self._attributes(identity)), None) is not None

    def get(self, identity):
        with self._collection() as collection:
            self._unlocked(collection)
            items = list(collection.search_items(self._attributes(identity)))
            if len(items) > 1:
                raise CredentialError("The keyring contains conflicting entries for this profile. Remove the duplicates in your keyring application.", state="ambiguous")
            return items[0].get_secret().decode("utf-8") if items else ""

    def set(self, identity, secret):
        with self._collection() as collection:
            self._unlocked(collection)
            if secret:
                collection.create_item("Get It Taxed model credential", self._attributes(identity),
                                       secret.encode("utf-8"), replace=True)
            else:
                for item in collection.search_items(self._attributes(identity)):
                    item.delete()

    def unlock(self):
        with self._collection(create=True) as collection:
            if collection.is_locked():
                collection.unlock(timeout=120)
            self._unlocked(collection)
        return self.status()


class MacOSKeychain:
    name = "macos_keychain"
    _NOT_FOUND = -25300
    _DUPLICATE = -25299
    _LOCKED = {-25293, -25308, -128}

    def __init__(self, scope):
        self.service = "org.getittaxed.credentials." + scope
        self._security = None
        self._foundation = None

    def _load(self):
        if self._security is not None:
            return
        try:
            cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
            security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
            pointer = ctypes.c_void_p
            signatures = {
                "CFStringCreateWithCString": ([pointer, ctypes.c_char_p, ctypes.c_uint32], pointer),
                "CFDataCreate": ([pointer, pointer, ctypes.c_long], pointer),
                "CFDataGetLength": ([pointer], ctypes.c_long),
                "CFDataGetBytePtr": ([pointer], pointer),
                "CFGetTypeID": ([pointer], ctypes.c_ulong),
                "CFDataGetTypeID": ([], ctypes.c_ulong),
                "CFDictionaryCreate": ([pointer, pointer, pointer, ctypes.c_long, pointer, pointer], pointer),
                "CFRelease": ([pointer], None),
            }
            for name, (arguments, result) in signatures.items():
                function = getattr(cf, name)
                function.argtypes, function.restype = arguments, result
            for name, arguments in {
                "SecItemCopyMatching": [pointer, ctypes.POINTER(pointer)],
                "SecItemAdd": [pointer, ctypes.POINTER(pointer)],
                "SecItemUpdate": [pointer, pointer], "SecItemDelete": [pointer],
                "SecKeychainCopyDefault": [ctypes.POINTER(pointer)],
                "SecKeychainGetStatus": [pointer, ctypes.POINTER(ctypes.c_uint32)],
                "SecKeychainUnlock": [pointer, ctypes.c_uint32, pointer, ctypes.c_ubyte],
            }.items():
                function = getattr(security, name)
                function.argtypes, function.restype = arguments, ctypes.c_int32
            self._foundation, self._security = cf, security
        except (OSError, AttributeError):
            raise CredentialError("The native macOS Keychain service could not be loaded.") from None

    def _constant(self, name):
        library = self._foundation if name.startswith("kCF") else self._security
        return ctypes.c_void_p.in_dll(library, name).value

    @contextmanager
    def _dictionary(self, fields):
        self._load()
        cf = self._foundation
        owned = []
        try:
            keys, values = [], []
            for key, value in fields.items():
                keys.append(self._constant(key))
                if isinstance(value, tuple) and value[0] == "constant":
                    value = self._constant(value[1])
                elif isinstance(value, bytes):
                    data = ctypes.create_string_buffer(value)
                    value = cf.CFDataCreate(None, data, len(value))
                    owned.append(value)
                elif isinstance(value, str):
                    value = cf.CFStringCreateWithCString(None, value.encode("utf-8"), 0x08000100)
                    owned.append(value)
                elif value is True:
                    value = self._constant("kCFBooleanTrue")
                else:
                    raise CredentialError("Invalid native credential request.")
                if not value:
                    raise CredentialError("macOS could not allocate a secure credential request.")
                values.append(value)
            key_array = (ctypes.c_void_p * len(keys))(*keys)
            value_array = (ctypes.c_void_p * len(values))(*values)
            key_callbacks = ctypes.c_byte.in_dll(cf, "kCFTypeDictionaryKeyCallBacks")
            value_callbacks = ctypes.c_byte.in_dll(cf, "kCFTypeDictionaryValueCallBacks")
            dictionary = cf.CFDictionaryCreate(None, key_array, value_array, len(keys),
                                                ctypes.byref(key_callbacks), ctypes.byref(value_callbacks))
            if not dictionary:
                raise CredentialError("macOS could not allocate a secure credential request.")
            owned.append(dictionary)
            yield dictionary
        finally:
            for value in reversed(owned):
                if value:
                    cf.CFRelease(value)

    def _check(self, code, *, missing=False):
        if code == 0 or missing and code == self._NOT_FOUND:
            return
        if code in self._LOCKED:
            raise CredentialError("macOS Keychain is locked or denied access. Use Unlock secure storage or allow the application in Keychain Access.", state="locked")
        raise CredentialError(f"macOS Keychain could not complete the request (status {int(code)}).")

    def _query(self, identity):
        return {"kSecClass": ("constant", "kSecClassGenericPassword"),
                "kSecAttrService": self.service, "kSecAttrAccount": identity,
                "kSecUseAuthenticationUI": ("constant", "kSecUseAuthenticationUIFail")}

    def status(self):
        keychain = ctypes.c_void_p()
        try:
            self._load()
            self._check(self._security.SecKeychainCopyDefault(ctypes.byref(keychain)))
            flags = ctypes.c_uint32()
            self._check(self._security.SecKeychainGetStatus(keychain, ctypes.byref(flags)))
            locked = not bool(flags.value & 1)
            return status_value(self.name, available=True, locked=locked,
                                message="Unlock macOS Keychain to access saved keys." if locked else "Keys are protected by macOS Keychain.")
        except CredentialError as exc:
            return status_value(self.name, available=False, locked=True if exc.state == "locked" else None, message=str(exc))
        finally:
            if keychain.value and self._foundation:
                self._foundation.CFRelease(keychain)

    def contains(self, identity):
        result = ctypes.c_void_p()
        with self._dictionary({**self._query(identity), "kSecReturnAttributes": True}) as query:
            try:
                code = self._security.SecItemCopyMatching(query, ctypes.byref(result))
                self._check(code, missing=True)
                return code != self._NOT_FOUND
            finally:
                if result.value:
                    self._foundation.CFRelease(result)

    def get(self, identity):
        result = ctypes.c_void_p()
        with self._dictionary({**self._query(identity), "kSecReturnData": True}) as query:
            try:
                code = self._security.SecItemCopyMatching(query, ctypes.byref(result))
                self._check(code, missing=True)
                if code == self._NOT_FOUND:
                    return ""
                if not result.value or self._foundation.CFGetTypeID(result) != self._foundation.CFDataGetTypeID():
                    raise CredentialError("macOS Keychain returned invalid credential data.")
                size = self._foundation.CFDataGetLength(result)
                if not 0 <= size <= 1024 * 1024:
                    raise CredentialError("The saved credential exceeds its size limit.")
                return ctypes.string_at(self._foundation.CFDataGetBytePtr(result), size).decode("utf-8")
            finally:
                if result.value:
                    self._foundation.CFRelease(result)

    def set(self, identity, secret):
        fields = self._query(identity)
        if not secret:
            with self._dictionary(fields) as query:
                self._check(self._security.SecItemDelete(query), missing=True)
            return
        with self._dictionary({**fields, "kSecValueData": secret.encode("utf-8")}) as attributes:
            code = self._security.SecItemAdd(attributes, None)
        if code == self._DUPLICATE:
            with self._dictionary(fields) as query, self._dictionary({"kSecValueData": secret.encode("utf-8")}) as changes:
                code = self._security.SecItemUpdate(query, changes)
        self._check(code)

    def unlock(self):
        self._load()
        # A null password with usePassword=False asks macOS to own the prompt;
        # the application never asks for or receives the user's OS password.
        self._check(self._security.SecKeychainUnlock(None, 0, None, False))
        return self.status()


def native_backend(directory, *, packaged=None):
    if packaged is None:
        packaged = Path(__file__).with_name("release-platform.txt").is_file()
    development = os.environ.get("GETITTAXED_DEVELOPMENT_CREDENTIALS")
    if development:
        if development != "memory" or packaged:
            raise CredentialError("Development credential fallback is forbidden in a packaged installation.")
        return MemoryCredentials()
    scope = store_scope(directory)
    if sys.platform == "darwin":
        return MacOSKeychain(scope)
    if sys.platform.startswith("linux"):
        return LinuxSecretService(scope)
    raise CredentialError("This operating system has no installed secure credential backend.")
