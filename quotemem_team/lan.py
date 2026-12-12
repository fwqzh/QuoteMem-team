"""Opt-in single-interface LAN service. Trust travels in the invitation only."""
import base64
from datetime import datetime, timedelta, timezone
from ipaddress import IPv4Address, IPv4Network
import os
import socket
import ssl


def address(value):
    if value == "auto":
        # Route selection only. UDP connect sends no application data.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            try:
                sock.connect(("192.0.2.1", 9))
                value = sock.getsockname()[0]
            except OSError:
                raise ValueError("No default route. Specify a private LAN IPv4 address") from None
    ip = IPv4Address(value)
    if not (ip.is_loopback or any(ip in IPv4Network(net) for net in
                                  ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))):
        raise ValueError("Specify one private LAN IPv4 address, not a wildcard or public interface")
    return str(ip)


def prepare(root, host):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    cert = root / "lan.pem"
    key = root / "lan.key"
    if not cert.exists():
        private = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, host)])
        now = datetime.now(timezone.utc)
        leaf = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(private.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=365))
                .add_extension(x509.SubjectAlternativeName([x509.IPAddress(IPv4Address(host))]), critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .sign(private, hashes.SHA256()))
        with open(key, 'wb', opener=lambda p, flags: os.open(p, flags, 0o600)) as file:
            file.write(private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                             serialization.NoEncryption()))
        cert.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    der = ssl.PEM_cert_to_DER_cert(cert.read_text())
    return base64.urlsafe_b64encode(der).decode().rstrip("=")


def wrap(handler, root):
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(root / "lan.pem", root / "lan.key")

    class SecureHandler(handler):
        def setup(self):
            self.request.settimeout(self.timeout)
            self.request = tls.wrap_socket(self.request, server_side=True, do_handshake_on_connect=False)
            super().setup()

        def handle(self):
            try:
                super().handle()
            except (ssl.SSLError, ConnectionError):
                pass

        def finish(self):
            try:
                super().finish()
            finally:
                self.request.close()

    return SecureHandler
