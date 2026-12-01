"""Frozen-application entry point (PyInstaller).

``london_cipher/__main__.py`` uses package-relative imports, so the frozen
executable starts here and imports the package by its absolute name."""

import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()  # worker processes use the 'spawn' start method
    from london_cipher.__main__ import main

    sys.exit(main())
