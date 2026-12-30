"""Backward-compatible entry point for Fusync AI desktop shell.

The application now lives in desktop_app/ and gateway_server/.
"""

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from desktop_app.desktop import main  # noqa: E402

if __name__ == "__main__":
    main()
