# Sémaphore, par ETDEL — https://github.com/theptitprince/Semaphore
# Copyright (C) 2026 ETDEL · Licence GPL-3.0-or-later (voir les fichiers LICENSE et NOTICE)
"""Lancement : python -m sdrscan [--simu]"""

import argparse
import sys

from PySide6.QtWidgets import QApplication

from cbscanner import __version__
from cbscanner.gui import theme_sombre

from .interface import FenetreScan


def main():
    ap = argparse.ArgumentParser(prog="sdrscan", description=f"Scanner large bande {__version__}")
    ap.add_argument("--simu", action="store_true", help="deux clés simulées, sans matériel")
    args = ap.parse_args()
    app = QApplication(sys.argv)
    app.setOrganizationName("ETDEL")
    app.setApplicationName("ScannerLarge")
    theme_sombre(app)
    fen = FenetreScan(simulation=args.simu)
    fen.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
