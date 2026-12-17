"""Private HTTPS publisher for transport, signature and archive admission checks.

Each test gets its own short-lived loopback certificate and client context.
Neither the process defaults nor the operating system trust store are changed.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
from pathlib import Path
import ssl
import tempfile
import threading

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


@contextmanager
def serve(directory):
    host = ipaddress.ip_address("127.0.0.1")
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, str(host))])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(minutes=15))
            .serial_number(x509.random_serial_number()).public_key(key.public_key())
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(host)]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM))
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        chain = Path(tmp, "server.pem")
        chain.write_bytes(cert + key.private_bytes(serialization.Encoding.PEM,
                          serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        server.load_cert_chain(str(chain))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cadata=cert.decode("ascii"))
    routes, visits = {}, []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            visits.append(self.path)
            if (self.path not in routes or self.headers.get("Authorization")
                    or self.headers.get("Cookie") or self.headers.get("Content-Length", "0") != "0"):
                self.send_error(403)
                return
            body = routes[self.path]
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer((str(host), 0), Handler) as httpd:
        httpd.socket = server.wrap_socket(httpd.socket, server_side=True)
        worker = threading.Thread(target=httpd.serve_forever, args=(.05,), daemon=True)
        worker.start()
        try:
            yield f"https://{host}:{httpd.server_port}", routes, visits, context
        finally:
            httpd.shutdown()
            worker.join(timeout=10)
            assert not worker.is_alive()
