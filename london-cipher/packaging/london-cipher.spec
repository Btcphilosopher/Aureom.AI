# PyInstaller spec for a one-folder build of London Cipher.
#
#   pip install pyinstaller
#   pyinstaller packaging/london-cipher.spec --noconfirm
#
# GnuPG itself (gpg, gpg-agent, pinentry, gpgconf) is NOT bundled: it must be
# installed on the target system (it is a separate GPL program and is
# security-maintained by the platform).  libgpgme and the 'gpg' binding's
# compiled module are bundled by PyInstaller's dependency analysis.
# -*- mode: python -*-
from PyInstaller.utils.hooks import collect_submodules

block_cipher = None
hidden = collect_submodules("london_cipher") + collect_submodules("gpg") + ["PySide6.QtWidgets", "PySide6.QtGui", "PySide6.QtCore"]

a = Analysis(
    ["launcher.py"],
    pathex=["../src"],
    hiddenimports=hidden,
    excludes=["tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="london-cipher", console=False,
          debug=False, strip=False, upx=False)
coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, strip=False, upx=False, name="london-cipher")
