# Sémaphore, par ETDEL — https://github.com/theptitprince/Semaphore
# Copyright (C) 2026 ETDEL · Licence GPL-3.0-or-later (voir les fichiers LICENSE et NOTICE)
"""Radio FM (87,5 – 108 MHz) : cadran, aiguille, cascades et informations RDS.

    python radio_fm.py            ouvre la radio sur la dernière station écoutée
    python radio_fm.py 99.5       ouvre la radio sur 99,5 MHz
    python radio_fm.py --scan     liste les stations reçues (sans fenêtre)

Changer de station : cliquer ou glisser sur la grande cascade, le panorama ou le cadran, molette,
flèches ← → (±50 kHz), Page↑ / Page↓ (±1 MHz), boutons ◀ ▶.
Avec deux clés SDR : l'une écoute, l'autre balaye toute la bande en continu (cadre « Clés SDR »).
"""

import argparse
import sys
import threading

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, QSettings, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QApplication, QButtonGroup, QComboBox, QGridLayout, QGroupBox, QHBoxLayout,
                               QLabel, QMainWindow, QMessageBox, QProgressBar, QPushButton, QSlider,
                               QVBoxLayout, QWidget)
from scipy import signal

from cbscanner import __version__
from cbscanner.audio import ouvrir_sortie
from cbscanner.dsp import BLOC, FS, Detecteur, niveaux_relatifs
from cbscanner.gui import (BLEU, BORD, CARTE, DISCRET, FOND, TEXTE, VERT, VueSignal, afficher_mention,
                           palette_cascade, theme_sombre)
from cbscanner.rds import DecodeurRDS
from cbscanner.sources import SourceRTL, index_cle, lister_cles

FMIN, FMAX = 87.5e6, 108e6
FS1 = FS // 10        # 240 kéch/s après la première réduction, assez pour ±100 kHz de FM large
DEEMPH = 50e-6        # désaccentuation européenne
DEMI_VUE = 1.0e6      # la clé voit ±1 MHz proprement
NFFT = 2048           # grande cascade : ~1,2 kHz par point
PAS = 50e3            # pas de réglage (molette, flèches, clic, boutons ◀ ▶)
LARGEURS = {"2 MHz": 2e6, "1 MHz": 1e6, "500 kHz": 5e5, "200 kHz": 2e5}   # raccourcis de largeur
ECHELLES = {2e7: (500, 2000, 0), 2e6: (100, 500, 1), 1e6: (50, 200, 1), 5e5: (20, 100, 1),
            2e5: (10, 50, 2)}                                      # kHz : petit pas, grand pas, décimales
CENTRES_BANDE = np.arange(88.4e6, FMAX + 0.9e6, 1.8e6)   # 12 captures de ±0,9 MHz couvrent 87,5 – 108 MHz
PAS_PANO = 10e3                                          # panorama : un point tous les 10 kHz
N_PANO = int(round((FMAX - FMIN) / PAS_PANO)) + 1

AIGUILLE = QColor("#f85149")
ECHELLE_FOND = "#161b22"
LUT = palette_cascade()


