"""Entry point.

    london-cipher                      start the desktop application
    london-cipher --demo-keyring       start the app on a disposable demo keyring (Alice)
    london-cipher --existing-keyring PATH
                                       explicitly use an existing GnuPG home (never by default)
    london-cipher demo [--out DIR] [--keep] [--large-mib N]
                                       run the 12-step demonstration in disposable keyrings
    london-cipher capabilities         print the runtime backend capability report
"""

from __future__ import annotations

import argparse
import json
import multiprocessing
import sys


def main(argv: list[str] | None = None) -> int:
    multiprocessing.freeze_support()  # required for frozen (PyInstaller) builds
    parser = argparse.ArgumentParser(prog="london-cipher", description="London Cipher - OpenPGP Studio")
    parser.add_argument("--demo-keyring", action="store_true",
                        help="open the GUI on a disposable keyring with development identities")
    parser.add_argument("--existing-keyring", metavar="PATH",
                        help="explicitly use an existing GnuPG home directory")
    parser.add_argument("--screenshots", metavar="DIR", help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command")
    d = sub.add_parser("demo", help="run the demonstration scenario")
    d.add_argument("--out", help="directory for demo-results.json")
    d.add_argument("--keep", action="store_true", help="keep the disposable keyrings for inspection")
    d.add_argument("--large-mib", type=int, default=256, help="size of the large file used for cancellation")
    sub.add_parser("capabilities", help="print backend capabilities")
    args = parser.parse_args(argv)

    if args.command == "demo":
        from .demo import run_demo
        ok = run_demo(args.out, keep=args.keep, large_file_mib=args.large_mib)
        return 0 if ok else 1
    if args.command == "capabilities":
        from .core.capabilities import capability_report
        print(json.dumps(capability_report(), indent=2))
        return 0
    from .ui.app import run_app
    return run_app(demo_keyring=args.demo_keyring, existing_keyring=args.existing_keyring,
                   screenshots=args.screenshots)


if __name__ == "__main__":
    sys.exit(main())
