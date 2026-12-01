"""London Cipher - OpenPGP Studio.

A desktop front end for GnuPG.  All OpenPGP cryptography is performed by
GnuPG through the official GPGME Python binding (``gpg``).  This package only
orchestrates those operations, applies recipient/output policy, and presents
results.  It contains no cryptographic primitives of its own.

Package layout:

* :mod:`london_cipher.core` - cryptographic orchestration, policy, file
  safety, metadata storage.  Has no Qt dependency.
* :mod:`london_cipher.ui` - PySide6 desktop interface.
"""

__version__ = "0.1.0"
APP_NAME = "London Cipher"
APP_TITLE = "London Cipher — OpenPGP Studio"