# =========================================================================== réception
def rechercher(src):
    """Balaye la bande FM et liste les stations au-dessus du bruit (mode sans fenêtre)."""
    trouvees = {}
    for fc in CENTRES_BANDE:
        src.accorder(fc)
        det = Detecteur([fc], fc)
        psd = np.mean([det.spectre(src.lire()) for _ in range(3)], axis=0)
        f = fc + (np.arange(len(psd)) - len(psd) // 2) * FS / len(psd)
        bruit = np.median(psd)
        for st in np.arange(87.5e6, 108.05e6, 0.1e6):      # grille de 100 kHz
            dans = np.abs(f - st) <= 50e3
            if abs(st - fc) < 0.9e6 and dans.any():
                niv = 10 * np.log10(psd[dans].mean() / bruit)
                trouvees[round(st / 1e5)] = max(niv, trouvees.get(round(st / 1e5), -99))
    stations = sorted(((k / 10, n) for k, n in trouvees.items() if n > 10), key=lambda s: -s[1])
    # une station déborde sur ses voisines à ±100 kHz : on garde seulement les maxima locaux
    gardees = [(m, n) for m, n in stations
               if n >= trouvees.get(round(m * 10) - 1, -99) and n >= trouvees.get(round(m * 10) + 1, -99)]
    for m, n in sorted(gardees):
        print(f"  {m:6.1f} MHz   {n:5.1f} dB  " + "█" * int(n / 2))
    if not gardees:
        print("  aucune station : vérifiez l'antenne")


def segment_panorama(iq, fc, fen):
    """Niveaux d'une capture (dB au-dessus du bruit local), rangés sur la grille de 10 kHz de la bande FM."""
    f, snr = niveaux_relatifs(iq, fc, fen)
    idx = np.round((f - FMIN) / PAS_PANO).astype(int)
    ok = (idx >= 0) & (idx < N_PANO)
    return idx[ok], snr[ok]


class Balayage:
    """Parcourt la bande capture par capture ; rend une ligne de panorama complète tous les 12 sauts."""

    def __init__(self):
        self.fen = signal.windows.blackmanharris(NFFT).astype(np.float32)
        self.k, self.ligne = 0, np.zeros(N_PANO, np.float32)

    def etape(self, src):
        fc = CENTRES_BANDE[self.k]
        src.accorder(fc)
        iq = src.lire()
        idx, snr = segment_panorama(iq - iq.mean(), fc, self.fen)
        np.maximum.at(self.ligne, idx, snr)
        self.k += 1
        if self.k < len(CENTRES_BANDE):
            return None
        ligne, self.k, self.ligne = self.ligne, 0, np.zeros(N_PANO, np.float32)
        return ligne


class MoteurFM(QObject):
    """Lit la clé d'écoute, calcule la grande cascade et joue la station sous l'aiguille."""

    # lignes de la grande cascade (dB), centre de capture, niveau station (dB), station en bande de base,
    # niveau du son (0 à 1)
    mesure = Signal(object, float, float, object, float)
    rds = Signal(object)                    # infos RDS, seulement quand elles changent
    ligne_panorama = Signal(object)         # mode panorama (une seule clé) : toute la bande, son coupé
    erreur = Signal(str)

    def __init__(self, src, sortie, f_ecoute, demarrer=True):
        super().__init__()
        self.src, self.sortie = src, sortie
        self.f_ecoute = f_ecoute
        self.fc = None
        self.fen = signal.windows.blackmanharris(NFFT).astype(np.float32)
        f = (np.arange(NFFT) - NFFT // 2) * FS / NFFT
        self.vue = np.nonzero(np.abs(f) <= DEMI_VUE)[0]
        self.f_vue = f[self.vue]
        self.panorama = False                   # réglé par la fenêtre : balayer toute la bande, sans son
        self._nouvelle = None                   # autre clé choisie, branchée par le fil de traitement
        self._marche = True
        self.fil = threading.Thread(target=self._boucle, daemon=True)
        if demarrer:
            self.fil.start()

    def changer_source(self, src):
        self._nouvelle = src

    def centrer(self, f):
        """Recentre la capture quand l'aiguille approche du bord : l'échelle défile."""
        if self.fc is None or abs(f - self.fc) > 0.75e6:
            sens = 1 if self.fc is None or f > self.fc else -1
            # aiguille à 300 kHz du centre : on voit loin devant, et la raie parasite du centre ne la gêne pas
            self.fc = round((f + sens * 0.3e6) / 10e3) * 10e3
            self.src.accorder(self.fc)
        return self.fc

    def _boucle(self):
        try:
            sos1 = signal.butter(8, 100e3, fs=FS, output="sos")
            sos_audio = signal.butter(8, 15e3, fs=FS1, output="sos")
            z1 = np.zeros((sos1.shape[0], 2), complex)
            za = np.zeros((sos_audio.shape[0], 2))
            a = np.exp(-1 / (FS1 * DEEMPH))
            zd = np.zeros(1)
            phase, prec = 0.0, 1 + 0j
            self.decodeur = DecodeurRDS(FS1)
            f_prec = None
            balayage = None
            while self._marche:
                if self._nouvelle:              # changement de clé d'écoute
                    ancienne, self.src, self._nouvelle = self.src, self._nouvelle, None
                    self.fc, f_prec, balayage = None, None, None
                    try:
                        ancienne.fermer()
                    except Exception:
                        pass
                if self.panorama:               # une capture de plus du balayage de toute la bande
                    if balayage is None:
                        balayage = Balayage()
                        self.sortie.vider()
                    ligne = balayage.etape(self.src)
                    if ligne is not None:
                        self.ligne_panorama.emit(ligne)
                    continue
                if balayage is not None:        # retour à l'écoute : on se recale sur l'aiguille
                    balayage, self.fc, f_prec = None, None, None
                f = self.f_ecoute
                if f != f_prec:                   # autre station : les infos RDS repartent de zéro
                    self.decodeur.reinit()
                    f_prec = f
                fc = self.centrer(f)
                iq = self.src.lire()
                iq = iq - iq.mean()
                # grande cascade : 4 lignes par bloc de 0,1 s
                n = len(iq) // NFFT // 4 * 4
                p = np.abs(np.fft.fft(iq[:n * NFFT].reshape(n, NFFT) * self.fen, axis=1)) ** 2
                lignes = np.fft.fftshift(p, axes=1)[:, self.vue].reshape(4, n // 4, -1).mean(axis=1)
                sous_aiguille = np.abs(self.f_vue - (f - fc)) <= 75e3
                niveau = 10 * np.log10(lignes[-1][sous_aiguille].mean() / np.median(lignes[-1]))
                # démodulation de la station sous l'aiguille
                w = -2 * np.pi * (f - fc) / FS
                x = iq * np.exp(1j * (phase + w * np.arange(BLOC)))
                phase = (phase + w * BLOC) % (2 * np.pi)
                y, z1 = signal.sosfilt(sos1, x, zi=z1)
                y = y[::10]
                d = np.angle(y * np.conj(np.concatenate(([prec], y[:-1]))))
                prec = y[-1]
                infos = self.decodeur.traiter(d)  # le RDS se lit avant la désaccentuation
                if infos:
                    self.rds.emit(infos)
                d, zd = signal.lfilter([1 - a], [1, -a], d, zi=zd)
                audio, za = signal.sosfilt(sos_audio, d, zi=za)
                son = (audio[::5] * 0.6).astype(np.float32)
                self.sortie.pousser(son)
                self.mesure.emit((10 * np.log10(lignes + 1e-20)).astype(np.float32), fc, niveau, y,
                                 float(min(1.0, np.sqrt(np.mean(son ** 2)) * 4)))
        except Exception as e:                  # clé débranchée… : on le dit au lieu de figer
            self.erreur.emit(str(e))

    def arreter(self):
        self._marche = False
        if self.fil.is_alive():
            self.fil.join(timeout=2)
        for src in (self.src, self._nouvelle):
            try:
                if src:
                    src.fermer()
            except Exception:
                pass
        self.sortie.fermer()


class MoteurBalayage(QObject):
    """Deuxième clé : balaye toute la bande en continu, sans jamais couper l'écoute."""

    ligne_panorama = Signal(object)
    erreur = Signal(str)

    def __init__(self, src):
        super().__init__()
        self.src = src
        self._marche = True
        self.fil = threading.Thread(target=self._boucle, daemon=True)
        self.fil.start()

    def _boucle(self):
        try:
            balayage = Balayage()
            while self._marche:
                ligne = balayage.etape(self.src)
                if ligne is not None:
                    self.ligne_panorama.emit(ligne)
        except Exception as e:
            if self._marche:
                self.erreur.emit(str(e))

    def arreter(self):
        self._marche = False
        self.fil.join(timeout=2)
        try:
            self.src.fermer()
        except Exception:
            pass


# =========================================================================== vues
def caler(f):
    """Arrondit au pas de réglage et reste dans la bande FM."""
    return min(max(round(f / PAS) * PAS, FMIN), FMAX)


class VueBande(QWidget):
    """Grande cascade de ~2 MHz autour de l'aiguille, avec l'échelle des fréquences dessous."""

    accord = Signal(float)
    HAUTEUR = 260
    HAUT_SPECTRE = 90

    def __init__(self, f_vue):
        super().__init__()
        self.setMinimumSize(380, 280)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.CrossCursor)
        self.setToolTip("Cliquez ou glissez pour régler · molette · flèches ← → · Page↑ Page↓")
        self.f_vue = f_vue
        self.pas_point = f_vue[1] - f_vue[0]
        self.cascade = np.zeros((self.HAUTEUR, len(f_vue)), np.uint32)
        self.spectre = None
        self.ref = None
        self.fc = None
        self.f_ecoute = 98e6
        self.largeur = 2 * DEMI_VUE            # largeur affichée (boutons ou cadre du cadran)
        self._fige = None

    def _bornes(self):
        """Fréquences affichées à gauche et à droite : toute la capture, ou une fenêtre qui suit l'aiguille."""
        if self._fige:                         # pendant un glissement, l'échelle ne bouge pas sous la souris
            return self._fige
        if self.largeur >= 2 * DEMI_VUE:
            return self.fc - DEMI_VUE, self.fc + DEMI_VUE
        demi = self.largeur / 2
        c = min(max(self.f_ecoute, self.fc - DEMI_VUE + demi), self.fc + DEMI_VUE - demi)
        return c - demi, c + demi

    def ajouter(self, lignes_db, fc):
        if self.fc is not None and fc != self.fc:
            # la clé s'est recentrée : on fait glisser l'historique pour qu'il reste face à son échelle
            d = int(round((fc - self.fc) / self.pas_point))
            neuf = np.zeros_like(self.cascade)
            larg = self.cascade.shape[1]
            if 0 < d < larg:
                neuf[:, :-d] = self.cascade[:, d:]
            elif -larg < d < 0:
                neuf[:, -d:] = self.cascade[:, :d]
            self.cascade = neuf
        self.fc = fc
        bruit = np.median(lignes_db)
        self.ref = bruit if self.ref is None else 0.9 * self.ref + 0.1 * bruit
        v = np.clip((lignes_db - self.ref + 3) / 45, 0, 1)
        nouv = LUT[(v * 255).astype(int)][::-1]            # la plus récente en haut
        self.cascade = np.vstack((nouv, self.cascade[:-len(nouv)]))
        self.spectre = v[-1]
        self.update()

    def _col0(self):
        """Fréquence de la première colonne de la cascade."""
        return self.fc + self.f_vue[0]

    def _zones(self):
        zs = QRectF(0, 0, self.width(), self.HAUT_SPECTRE)                             # spectre
        ze = QRectF(0, self.height() - 28, self.width(), 28)                          # échelle
        zc = QRectF(0, zs.bottom() + 2, self.width(), ze.top() - zs.bottom() - 2)     # cascade
        return zs, zc, ze

    def _x(self, f, r):
        g, d = self._bornes()
        return r.left() + (f - g) / (d - g) * r.width()

    def _f(self, x):
        r = self._zones()[0]
        g, d = self._bornes()
        return g + (x - r.left()) / r.width() * (d - g)

    def mousePressEvent(self, e):
        if self.fc is not None and e.buttons() & Qt.LeftButton:
            self._fige = self._bornes()
            self.accord.emit(caler(self._f(e.position().x())))

    def mouseMoveEvent(self, e):
        if self._fige and e.buttons() & Qt.LeftButton:
            self.accord.emit(caler(self._f(e.position().x())))

    def mouseReleaseEvent(self, e):
        self._fige = None                      # l'échelle se recentre sur l'aiguille
        self.update()

    def wheelEvent(self, e):
        self.accord.emit(caler(self.f_ecoute + e.angleDelta().y() / 120 * PAS))

    def keyPressEvent(self, e):
        pas = {Qt.Key_Right: PAS, Qt.Key_Left: -PAS, Qt.Key_PageUp: 1e6, Qt.Key_PageDown: -1e6}.get(e.key())
        if pas:
            self.accord.emit(caler(self.f_ecoute + pas))
        else:
            super().keyPressEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(CARTE))
        if self.fc is None:
            return
        zs, zc, ze = self._zones()
        g, d = self._bornes()
        larg = self.cascade.shape[1]
        source = QRectF((g - self._col0()) / self.pas_point, 0, (d - g) / self.pas_point, self.HAUTEUR)
        p.drawImage(zc, QImage(self.cascade.data, larg, self.HAUTEUR, 4 * larg, QImage.Format_RGB32), source)
        if self.spectre is not None:
            f_abs = self._col0() + np.arange(len(self.spectre)) * self.pas_point
            dedans = (f_abs >= g) & (f_abs <= d)
            p.setPen(QPen(BLEU, 1.2))
            p.drawPolyline(QPolygonF([QPointF(self._x(fa, zs), zs.bottom() - s * zs.height())
                                      for fa, s in zip(f_abs[dedans], self.spectre[dedans])]))
        # hors de la bande FM : assombri
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 150))
        for a, b in ((g, FMIN), (FMAX, d)):
            if b > a:
                p.drawRect(QRectF(self._x(a, zs), zs.top(), self._x(b, zs) - self._x(a, zs), zc.bottom() - zs.top()))
        # échelle : graduations adaptées à la largeur affichée
        p.fillRect(ze, QColor(ECHELLE_FOND))
        f = p.font()
        f.setPointSize(9)
        p.setFont(f)
        petit, grand_pas, decimales = ECHELLES[min(ECHELLES, key=lambda L: abs(L - (d - g)))]   # en kHz
        for k in range(int(np.ceil(g / 1e3 / petit)), int(d / 1e3 / petit) + 1):
            khz = k * petit
            x = self._x(khz * 1e3, ze)
            grand = khz % grand_pas == 0
            p.setPen(QPen(QColor(TEXTE if grand else DISCRET), 1))
            p.drawLine(QPointF(x, ze.top()), QPointF(x, ze.top() + (8 if grand else 4)))
            if grand and ze.left() + 28 < x < ze.right() - 28:     # pas de chiffre coupé au bord
                p.drawText(QRectF(x - 34, ze.top() + 8, 68, 18), Qt.AlignCenter,
                           f"{khz / 1000:.{decimales}f}".replace(".", ","))
        # aiguille
        xa = self._x(self.f_ecoute, zs)
        p.setPen(QPen(AIGUILLE, 2))
        p.drawLine(QPointF(xa, zs.top()), QPointF(xa, ze.top()))
        if self.hasFocus():                    # navigation au clavier
            p.setPen(QPen(BLEU, 1, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(self.rect()).adjusted(0.5, 0.5, -1, -1))


class VuePanorama(VueBande):
    """Cascade de toute la bande FM, une ligne par balayage complet ; un clic met la station en écoute."""

    HAUTEUR = 120
    HAUT_SPECTRE = 36

    def __init__(self):
        super().__init__(np.arange(N_PANO) * PAS_PANO)
        self.setMinimumSize(560, 150)
        self.setMaximumHeight(180)
        self.setToolTip("Toute la bande FM · cliquez sur une station pour l'écouter")
        self.fc = FMIN                         # repère fixe : la première colonne est 87,5 MHz

    def _bornes(self):
        return FMIN, FMAX

    def _col0(self):
        return FMIN

    def ajouter(self, ligne_db):
        v = np.clip(ligne_db / 30, 0, 1)       # 0 à 30 dB au-dessus du bruit
        # une ligne toutes les ~2,5 s : chacune sur 3 rangs, pour que la cascade se lise vite
        self.cascade = np.vstack((np.repeat(LUT[(v * 255).astype(int)][None, :], 3, axis=0), self.cascade[:-3]))
        self.spectre = v
        self.update()


class Cadran(QWidget):
    """Toute la bande FM sur une échelle, avec l'aiguille. Le cadre bleuté montre la zone de la grande
    cascade : on étire ses bords pour en changer la largeur."""

    accord = Signal(float)
    largeur = Signal(float)                    # bords du cadre étirés : nouvelle largeur de la grande cascade

    def __init__(self):
        super().__init__()
        self.setFixedHeight(64)
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)            # change le curseur au survol des bords du cadre
        self.setToolTip("Cliquez ou glissez pour aller ailleurs sur la bande · "
                        "étirez les bords du cadre pour la largeur de la cascade")
        self.f_ecoute = 98e6
        self.bornes = None                     # zone affichée dans la grande cascade (Hz)
        self._etire = False

    def _echelle(self):
        return QRectF(self.rect()).adjusted(28, 0, -64, 0)

    def _x(self, f):
        v = self._echelle()
        return v.left() + (f - FMIN) / (FMAX - FMIN) * v.width()

    def _f(self, x):
        v = self._echelle()
        return FMIN + (x - v.left()) / v.width() * (FMAX - FMIN)

    def _sur_bord(self, x):
        return self.bornes is not None and min(abs(x - self._x(b)) for b in self.bornes) <= 6

    def _etirer(self, x):
        # la cascade est centrée sur l'aiguille : la largeur vaut deux fois l'écart souris-aiguille
        self.largeur.emit(min(max(2 * abs(self._f(x) - self.f_ecoute), 2e5), 2 * DEMI_VUE))

    def mousePressEvent(self, e):
        if e.buttons() & Qt.LeftButton:
            x = e.position().x()
            self._etire = self._sur_bord(x)
            self._etirer(x) if self._etire else self.accord.emit(caler(self._f(x)))

    def mouseMoveEvent(self, e):
        x = e.position().x()
        if not e.buttons() & Qt.LeftButton:
            self.setCursor(Qt.SizeHorCursor if self._sur_bord(x) else Qt.PointingHandCursor)
        elif self._etire:
            self._etirer(x)
        else:
            self.accord.emit(caler(self._f(x)))

    def mouseReleaseEvent(self, e):
        self._etire = False

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QColor(BORD))
        p.setBrush(QColor(CARTE))
        p.drawRoundedRect(r, 10, 10)
        if self.bornes is not None:            # zone affichée dans la grande cascade, bords étirables
            xg, xd = (self._x(b) for b in self.bornes)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(79, 195, 247, 40))
            p.drawRect(QRectF(xg, r.top() + 4, xd - xg, r.height() - 8))
            p.setPen(QPen(BLEU, 1.5))
            for x in (xg, xd):
                p.drawLine(QPointF(x, r.top() + 4), QPointF(x, r.bottom() - 4))
        f = p.font()
        f.setPointSize(10)
        p.setFont(f)
        for k in range(int(FMIN / 1e5), int(FMAX / 1e5) + 1):    # un trait tous les 100 kHz
            x = self._x(k * 1e5)
            p.setPen(QPen(QColor(TEXTE if k % 10 == 0 else DISCRET), 1))
            h = 12 if k % 10 == 0 else 7 if k % 5 == 0 else 4
            p.drawLine(QPointF(x, r.bottom() - 6 - h), QPointF(x, r.bottom() - 6))
            if k % 20 == 0:
                p.setPen(QColor(TEXTE))
                p.drawText(QRectF(x - 24, r.top() + 6, 48, 20), Qt.AlignCenter, f"{k // 10}")
        p.setPen(QColor(DISCRET))
        p.drawText(QRectF(r.right() - 44, r.top() + 6, 40, 20), Qt.AlignCenter, "MHz")
        x = self._x(self.f_ecoute)
        p.setPen(QPen(AIGUILLE, 2))
        p.drawLine(QPointF(x, r.top() + 4), QPointF(x, r.bottom() - 4))


