"""PyInstaller entry point (absolute imports: frozen entry scripts run as
top-level modules, not as part of the package)."""
import sys

from aureom_cgi.ui.app import main

if __name__ == "__main__":
    sys.exit(main())
