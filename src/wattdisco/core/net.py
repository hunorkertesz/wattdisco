"""What every request the app makes has in common (they are listed in PRIVACY.md)."""

import ssl


def tls_context() -> ssl.SSLContext:
    """Certificates from certifi, bundled with the app: a built app's own OpenSSL may look for them in a folder
    that doesn't exist on the rider's computer (the cause of "could not reach" in 1.1.0)."""
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except (ImportError, OSError):
        return ssl.create_default_context()
