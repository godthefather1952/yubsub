"""One trusted way to open secure pages on every platform."""
import ssl

import certifi


def context():
    """Verify certificates with the bundled list too. A packaged Mac app finds none by itself."""
    trusted = ssl.create_default_context()
    trusted.load_verify_locations(certifi.where())
    return trusted