class EncartRDS(QWidget):
    """Les informations textuelles de la station (RDS) et ses voyants : RDS, trafic, annonce, alarme."""

    VOYANTS = (("synchro", "RDS", VERT), ("tp", "Trafic", QColor("#f0a03c")),
               ("ta", "Annonce", QColor("#f85149")), ("alarme", "Alarme", QColor("#f85149")))

    def __init__(self):
        super().__init__()
        self.setFixedHeight(64)
        self.setAccessibleName("Informations de la station")
        self.vider()

    def vider(self):
        self.infos = {}
        self.setAccessibleDescription("aucune information")
        self.update()

    def maj(self, infos):
        self.infos = infos
        self.setAccessibleDescription(f"{infos.get('ps', '').strip()} — {infos.get('rt', '')}")
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        i = self.infos
        ps = i.get("ps", "").strip()
        f = p.font()
        f.setPointSize(17)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(TEXTE if ps else DISCRET))
        p.drawText(QRectF(r.left(), r.top(), 200, 34), Qt.AlignLeft | Qt.AlignVCenter, ps or "—")
        f.setPointSize(9)
        f.setBold(False)
        p.setFont(f)
        p.setPen(QColor(DISCRET))
        detail = "  ·  ".join(x for x in (i.get("pty"), f"PI {i['pi']}" if i.get("pi") else "") if x)
        p.drawText(QRectF(r.left(), r.top() + 36, 200, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   detail or ("recherche du RDS…" if not i.get("synchro") else ""))
        largeur_voyants = 4 * 70
        f.setPointSize(11)
        p.setFont(f)
        p.setPen(QColor(TEXTE))
        p.drawText(QRectF(r.left() + 216, r.top(), r.width() - 216 - largeur_voyants - 12, r.height()),
                   Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWordWrap, i.get("rt", ""))
        f.setPointSize(8)
        p.setFont(f)
        for k, (cle, nom, coul) in enumerate(self.VOYANTS):
            c = QPointF(r.right() - largeur_voyants + 35 + k * 70, r.top() + 22)
            allume = bool(i.get(cle))
            p.setPen(Qt.NoPen)
            p.setBrush(coul if allume else QColor("#3a404c"))
            p.drawEllipse(c, 6, 6)
            p.setPen(QColor(TEXTE if allume else DISCRET))
            p.drawText(QRectF(c.x() - 35, c.y() + 10, 70, 16), Qt.AlignCenter, nom)


# =========================================================================== fenêtre
class RadioFM(QMainWindow):
    def __init__(self, moteur, f0, idx_ecoute=0, series=None):
        super().__init__()
        self.moteur = moteur
        self.idx_ecoute = idx_ecoute
        self.series = dict(series or {})       # index → n° de série, relevés avant d'ouvrir les clés
        self.balayage, self.idx_balayage = None, None
        self.setWindowTitle(f"Radio FM {__version__}")
        afficher_mention(self)
        s = QSettings()

        # ---- bandeau du haut : fréquence, niveaux, volume
        self.lbl_freq = QLabel()
        self.lbl_freq.setStyleSheet("font-size: 34px; font-weight: 600;")
        self.lbl_freq.setAccessibleName("Fréquence écoutée")
        self.niv_signal, self.niv_son = QProgressBar(), QProgressBar()
        for barre, maxi, fmt, aide in ((self.niv_signal, 40, "Signal %v dB", "Force de la station au-dessus du bruit"),
                                       (self.niv_son, 100, "Son %v %", "Niveau du son")):
            barre.setRange(0, maxi)
            barre.setFormat(fmt)
            barre.setFixedWidth(170)
            barre.setToolTip(aide)
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(150)
        self.volume.setAccessibleName("Volume")
        self.volume.valueChanged.connect(lambda v: setattr(moteur.sortie, "volume", v / 100))
        self.volume.setValue(s.value("volume", 50, type=int))
        moteur.sortie.volume = self.volume.value() / 100
        haut = QHBoxLayout()
        haut.addWidget(self.lbl_freq)
        haut.addStretch()
        niveaux = QVBoxLayout()
        niveaux.addWidget(self.niv_signal)
        niveaux.addWidget(self.niv_son)
        haut.addLayout(niveaux)
        haut.addSpacing(16)
        haut.addWidget(QLabel("Volume"))
        haut.addWidget(self.volume)

        # ---- cascades
        self.vue = VueBande(moteur.f_vue)
        self.vue.largeur = min(max(s.value("largeur", 2e6, type=float), 2e5), 2 * DEMI_VUE)
        # deuxième cascade : la station sous l'aiguille, en détail (±100 kHz, ~230 Hz par point)
        self.zoom = VueSignal(fs=FS1, largeur_khz=100, pas=4800, graduations=(-75, -25, 25, 75),
                              bords=(-75, 75), blu=False)
        self.zoom.setToolTip("La station sous l'aiguille, en détail. Pointillés : excursion maximale (±75 kHz)")
        self.pano = VuePanorama()
        self.boite_pano = self._boite("Toute la bande FM", self.pano)
        self.boite_pano.hide()
        self.cadran = Cadran()
        self.encart = EncartRDS()
        milieu = QHBoxLayout()
        milieu.addWidget(self._boite("Bande", self.vue), 3)
        milieu.addWidget(self._boite("Station ±100 kHz", self.zoom), 2)

        # ---- commandes
        boutons_larg = QHBoxLayout()
        self.groupe_larg = QButtonGroup(self)
        for nom, L in LARGEURS.items():
            b = QPushButton(nom)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, L=L: self.choisir_largeur(L))
            self.groupe_larg.addButton(b)
            boutons_larg.addWidget(b)

        self.btn_pano = QPushButton("Panorama")
        self.btn_pano.setCheckable(True)
        self.btn_pano.setToolTip("Balaye toute la bande avec la clé d'écoute : le son est coupé pendant ce temps")
        self.btn_pano.toggled.connect(self.basculer_panorama)
        self.lbl_balayage = QLabel()
        self.lbl_balayage.setWordWrap(True)
        self.lbl_balayage.setStyleSheet(f"color: {DISCRET};")
        ligne_bal = QHBoxLayout()
        ligne_bal.addWidget(self.btn_pano)
        ligne_bal.addWidget(self.lbl_balayage, 1)

        accord = QHBoxLayout()
        for texte, pas, aide in (("− 50 kHz", -PAS, "Descendre de 50 kHz"), ("+ 50 kHz", PAS, "Monter de 50 kHz")):
            b = QPushButton(texte)
            b.setToolTip(aide)
            b.setAccessibleName(aide)
            b.setAutoRepeat(True)              # maintenu enfoncé : la fréquence défile
            b.clicked.connect(lambda _=False, pas=pas: self.regler(self.vue.f_ecoute + pas))
            accord.addWidget(b)

        self.cmb_ecoute, self.cmb_balayage = QComboBox(), QComboBox()
        self.cmb_ecoute.setAccessibleName("Clé pour l'écoute")
        self.cmb_balayage.setAccessibleName("Clé pour le balayage")
        self.cmb_ecoute.activated.connect(self.choisir_cle_ecoute)
        self.cmb_balayage.activated.connect(self.choisir_cle_balayage)
        btn_relire = QPushButton("Relire")
        btn_relire.setToolTip("Relire la liste des clés branchées (après en avoir branché une)")
        btn_relire.clicked.connect(self.remplir_cles)
        grille = QGridLayout()
        grille.addWidget(QLabel("Écoute"), 0, 0)
        grille.addWidget(self.cmb_ecoute, 0, 1)
        grille.addWidget(QLabel("Balayage"), 1, 0)
        grille.addWidget(self.cmb_balayage, 1, 1)
        grille.addWidget(btn_relire, 0, 2, 2, 1)

        commandes = QHBoxLayout()
        for titre, contenu, etire in (("Largeur de la cascade", boutons_larg, 2), ("Toute la bande", ligne_bal, 3),
                                      ("Accord", accord, 1), ("Clés SDR", grille, 3)):
            commandes.addWidget(self._boite(titre, contenu), etire)

        v = QVBoxLayout()
        v.addLayout(haut)
        v.addLayout(milieu, 1)
        v.addWidget(self.boite_pano)
        v.addWidget(self.cadran)
        v.addWidget(self._boite("Infos de la station (RDS)", self.encart))
        v.addLayout(commandes)
        centre = QWidget()
        centre.setLayout(v)
        self.setCentralWidget(centre)
        self.resize(1200, 880)

        self.vue.accord.connect(self.regler)
        self.pano.accord.connect(self.ecouter_depuis_panorama)
        self.cadran.accord.connect(self.regler)
        self.cadran.largeur.connect(self.choisir_largeur)
        moteur.mesure.connect(self.maj)
        moteur.rds.connect(self.encart.maj)
        moteur.ligne_panorama.connect(self.pano.ajouter)
        moteur.erreur.connect(self.panne)
        self.regler(f0)
        self.choisir_largeur(self.vue.largeur)
        self.remplir_cles()
        serie_b = s.value("cle_balayage", "")
        idx_b = next((i for i, se in self.series.items() if se and se == serie_b and i != idx_ecoute), None)
        if idx_b is not None:
            self.demarrer_balayage(idx_b)
        self._maj_balayage()
        self.vue.setFocus()

    @staticmethod
    def _boite(titre, contenu):
        boite = QGroupBox(titre)
        lay = QVBoxLayout(boite)
        lay.addWidget(contenu) if isinstance(contenu, QWidget) else lay.addLayout(contenu)
        return boite

    # ---- accord
    def regler(self, f):
        f = caler(f)
        if f != self.vue.f_ecoute:
            self.zoom.vider()                  # nouvelle station : cascade de détail et RDS repartent de zéro
            self.encart.vider()
        self.moteur.f_ecoute = self.vue.f_ecoute = self.cadran.f_ecoute = self.pano.f_ecoute = f
        self.lbl_freq.setText(f"{f / 1e6:.2f} MHz".replace(".", ","))
        self.vue.update()
        self.pano.update()
        self._maj_cadre()
        self.cadran.update()

    def ecouter_depuis_panorama(self, f):
        self.regler(f)
        self.btn_pano.setChecked(False)        # en mode panorama (une clé), on repasse en écoute

    def choisir_largeur(self, L):
        self.vue.largeur = L
        # bouton enfoncé seulement si la largeur est l'un des quatre raccourcis ; sinon aucun
        self.groupe_larg.setExclusive(False)
        for b in self.groupe_larg.buttons():
            b.setChecked(abs(LARGEURS[b.text()] - L) < 1)
        self.groupe_larg.setExclusive(True)
        self.vue.update()
        self._maj_cadre()

    def _maj_cadre(self):
        """Le cadre du cadran montre exactement ce qu'affiche la grande cascade."""
        bornes = self.vue._bornes() if self.vue.fc is not None and not self.btn_pano.isChecked() else None
        if bornes != self.cadran.bornes:
            self.cadran.bornes = bornes
            self.cadran.update()

    def maj(self, lignes, fc, niveau, y, son):
        self.vue.ajouter(lignes, fc)
        self.zoom.ajouter(y)
        self._maj_cadre()
        self.niv_signal.setValue(int(np.clip(niveau, 0, 40)))
        self.niv_son.setValue(int(son * 100))

    # ---- balayage de toute la bande
    def basculer_panorama(self, actif):
        self.moteur.panorama = actif
        if actif:
            self.encart.vider()
            self.niv_signal.setValue(0)
            self.niv_son.setValue(0)
        self._maj_balayage()
        self._maj_cadre()

    def _maj_balayage(self):
        deux_cles = self.balayage is not None
        self.btn_pano.setEnabled(not deux_cles)
        self.boite_pano.setVisible(deux_cles or self.btn_pano.isChecked())
        self.lbl_balayage.setText(
            "La 2ᵉ clé balaye toute la bande en continu, sans couper le son." if deux_cles else
            "Son coupé pendant le balayage. Cliquez sur une station pour l'écouter."
            if self.btn_pano.isChecked() else
            "Une seule clé : le panorama coupe le son. Avec une 2ᵉ clé, il tourne en continu.")

    def demarrer_balayage(self, idx):
        try:
            src = SourceRTL(CENTRES_BANDE[0], index=idx)
        except Exception as e:
            QMessageBox.warning(self, "Clé de balayage", f"Impossible d'ouvrir cette clé :\n{e}")
            return False
        self.btn_pano.setChecked(False)
        self.balayage, self.idx_balayage = MoteurBalayage(src), idx
        self.balayage.ligne_panorama.connect(self.pano.ajouter)
        self.balayage.erreur.connect(self._panne_balayage)
        self._maj_balayage()
        return True

    def arreter_balayage(self):
        if self.balayage:
            self.balayage.arreter()
        self.balayage, self.idx_balayage = None, None
        self._maj_balayage()

    def _panne_balayage(self, message):
        self.arreter_balayage()
        self.remplir_cles()
        QMessageBox.warning(self, "Balayage arrêté", f"{message}\n\nLa clé de balayage ne répond plus.")

    # ---- choix des clés
    def remplir_cles(self):
        cles = lister_cles()                    # nos clés ouvertes y paraissent « occupées » : série déjà connue
        for i, serie, _ in cles:
            if serie:
                self.series[i] = serie
        branchees = sorted({i for i, _, _ in cles} | {self.idx_ecoute} - {None})

        def nom(i):
            role = " (écoute)" if i == self.idx_ecoute else " (balayage)" if i == self.idx_balayage else ""
            return f"Clé {i + 1} — n° {self.series.get(i, '?')}{role}"

        for cmb, aucune, actuel in ((self.cmb_ecoute, False, self.idx_ecoute),
                                    (self.cmb_balayage, True, self.idx_balayage)):
            cmb.clear()
            if aucune:
                cmb.addItem("Aucune", None)
            for i in branchees:
                cmb.addItem(nom(i), i)
            cmb.setCurrentIndex(max(0, cmb.findData(actuel)))

    def choisir_cle_ecoute(self, _):
        i = self.cmb_ecoute.currentData()
        if i is None or i == self.idx_ecoute:
            return
        if i == self.idx_balayage:              # la clé de balayage passe à l'écoute
            self.arreter_balayage()
        try:
            src = SourceRTL(self.moteur.f_ecoute, index=i)
        except Exception as e:
            QMessageBox.warning(self, "Clé d'écoute", f"Impossible d'ouvrir cette clé :\n{e}\n\n"
                                "Elle sert peut-être déjà au scanner CB.")
        else:
            self.moteur.changer_source(src)
            self.idx_ecoute = i
        self.remplir_cles()

    def choisir_cle_balayage(self, _):
        i = self.cmb_balayage.currentData()
        if i == self.idx_balayage:
            return
        self.arreter_balayage()
        if i is not None:
            if i == self.idx_ecoute:
                QMessageBox.information(self, "Clé de balayage",
                                        "Cette clé sert déjà à l'écoute : choisissez-en une autre.")
            else:
                self.demarrer_balayage(i)
        self.remplir_cles()

    # ---- fin
    def panne(self, message):
        self.setWindowTitle(f"Radio FM {__version__} — ARRÊTÉE")
        QMessageBox.critical(self, "Réception arrêtée", f"{message}\n\nRebranchez la clé puis relancez le programme.")

    def closeEvent(self, e):
        s = QSettings()
        s.setValue("frequence", self.moteur.f_ecoute / 1e6)
        s.setValue("volume", self.volume.value())
        s.setValue("largeur", self.vue.largeur)
        s.setValue("cle_ecoute", self.series.get(self.idx_ecoute, ""))
        s.setValue("cle_balayage", self.series.get(self.idx_balayage, "") if self.idx_balayage is not None else "")
        self.arreter_balayage()
        self.moteur.arreter()
        super().closeEvent(e)


