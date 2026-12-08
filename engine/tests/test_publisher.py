"""Publisher artifacts must bind tested bytes and the installed trust key."""
import base64
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from getittaxed.updates import REQUIRED_RELEASE_FILES, UpdateManager, verify_signature

source = Path(__file__).resolve().parents[2] / 'scripts' / 'sign_release.py'
spec = importlib.util.spec_from_file_location('getittaxed_sign_release', source)
signer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(signer)


class PublisherTests(unittest.TestCase):
    def test_signed_package_and_feed_match_pinned_key_and_exact_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / 'release'
            key = Ed25519PrivateKey.generate()
            key_path = root / 'private.pem'
            key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            public = base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
            for name in REQUIRED_RELEASE_FILES:
                path = package / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'synthetic structural signing fixture')
            pinned = package / 'app/engine/getittaxed/release-public-key.txt'
            pinned.write_text(public)
            files = {path.relative_to(package).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                     for path in package.rglob('*') if path.is_file()}
            (package / 'manifest.json').write_text(json.dumps({'version': '0.2.0', 'platform': 'win-x64', 'files': files}))
            target, feed = root / 'release.gitu', root / 'feed.json'
            receipt = signer.sign_release(package, key_path, target, download_url='https://publisher.example/release.gitu', feed=feed)
            manager = UpdateManager(root / 'data', {'updates': {'trusted_public_key': public}})
            self.assertTrue(manager.inspect(target)['verified'])
            signed_feed = json.loads(feed.read_text())
            verify_signature(signed_feed['release'], signed_feed['signature'], public)
            self.assertEqual(receipt['sha256'], hashlib.sha256(target.read_bytes()).hexdigest())
            self.assertEqual(signed_feed['release']['sha256'], receipt['sha256'])
            (package / 'app/GetItTaxed.Desktop.exe').write_bytes(b'changed after testing')
            with self.assertRaisesRegex(ValueError, 'build manifest'):
                signer.sign_release(package, key_path, root / 'bad.gitu')
            self.assertFalse((root / 'bad.gitu').exists())
            pinned.write_text('a different trust key')
            with self.assertRaisesRegex(ValueError, 'public key'):
                signer.sign_release(package, key_path, root / 'wrong-key.gitu')


if __name__ == '__main__':
    unittest.main()
