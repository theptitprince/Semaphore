# Sémaphore, par ETDEL — https://github.com/theptitprince/Semaphore
# Copyright (C) 2026 ETDEL · Licence GPL-3.0-or-later (voir les fichiers LICENSE et NOTICE)
"""Lancement : python -m cbscanner [--simu] [--ppm N]"""

import argparse
import sys

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from . import __version__
from .audio import ouvrir_sortie
from .channels import canaux, frequence_centrale
from .gui import Fenetre, Moteur, theme_sombre
from .sources import SourceRTL, SourceSimulee, index_cle, lister_cles


def main():
    ap = argparse.ArgumentParser(prog="cbscanner", description=f"Scanner CB {__version__}")
    ap.add_argument("--simu", action="store_true", help="trafic simulé, sans clé SDR")
    ap.add_argument("--ppm", type=int, default=0, help="correction de fréquence de la clé")
    args = ap.parse_args()

    app = QApplication(sys.argv)
    app.setOrganizationName("ETDEL")           # emplacement des réglages mémorisés (QSettings)
    app.setApplicationName("ScannerCB")
    theme_sombre(app)
    liste = canaux()
    fc = frequence_centrale(canaux("D"))   # le moteur se recentre ensuite selon les bandes cochées

    source, idx, cles = None, None, lister_cles()
    if not args.simu:
        idx = index_cle(QSettings().value("cle", ""), cles)   # la clé de la dernière fois, sinon la première
        try:
            if idx is None:
                raise RuntimeError("aucune clé n'est branchée")
            source = SourceRTL(fc, ppm=args.ppm, index=idx)
        except Exception as e:
            rep = QMessageBox.question(
                None, "Clé SDR introuvable",
                f"Impossible d'ouvrir la clé SDR :\n{e}\n\n"
                "Vérifiez qu'elle est branchée, que le pilote WinUSB est installé (Zadig), "
                "et qu'elle ne sert pas déjà à la radio FM.\n\n"
                "Lancer en mode simulation ?")
            if rep != QMessageBox.Yes:
                return 1
            idx = None
    if source is None:
        source = SourceSimulee(liste, fc)

    fen = Fenetre(Moteur(source, liste, ouvrir_sortie()), liste, idx, {i: s for i, s, _ in cles}, args.ppm)
    fen.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