def theme(app):
    """Le thème sombre du scanner CB, plus des boutons enfoncés bien visibles."""
    theme_sombre(app)
    app.setStyleSheet(app.styleSheet() +
                      f"QPushButton {{ background: {CARTE}; border: 1px solid {BORD}; border-radius: 6px;"
                      f" padding: 5px 12px; }}"
                      f"QPushButton:hover {{ border-color: {BLEU.name()}; }}"
                      f"QPushButton:checked {{ background: #1f6feb; border-color: #1f6feb; color: white; }}"
                      f"QPushButton:disabled {{ color: {DISCRET}; }}"
                      f"QProgressBar {{ background: {CARTE}; border: 1px solid {BORD}; border-radius: 4px;"
                      f" text-align: center; height: 16px; }}"
                      f"QProgressBar::chunk {{ background: #1f6feb; border-radius: 3px; }}"
                      f"QMainWindow {{ background: {FOND}; }}")


# =========================================================================== lancement
def main():
    ap = argparse.ArgumentParser(description="Radio FM pour la clé SDR")
    ap.add_argument("mhz", type=float, nargs="?", help="fréquence de départ en MHz, ex. 99.5")
    ap.add_argument("--scan", action="store_true", help="liste les stations reçues, sans fenêtre")
    args = ap.parse_args()
    if args.mhz is not None and not FMIN / 1e6 <= args.mhz <= FMAX / 1e6:
        ap.error("la bande FM va de 87,5 à 108 MHz")
    occupee = ("\nUne clé ne sert qu'à une application à la fois : fermez le scanner CB s'il l'utilise, "
               "ou choisissez une autre clé.")

    if args.scan:
        try:
            src = SourceRTL(98e6)
        except Exception as e:
            raise SystemExit(f"Impossible d'ouvrir la clé : {e}{occupee}")
        try:
            print("Recherche des stations FM…")
            rechercher(src)
        finally:
            src.fermer()
        return 0

    app = QApplication(sys.argv)
    app.setOrganizationName("ETDEL")
    app.setApplicationName("RadioFM")
    theme(app)
    s = QSettings()
    f0 = (args.mhz or s.value("frequence", 98.0, type=float)) * 1e6
    cles = lister_cles()
    idx = index_cle(s.value("cle_ecoute", ""), cles)
    if idx is None:
        QMessageBox.critical(None, "Clé SDR introuvable", "Aucune clé SDR n'est branchée.")
        return 1
    try:
        src = SourceRTL(f0, index=idx)
    except Exception as e:
        QMessageBox.critical(None, "Clé SDR indisponible", f"Impossible d'ouvrir la clé : {e}{occupee}")
        return 1
    fen = RadioFM(MoteurFM(src, ouvrir_sortie(), f0), f0, idx, {i: se for i, se, _ in cles})
    fen.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
