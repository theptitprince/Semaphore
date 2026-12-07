# Sémaphore, par ETDEL — https://github.com/theptitprince/Semaphore
# Copyright (C) 2026 ETDEL · Licence GPL-3.0-or-later (voir les fichiers LICENSE et NOTICE)
"""Interface : grille de canaux avec voyants, clic pour écouter, fenêtre du signal."""

import threading
import time

import numpy as np
from scipy import signal
from PySide6.QtCore import QObject, QPointF, QRectF, QSettings, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPalette, QPen, QPolygonF, QRadialGradient
from PySide6.QtWidgets import (QAbstractButton, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout,
                               QGridLayout, QGroupBox, QHBoxLayout, QLabel, QMainWindow,
                               QMessageBox, QPushButton,
                               QScrollArea, QSlider, QVBoxLayout, QWidget)

from . import MENTION, __version__
from .channels import BANDES, DECALAGE_KHZ, canaux, decouper, frequence_centrale
from .dsp import FS_AUDIO, Demodulateur, Detecteur, niveaux_relatifs
from .sources import SourceRTL, lister_cles

FOND, CARTE, BORD, TEXTE, DISCRET = "#12161e", "#1c222d", "#2a3240", "#e6edf3", "#7d8590"
VERT, BLEU = QColor("#39d353"), QColor("#4fc3f7")
# Inf en bleus, sup en orange/rouge : plus c'est foncé/chaud, plus on s'éloigne de la bande D.
COULEUR_BANDE = {"A": "#3b6fd4", "B": "#4f8ff7", "C": "#79c0ff", "D": "#8b949e",
                 "E": "#f0a03c", "F": "#f0614b"}
SEJOUR = 5          # blocs de 0,1 s passés sur une capture avant de passer à la suivante
# panorama : toute la bande CB (A1 à F40) en deux moitiés, chacune bien au centre de sa capture
PANO_MIN, PANO_MAX, PANO_PAS = 25.6e6, 28.32e6, 1e3
N_PANO = int(round((PANO_MAX - PANO_MIN) / PANO_PAS)) + 1
_MILIEU = (PANO_MIN + PANO_MAX) / 2
MOITIES = [(round((a + b) / 2 / 10e3) * 10e3, a, b) for a, b in ((PANO_MIN, _MILIEU), (_MILIEU, PANO_MAX))]
FEN_PANO = signal.windows.blackmanharris(4096).astype(np.float32)


class Poste:
    """Ce que chaque clé suit pour elle-même : sa fréquence centrale et son démodulateur."""

    def __init__(self):
        self.fc, self.blocs_ici, self.sel_courant, self.dem = None, 0, None, Demodulateur()


class Moteur(QObject):
    """Boucle de traitement dans un fil à part : lit la source, détecte, démodule.

    Si les bandes cochées ne tiennent pas dans une seule capture, la clé alterne entre
    plusieurs fréquences centrales ; pendant une écoute, elle reste sur celle du canal écouté.
    Avec une deuxième clé, chacune garde sa capture en permanence (un fil par clé).
    """

    # niveaux dB, actifs, surveillés à l'instant, mode reconnu, signal du canal écouté
    mesure = Signal(object, object, object, object, object)
    erreur = Signal(str)
    erreur2 = Signal(str)                        # la deuxième clé ne répond plus
    ligne_pano = Signal(object)                  # panorama : toute la bande CB, dB au-dessus du bruit, pas 1 kHz

    def __init__(self, source, canaux, audio, demarrer=True):
        super().__init__()
        self.source, self.canaux, self.audio = source, canaux, audio
        n = len(canaux)
        self.niv, self.actif, self.vu = np.zeros(n), np.zeros(n, bool), np.full(n, -1e9)
        self.seuil_db = 8.0
        self.sel = None          # index du canal écouté
        self.mode = "Auto"
        self.mode_auto = None    # modulation reconnue sur le canal écouté
        self.squelch = True
        self.clarif = 0.0
        self.gain = None         # réglage de gain en attente, appliqué dans le fil
        self.fenetres = []       # [(fc, index des canaux, Detecteur)]
        self._config = None
        self._nouvelle = None                    # autre clé choisie, branchée par le fil de traitement
        self._k = 0
        self.poste = Poste()
        self.source2, self.poste2, self.fil2, self._marche2 = None, Poste(), None, False
        self.panorama = False                    # réglé par la fenêtre : balayer toute la bande, sans son
        self._en_pano, self._kp = False, 0
        self.pano = np.zeros(N_PANO, np.float32)
        self._marche = True
        self.fil = threading.Thread(target=self._boucle, daemon=True)
        if demarrer:
            self.fil.start()

    def definir_source2(self, source, demarrer=True):
        """Deuxième clé (ou None). Elle prend la 2ᵉ capture quand les bandes cochées en demandent deux."""
        self._marche2 = False
        if self.fil2:
            self.fil2.join(timeout=2)
        if self.source2:
            try:
                self.source2.fermer()
            except Exception:
                pass
        self.source2, self.poste2, self.fil2 = source, Poste(), None
        if source is not None and demarrer:
            self._marche2 = True
            self.fil2 = threading.Thread(target=self._boucle2, daemon=True)
            self.fil2.start()

    def _boucle2(self):
        try:
            while self._marche2:
                fenetres = self.fenetres
                if self.panorama:
                    self._traiter_pano(self.source2, 1, self.poste2)
                elif len(fenetres) == 2:
                    self._traiter(self.source2, fenetres, 1, self.poste2)
                else:                            # une seule capture suffit : la 2ᵉ clé attend
                    time.sleep(0.1)
        except Exception as e:
            if self._marche2:
                self.erreur2.emit(str(e))

    def configurer(self, indices):
        """Canaux à surveiller (appliqué par le fil de traitement)."""
        self._config = list(indices)

    def _appliquer_config(self):
        idx, self._config = self._config, None
        numero = {c: i for i, c in enumerate(self.canaux)}
        self.fenetres = [(fc, np.array([numero[c] for c in g]), Detecteur([c.freq_hz for c in g], fc))
                         for fc, g in decouper([self.canaux[i] for i in idx])] if idx else []
        self.niv[:], self.actif[:], self.vu[:] = 0, False, -1e9
        self._k = 0
        for p in (self.poste, self.poste2):
            p.blocs_ici, p.sel_courant = 0, None

    def _boucle(self):
        try:
            while self._marche:
                self.etape()
        except Exception as e:                 # clé débranchée, librtlsdr en panne… : on le dit
            self.erreur.emit(str(e))

    def changer_source(self, source):
        self._nouvelle = source

    def etape(self):
        if self._nouvelle:                       # changement de clé
            ancienne, self.source, self._nouvelle = self.source, self._nouvelle, None
            self.poste.fc, self.poste.sel_courant = None, None
            try:
                ancienne.fermer()
            except Exception:
                pass
        if self._config is not None:
            self._appliquer_config()
        if self.gain is not None:
            for src in (self.source, self.source2):
                if src:
                    src.regler_gain(self.gain)
            self.gain = None
        if self.panorama:                        # toute la bande, sans détection ni son
            if not self._en_pano:
                self._en_pano = True
                self.actif[:] = False
                self.audio.vider()
            if self.source2 is not None:
                k = 0                            # la 2ᵉ clé balaye l'autre moitié dans son propre fil
            else:
                k, self._kp = self._kp, (self._kp + 1) % len(MOITIES)
            self._traiter_pano(self.source, k, self.poste)
            return
        self._en_pano = False
        fenetres = self.fenetres
        if not fenetres:
            time.sleep(0.1)
            self.mesure.emit(self.niv.copy(), self.actif.copy(), self.vu > 0, None, None)
            return

        if self.source2 is not None and len(fenetres) == 2:
            k = 0                                # la 2ᵉ clé tient la 2ᵉ capture dans son propre fil
        else:
            k_sel = next((k for k, f in enumerate(fenetres) if self.sel in f[1]), None)
            if k_sel is not None:
                self._k = k_sel
            elif len(fenetres) > 1 and self.poste.blocs_ici >= SEJOUR:
                self._k = (self._k + 1) % len(fenetres)
            k = self._k % len(fenetres)
        self._traiter(self.source, fenetres, k, self.poste)

    def _traiter_pano(self, source, k, poste):
        """Lit une moitié de la bande CB et met à jour sa part de la ligne de panorama."""
        fc, a, b = MOITIES[k]
        if fc != poste.fc:
            source.accorder(fc)
            poste.fc, poste.blocs_ici, poste.sel_courant = fc, 0, None
        iq = source.lire()
        f, snr = niveaux_relatifs(iq - iq.mean(), fc, FEN_PANO, demi=0.75e6)
        garde = (f >= a) & (f < b)
        idx = np.round((f[garde] - PANO_MIN) / PANO_PAS).astype(int)
        part = np.full(N_PANO, -np.inf, np.float32)
        np.maximum.at(part, idx, snr[garde])
        lo, hi = idx.min(), idx.max() + 1
        self.pano[lo:hi] = np.where(np.isinf(part[lo:hi]), 0, part[lo:hi])
        if k == 0:                               # une ligne par tour (la moitié haute est la plus récente lue)
            self.ligne_pano.emit(self.pano.copy())
        t = time.monotonic()
        self.mesure.emit(self.niv.copy(), self.actif.copy(), (t - self.vu) < 2.0, None, None)

    def _traiter(self, source, fenetres, k, poste):
        """Lit un bloc de la capture k avec cette clé : voyants, et son si le canal écouté y est."""
        fc, ii, det = fenetres[k]
        if fc != poste.fc:
            source.accorder(fc)
            poste.fc, poste.blocs_ici, poste.sel_courant = fc, 0, None
        iq = source.lire()
        iq = iq - iq.mean()                       # efface la raie centrale de la clé
        poste.blocs_ici += 1
        t = time.monotonic()
        det.seuil_db = self.seuil_db
        self.niv[ii], self.actif[ii] = det.analyser(iq, t)
        self.vu[ii] = t
        surveille = (t - self.vu) < 2.0

        sel, y2 = self.sel, None
        if sel is not None and sel in ii:
            decalage = self.canaux[sel].freq_hz - fc + self.clarif
            if sel != poste.sel_courant:
                poste.dem.reinit(decalage)
                self.audio.vider()
                poste.sel_courant = sel
            poste.dem.decalage = decalage
            y2 = poste.dem.canaliser(iq).copy()
            self.mode_auto = poste.dem.mode_auto
            mode = (self.mode_auto or "AM") if self.mode == "Auto" else self.mode
            son = poste.dem.demoduler(mode)
            if self.squelch and not self.actif[sel]:
                son[:] = 0
            self.audio.pousser(son)
        else:
            poste.sel_courant = None
            if sel is None:
                self.mode_auto = None
        self.mesure.emit(self.niv.copy(), self.actif.copy(), surveille, self.mode_auto, y2)

    def arreter(self):
        self._marche = False
        self.definir_source2(None)
        if self.fil.is_alive():
            self.fil.join(timeout=2)
        try:
            self.source.fermer()
        except Exception:                      # clé déjà débranchée : rien à fermer
            pass
        self.audio.fermer()


class BoutonCanal(QAbstractButton):
    def __init__(self, canal):
        super().__init__()
        self.canal = canal
        self.couleur = QColor(COULEUR_BANDE[canal.bande])
        self.niveau = 0.0
        self.actif = False
        self.surveille = True
        self.setCheckable(True)
        self.setFixedSize(76, 58)
        self.setCursor(Qt.PointingHandCursor)
        groupe = f" ({canal.groupe})" if canal.groupe else ""
        self.setToolTip(f"Canal {canal.numero}, bande {canal.bande}{groupe} — {canal.freq_mhz} MHz")
        self.setAccessibleName(f"Canal {canal.nom}")

    def maj(self, niveau, actif, surveille):
        if (actif, surveille) != (self.actif, self.surveille) or abs(niveau - self.niveau) > 1:
            self.niveau, self.actif, self.surveille = niveau, actif, surveille
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.surveille:
            p.setOpacity(0.35)                 # canal hors de la capture en cours (pendant une écoute)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(BLEU if self.isChecked() else QColor(BORD))
        p.setBrush(QColor("#233044") if self.isChecked() else QColor(CARTE))
        p.drawRoundedRect(r, 8, 8)
        if self.canal.groupe:                  # liseré de couleur inf / sup
            p.setPen(Qt.NoPen)
            p.setBrush(self.couleur)
            p.drawRoundedRect(QRectF(r.left() + 2, r.top() + 8, 3, r.height() - 16), 1.5, 1.5)
        # voyant
        c = r.topRight() + QPointF(-16, 10)
        if self.actif:
            g = QRadialGradient(c, 9)
            g.setColorAt(0, VERT.lighter(150))
            g.setColorAt(0.5, VERT)
            g.setColorAt(1, QColor(57, 211, 83, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(g)
            p.drawEllipse(c, 9, 9)
        p.setPen(Qt.NoPen)
        p.setBrush(VERT if self.actif else QColor("#3a404c"))
        p.drawEllipse(c, 4.5, 4.5)
        # textes
        f = p.font()
        f.setPointSize(13)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(TEXTE))
        p.drawText(r.adjusted(9, 4, 0, -18), Qt.AlignLeft | Qt.AlignVCenter, str(self.canal.numero))
        f.setPointSize(7)
        p.setFont(f)
        if self.canal.groupe:
            p.setPen(self.couleur)
            p.drawText(r.adjusted(0, 0, -7, -9), Qt.AlignRight | Qt.AlignBottom,
                       f"{self.canal.bande} {self.canal.groupe.upper()}")
        f.setBold(False)
        p.setFont(f)
        p.setPen(QColor(DISCRET))
        p.drawText(r.adjusted(9, 0, 0, -9), Qt.AlignLeft | Qt.AlignBottom, self.canal.freq_mhz)
        # barre de niveau
        largeur = (r.width() - 18) * min(max(self.niveau, 0) / 40, 1)
        p.setBrush(VERT if self.actif else QColor("#4a5260"))
        p.drawRoundedRect(QRectF(r.left() + 9, r.bottom() - 6, largeur, 3), 1.5, 1.5)
        if self.hasFocus():                    # navigation au clavier (Tab, puis Espace pour écouter)
            p.setOpacity(1)
            p.setPen(QPen(BLEU, 1.5, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(3, 3, -3, -3), 6, 6)


def palette_cascade(rouge=(0, 0, 0, 250, 255), vert=(0, 60, 200, 220, 60), bleu=(20, 160, 220, 0, 30)):
    """256 couleurs ARGB du plus faible au plus fort (par défaut noir-bleu → jaune-rouge)."""
    x = np.linspace(0, 1, 256)
    paliers = [0, 0.35, 0.6, 0.8, 1]
    r, g, b = (np.interp(x, paliers, c).astype(np.uint32) for c in (rouge, vert, bleu))
    return (0xFF000000 | (r << 16) | (g << 8) | b).astype(np.uint32)


class FenetreSignal(QWidget):
    """Fenêtre d'écoute : réglages (remplis par la fenêtre principale) au-dessus du signal."""

    def __init__(self, **reglages_vue):
        super().__init__(None, Qt.Window)
        self.vue = VueSignal(**reglages_vue)
        self.barre = QHBoxLayout()
        v = QVBoxLayout(self)
        v.addLayout(self.barre)
        v.addWidget(self.vue, 1)
        self.resize(680, 540)
        self.vider("")

    def vider(self, titre):
        self.setWindowTitle(f"Signal — {titre}" if titre else "Signal")
        self.vue.vider()

    def ajouter(self, y2):
        self.vue.ajouter(y2)


class VueSignal(QWidget):
    """Spectre et cascade (waterfall) du signal écouté.

    Réglée par défaut pour un canal CB (±7,5 kHz) ; la radio FM l'élargit à ±100 kHz.
    """

    NFFT, HAUTEUR, PLAGE_DB = 1024, 300, 50

    def __init__(self, fs=FS_AUDIO, largeur_khz=7.5, pas=1200,
                 graduations=(-5, -2.5, 0, 2.5, 5), bords=(-5, 5), blu=True, couleurs=None, lut=None):
        super().__init__()
        self.setMinimumSize(320, 300)
        self.largeur, self.pas, self.graduations, self.bords, self.blu = largeur_khz, pas, graduations, bords, blu
        self.c = {"fond": FOND, "cadre": CARTE, "bord": BORD, "trait": BLEU.name(), "repere": DISCRET,
                  "centre": "#ffffff", **(couleurs or {})}
        f = (np.arange(self.NFFT) - self.NFFT // 2) * fs / self.NFFT
        self.bins = np.nonzero(np.abs(f) <= largeur_khz * 1e3)[0]
        self.fen = np.hanning(self.NFFT)
        self.lut = palette_cascade() if lut is None else lut
        self.vider()

    def vider(self):
        self.cascade = np.zeros((self.HAUTEUR, len(self.bins)), np.uint32)
        self.spectre = None
        self.ref = None
        self.update()

    def ajouter(self, y2):
        lignes = np.array([
            10 * np.log10(np.abs(np.fft.fftshift(np.fft.fft(y2[i:i + self.NFFT] * self.fen)))[self.bins] ** 2
                          + 1e-20)
            for i in range(0, len(y2) - self.NFFT + 1, self.pas)])
        bruit = np.median(lignes)
        self.ref = bruit if self.ref is None else 0.9 * self.ref + 0.1 * bruit
        v = np.clip((lignes - self.ref + 5) / self.PLAGE_DB, 0, 1)
        nouv = self.lut[(v * 255).astype(int)][::-1]          # la plus récente en haut
        self.cascade = np.vstack((nouv, self.cascade[:-len(nouv)]))
        self.spectre = v[-1]
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        c = self.c
        p.fillRect(self.rect(), QColor(c["fond"]))
        p.setRenderHint(QPainter.Antialiasing)
        m = 12
        zs = QRectF(m, m, self.width() - 2 * m, 110)                               # spectre
        zc = QRectF(m, zs.bottom() + 6, zs.width(), self.height() - zs.bottom() - 6 - m - 18)  # cascade
        p.setPen(QColor(c["bord"]))
        p.setBrush(QColor(c["cadre"]))
        p.drawRect(zs)
        img = QImage(self.cascade.data, self.cascade.shape[1], self.HAUTEUR,
                     4 * self.cascade.shape[1], QImage.Format_RGB32)
        p.drawImage(zc, img)

        def x_de(khz):
            return zs.left() + (khz + self.largeur) / (2 * self.largeur) * zs.width()

        if self.spectre is not None:
            n = len(self.spectre)
            poly = QPolygonF([QPointF(zs.left() + i * zs.width() / (n - 1),
                                      zs.bottom() - s * zs.height()) for i, s in enumerate(self.spectre)])
            p.setPen(QPen(QColor(c["trait"]), 1.4))
            p.drawPolyline(poly)
        # repères : fréquence écoutée au centre, bords du canal, côtés LSB / USB
        f = p.font()
        f.setPointSize(8)
        p.setFont(f)
        for khz in self.bords:
            p.setPen(QPen(QColor(c["repere"]), 1, Qt.DotLine))
            p.drawLine(QPointF(x_de(khz), zs.top()), QPointF(x_de(khz), zc.bottom()))
        p.setPen(QPen(QColor(c["centre"]), 1, Qt.DashLine))
        p.drawLine(QPointF(x_de(0), zs.top()), QPointF(x_de(0), zc.bottom()))
        p.setPen(QColor(c["repere"]))
        if self.blu:
            p.drawText(QRectF(x_de(-3.5), zs.top() + 4, 60, 16), Qt.AlignCenter, "◄ LSB")
            p.drawText(QRectF(x_de(3.5) - 60, zs.top() + 4, 60, 16), Qt.AlignCenter, "USB ►")
        for khz in self.graduations:
            p.drawText(QRectF(x_de(khz) - 30, zc.bottom() + 2, 60, 16), Qt.AlignCenter,
                       f"{khz:+g} kHz" if khz else "0")


class VuePanoramaCB(QWidget):
    """Cascade de toute la bande CB (A à F), sans aucun filtre de détection : on voit tout ce qui passe,
    y compris hors des canaux. Un clic écoute le canal le plus proche."""

    clic = Signal(float)
    HAUTEUR = 300

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(260)
        self.setCursor(Qt.CrossCursor)
        self.setToolTip("Toute la bande CB · cliquez sur une émission pour écouter le canal le plus proche")
        self.lut = palette_cascade()
        self.vider()

    def vider(self):
        self.cascade = np.zeros((self.HAUTEUR, N_PANO), np.uint32)
        self.spectre = None
        self.update()

    def ajouter(self, ligne_db):
        v = np.clip(ligne_db / 25, 0, 1)       # 0 à 25 dB au-dessus du bruit
        self.cascade = np.vstack((self.lut[(v * 255).astype(int)][None, :], self.cascade[:-1]))
        self.spectre = v
        self.update()

    def _x(self, f):
        return (f - PANO_MIN) / (PANO_MAX - PANO_MIN) * self.width()

    def mousePressEvent(self, e):
        if e.buttons() & Qt.LeftButton:
            self.clic.emit(PANO_MIN + e.position().x() / self.width() * (PANO_MAX - PANO_MIN))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        zs = QRectF(0, 0, w, 70)                        # spectre
        zb = QRectF(0, zs.bottom(), w, 18)              # bandes A à F
        ze = QRectF(0, h - 24, w, 24)                   # échelle
        zc = QRectF(0, zb.bottom(), w, ze.top() - zb.bottom())
        p.fillRect(self.rect(), QColor(CARTE))
        p.drawImage(zc, QImage(self.cascade.data, N_PANO, self.HAUTEUR, 4 * N_PANO, QImage.Format_RGB32))
        if self.spectre is not None:
            pas = max(1, N_PANO // w)                   # un point par pixel suffit
            p.setPen(QPen(BLEU, 1))
            p.drawPolyline(QPolygonF([QPointF(i * w / (N_PANO - 1), zs.bottom() - s * zs.height())
                                      for i, s in zip(range(0, N_PANO, pas), self.spectre[::pas])]))
        f = p.font()
        f.setPointSize(8)
        f.setBold(True)
        p.setFont(f)
        for bande in BANDES:                            # repère des bandes, aux couleurs de la grille
            liste = canaux(bande)
            g, d = liste[0].freq_hz - 5e3, liste[-1].freq_hz + 5e3
            r = QRectF(self._x(g), zb.top() + 3, self._x(d) - self._x(g), zb.height() - 6)
            coul = QColor(COULEUR_BANDE[bande])
            p.fillRect(r, QColor(coul.red(), coul.green(), coul.blue(), 70))
            p.setPen(coul)
            nom = {"inf": " INF", "sup": " SUP"}.get(liste[0].groupe, "")
            p.drawText(r, Qt.AlignCenter, f"{bande}{nom}")
        p.fillRect(ze, QColor("#161b22"))
        f.setBold(False)
        p.setFont(f)
        for k in range(int(np.ceil(PANO_MIN / 1e5)), int(PANO_MAX / 1e5) + 1):
            x = self._x(k * 1e5)
            p.setPen(QColor(TEXTE if k % 5 == 0 else DISCRET))
            p.drawLine(QPointF(x, ze.top()), QPointF(x, ze.top() + (8 if k % 5 == 0 else 4)))
            if k % 5 == 0 and 20 < x < w - 20:
                p.drawText(QRectF(x - 30, ze.top() + 7, 60, 16), Qt.AlignCenter, f"{k / 10:.1f}".replace(".", ","))


class Fenetre(QMainWindow):
    def __init__(self, moteur, canaux, idx_cle=None, series=None, ppm=0):
        super().__init__()
        self.moteur = moteur
        self.canaux = canaux
        self.idx_cle, self.ppm = idx_cle, ppm
        self.idx_cle2 = None
        self._n_captures = 0
        self.series = dict(series or {})         # index → n° de série, relevés avant d'ouvrir la clé
        self.setWindowTitle(f"Scanner CB {__version__} — {moteur.source.nom}")
        afficher_mention(self)
        self.signal = FenetreSignal()

        grilles = QVBoxLayout()
        self.boutons = []
        self.groupes = {}
        for bande in BANDES:
            coul = COULEUR_BANDE[bande]
            dec = DECALAGE_KHZ[bande]
            nom = {"inf": "INF", "sup": "SUP"}.get(canaux[BANDES.index(bande) * 40].groupe, "normale")
            boite = QGroupBox(f"Bande {bande} — {nom}" + (f"  ({dec:+d} kHz)" if dec else "  (canaux légaux)"))
            boite.setStyleSheet(f"QGroupBox {{ border: 1px solid {coul if dec else BORD}; }}"
                                f"QGroupBox::title {{ color: {coul}; font-weight: 600; }}")
            grille = QGridLayout(boite)
            grille.setSpacing(6)
            grille.setAlignment(Qt.AlignLeft)
            for c in (c for c in canaux if c.bande == bande):
                b = BoutonCanal(c)
                i = len(self.boutons)
                b.clicked.connect(lambda _=False, i=i: self.choisir(i))
                k = c.numero - 1
                grille.addWidget(b, k // 10, k % 10)
                self.boutons.append(b)
            grilles.addWidget(boite)
            self.groupes[bande] = boite
        grilles.addStretch()
        contenu = QWidget()
        contenu.setLayout(grilles)
        defil = QScrollArea()
        defil.setWidget(contenu)
        defil.setWidgetResizable(True)
        defil.setFrameShape(QScrollArea.NoFrame)
        defil.setMinimumWidth(contenu.sizeHint().width() + 24)

        # --- bandes surveillées ---
        boite_bandes = QGroupBox("Bandes surveillées")
        vb = QVBoxLayout(boite_bandes)
        self.cases = {}
        for bande in reversed(BANDES):           # sup en haut, inf en bas, comme sur l'axe des fréquences
            c0 = canaux[BANDES.index(bande) * 40]
            case = QCheckBox(f"{bande}  {c0.groupe.upper() or 'normale'}   "
                             f"{c0.freq_mhz} – {canaux[BANDES.index(bande) * 40 + 39].freq_mhz}")
            case.setStyleSheet(f"color: {COULEUR_BANDE[bande] if c0.groupe else TEXTE};")
            case.setChecked(bande == "D")
            case.toggled.connect(self.bandes_changees)
            vb.addWidget(case)
            self.cases[bande] = case
        self.lbl_couverture = QLabel()
        self.lbl_couverture.setWordWrap(True)
        self.lbl_couverture.setStyleSheet(f"color: {DISCRET};")
        vb.addWidget(self.lbl_couverture)

        # --- écoute ---
        self.lbl_canal = QLabel("—")
        self.lbl_canal.setStyleSheet("font-size: 28px; font-weight: 600;")
        self.lbl_info = QLabel("Cliquez sur un canal pour l'écouter")
        self.lbl_info.setStyleSheet(f"color: {DISCRET};")
        self.lbl_info.setWordWrap(True)

        self.cmb_mode = QComboBox()
        self.cmb_mode.addItems(["Auto", "AM", "FM", "USB", "LSB"])
        self.cmb_mode.currentTextChanged.connect(lambda m: setattr(moteur, "mode", m))
        self.lbl_mode = QLabel("")

        self.sld_vol = self._curseur(0, 100, int(moteur.audio.volume * 100),
                                     lambda v: setattr(moteur.audio, "volume", v / 100))
        self.lbl_clarif = QLabel("0 Hz")
        self.sld_clarif = self._curseur(-500, 500, 0, self._clarif)
        self.sld_clarif.setToolTip("Décale la fréquence de ±5 kHz par pas de 10 Hz (utile en BLU)")
        self.lbl_seuil = QLabel()
        self.sld_seuil = self._curseur(3, 20, int(moteur.seuil_db), self._seuil)
        self._seuil(self.sld_seuil.value())

        self.chk_sq = chk_sq = QCheckBox("Couper le son quand le canal est muet")
        chk_sq.setChecked(True)
        chk_sq.toggled.connect(lambda v: setattr(moteur, "squelch", v))
        btn_signal = QPushButton("Voir le signal")
        btn_signal.clicked.connect(lambda: (self.signal.show(), self.signal.raise_()))

        # mêmes réglages dans la fenêtre du signal, synchronisés dans les deux sens
        mode2 = QComboBox()
        mode2.addItems(["Auto", "AM", "FM", "USB", "LSB"])
        self._lier(self.cmb_mode, mode2, "currentIndexChanged", "setCurrentIndex")
        self.lbl_mode2 = QLabel("")
        clarif2 = self._curseur(-500, 500, 0, lambda v: None)
        clarif2.setToolTip(self.sld_clarif.toolTip())
        self._lier(self.sld_clarif, clarif2, "valueChanged", "setValue")
        self.lbl_clarif2 = QLabel("0 Hz")
        self.lbl_clarif2.setMinimumWidth(64)
        # fréquence exacte écoutée : se tape au clavier ou se règle à la molette (pas de 10 Hz)
        self.spin_freq = QDoubleSpinBox()
        self.spin_freq.setDecimals(5)
        self.spin_freq.setSingleStep(0.00001)
        self.spin_freq.setSuffix(" MHz")
        self.spin_freq.setKeyboardTracking(False)   # appliquée à la validation, pas à chaque chiffre
        self.spin_freq.setToolTip("Fréquence écoutée, à ±5 kHz du canal (molette : pas de 10 Hz)")
        self.spin_freq.valueChanged.connect(self._freq_saisie)
        for w in (QLabel("Modulation"), mode2, self.lbl_mode2):
            self.signal.barre.addWidget(w)
        self.signal.barre.addStretch()
        for w in (QLabel("Fréquence"), self.spin_freq, QLabel("Clarifieur"), clarif2, self.lbl_clarif2):
            self.signal.barre.addWidget(w)

        form = QFormLayout()
        ligne_mode = QHBoxLayout()
        ligne_mode.addWidget(self.cmb_mode)
        ligne_mode.addWidget(self.lbl_mode)
        form.addRow("Modulation", ligne_mode)
        form.addRow("Volume", self.sld_vol)
        form.addRow("Clarifieur", self._avec(self.sld_clarif, self.lbl_clarif))
        form.addRow("Seuil voyants", self._avec(self.sld_seuil, self.lbl_seuil))
        gains = moteur.source.gains()
        self.cmb_gain = None
        if gains:
            self.cmb_gain = cmb_gain = QComboBox()
            cmb_gain.addItems(["Auto"] + [f"{g:.1f} dB" for g in gains])
            cmb_gain.currentIndexChanged.connect(
                lambda i: setattr(moteur, "gain", "auto" if i == 0 else gains[i - 1]))
            form.addRow("Gain RF", cmb_gain)
        self.cmb_cle = None
        if idx_cle is not None:                  # vraie clé (pas la simulation) : choix de la clé
            self.cmb_cle = QComboBox()
            self.cmb_cle.setAccessibleName("Clé SDR")
            self.cmb_cle.activated.connect(self.choisir_cle)
            btn_relire = QPushButton("Relire")
            btn_relire.setToolTip("Relire la liste des clés branchées")
            btn_relire.clicked.connect(self.remplir_cles)
            form.addRow("Clé SDR", self._avec(self.cmb_cle, btn_relire))
            self.cmb_cle2 = QComboBox()
            self.cmb_cle2.setAccessibleName("Deuxième clé SDR")
            self.cmb_cle2.setToolTip("Avec les bandes A à F, la 2ᵉ clé prend la moitié des canaux : "
                                     "tout est surveillé en continu, même pendant une écoute")
            self.cmb_cle2.activated.connect(self.choisir_cle2)
            form.addRow("2ᵉ clé", self.cmb_cle2)

        panneau = QVBoxLayout()
        panneau.addWidget(self.lbl_canal)
        panneau.addWidget(self.lbl_info)
        panneau.addSpacing(8)
        panneau.addLayout(form)
        panneau.addWidget(chk_sq)
        panneau.addWidget(btn_signal)
        panneau.addSpacing(8)
        panneau.addWidget(boite_bandes)
        self.btn_pano = QPushButton("Panorama : toute la bande CB")
        self.btn_pano.setCheckable(True)
        self.btn_pano.setToolTip("Balaye toute la bande CB (A à F) et l'affiche en cascade, "
                                 "sans filtre de détection. Le son est coupé pendant ce temps.")
        self.btn_pano.toggled.connect(self.basculer_panorama)
        self.lbl_pano = QLabel()
        self.lbl_pano.setWordWrap(True)
        self.lbl_pano.setStyleSheet(f"color: {DISCRET};")
        panneau.addWidget(self.btn_pano)
        panneau.addWidget(self.lbl_pano)
        panneau.addStretch()
        cote = QWidget()
        cote.setLayout(panneau)
        cote.setFixedWidth(330)

        # bandeau du haut : les canaux où ça émet en ce moment, cliquables
        self.bandeau = QHBoxLayout()
        titre = QLabel("En cours :")
        titre.setStyleSheet("font-weight: 600;")
        self.lbl_calme = QLabel("aucune émission")
        self.lbl_calme.setStyleSheet(f"color: {DISCRET};")
        self.bandeau.addWidget(titre)
        self.bandeau.addWidget(self.lbl_calme)
        self.bandeau.addStretch()
        self.pastilles = []
        self._actifs_affiches = ()

        boite_bandeau = QWidget()
        boite_bandeau.setLayout(self.bandeau)
        defil_bandeau = QScrollArea()             # soir de grand trafic : défile au lieu d'élargir la fenêtre
        defil_bandeau.setWidget(boite_bandeau)
        defil_bandeau.setWidgetResizable(True)
        defil_bandeau.setFrameShape(QScrollArea.NoFrame)
        defil_bandeau.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        defil_bandeau.setFixedHeight(56)

        centre = QWidget()
        v = QVBoxLayout(centre)
        v.addWidget(defil_bandeau)
        h = QHBoxLayout()
        self.vue_pano = VuePanoramaCB()
        self.vue_pano.clic.connect(self.ecouter_depuis_panorama)
        self.vue_pano.hide()
        gauche = QVBoxLayout()
        gauche.addWidget(self.vue_pano)
        gauche.addWidget(defil, 1)
        h.addLayout(gauche)
        h.addWidget(cote)
        v.addLayout(h)
        self.setCentralWidget(centre)
        self.resize(self.sizeHint().width(), 820)

        moteur.mesure.connect(self.maj)
        moteur.erreur.connect(self.panne)
        moteur.erreur2.connect(self._panne_cle2)
        moteur.ligne_pano.connect(self.vue_pano.ajouter)

        # réglages de la dernière session
        s = QSettings()
        bandes = s.value("bandes", "D") or ""      # "" (rien de coché) peut revenir en None
        for b, case in self.cases.items():
            case.blockSignals(True)
            case.setChecked(b in bandes)
            case.blockSignals(False)
        self.sld_vol.setValue(s.value("volume", 70, type=int))
        self.sld_seuil.setValue(s.value("seuil", 8, type=int))
        self.chk_sq.setChecked(s.value("squelch", True, type=bool))
        if self.cmb_gain:
            self.cmb_gain.setCurrentIndex(s.value("gain", 0, type=int))
        self.bandes_changees()
        if self.cmb_cle:
            serie2 = s.value("cle2", "")
            idx2 = next((i for i, se in self.series.items() if se and se == serie2 and i != idx_cle), None)
            if idx2 is not None:
                self._ouvrir_cle2(idx2, silencieux=True)
            self.remplir_cles()

    def remplir_cles(self):
        cles = lister_cles()                     # nos clés ouvertes y paraissent « occupées » : séries connues
        for i, serie, _ in cles:
            if serie:
                self.series[i] = serie
        branchees = sorted({i for i, _, _ in cles} | {self.idx_cle} | ({self.idx_cle2} - {None}))

        def nom(i):
            return f"Clé {i + 1} — n° {self.series.get(i, '?')}"   # le rôle se lit à la liste qui l'affiche

        for cmb, aucune, actuel in ((self.cmb_cle, False, self.idx_cle), (self.cmb_cle2, True, self.idx_cle2)):
            cmb.clear()
            if aucune:
                cmb.addItem("Aucune", None)
            for i in branchees:
                cmb.addItem(nom(i), i)
            cmb.setCurrentIndex(max(0, cmb.findData(actuel)))
        self.maj_couverture()
        self.maj_texte_pano()

    def _ouvrir_cle2(self, i, silencieux=False):
        try:
            source = SourceRTL(frequence_centrale(canaux("D")), ppm=self.ppm, index=i)
        except Exception as e:
            if not silencieux:
                QMessageBox.warning(self, "2ᵉ clé", f"Impossible d'ouvrir cette clé :\n{e}\n\n"
                                    "Elle sert peut-être déjà à la radio FM.")
            return
        self.moteur.definir_source2(source)
        self.idx_cle2 = i
        if self.cmb_gain:                        # la 2ᵉ clé reprend le gain choisi
            self.cmb_gain.currentIndexChanged.emit(self.cmb_gain.currentIndex())

    def choisir_cle2(self, _):
        i = self.cmb_cle2.currentData()
        if i != self.idx_cle2:
            self.moteur.definir_source2(None)
            self.idx_cle2 = None
            if i == self.idx_cle:
                QMessageBox.information(self, "2ᵉ clé", "Cette clé est déjà la clé principale : "
                                        "choisissez-en une autre.")
            elif i is not None:
                self._ouvrir_cle2(i)
        self.remplir_cles()

    def _panne_cle2(self, message):
        self.moteur.definir_source2(None)
        self.idx_cle2 = None
        self.remplir_cles()
        QMessageBox.warning(self, "2ᵉ clé arrêtée", f"{message}\n\nLa 2ᵉ clé ne répond plus : "
                            "la clé principale reprend l'alternance des captures.")

    def choisir_cle(self, _):
        i = self.cmb_cle.currentData()
        if i is not None and i != self.idx_cle:
            if i == self.idx_cle2:               # la 2ᵉ clé devient la principale
                self.moteur.definir_source2(None)
                self.idx_cle2 = None
            try:
                source = SourceRTL(frequence_centrale(canaux("D")), ppm=self.ppm, index=i)
            except Exception as e:
                QMessageBox.warning(self, "Clé SDR", f"Impossible d'ouvrir cette clé :\n{e}\n\n"
                                    "Elle sert peut-être déjà à la radio FM.")
            else:
                self.moteur.changer_source(source)
                self.idx_cle = i
                if self.cmb_gain:                # la nouvelle clé reprend le gain choisi
                    self.cmb_gain.currentIndexChanged.emit(self.cmb_gain.currentIndex())
        self.remplir_cles()

    def sauver_reglages(self):
        s = QSettings()
        s.setValue("bandes", "".join(b for b, c in self.cases.items() if c.isChecked()))
        s.setValue("volume", self.sld_vol.value())
        s.setValue("seuil", self.sld_seuil.value())
        s.setValue("squelch", self.chk_sq.isChecked())
        if self.cmb_gain:
            s.setValue("gain", self.cmb_gain.currentIndex())
        if self.idx_cle is not None:
            s.setValue("cle", self.series.get(self.idx_cle, ""))
            s.setValue("cle2", self.series.get(self.idx_cle2, "") if self.idx_cle2 is not None else "")

    @staticmethod
    def _curseur(mini, maxi, val, rappel):
        s = QSlider(Qt.Horizontal)
        s.setRange(mini, maxi)
        s.setValue(val)
        s.valueChanged.connect(rappel)
        return s

    @staticmethod
    def _avec(*widgets):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        for x in widgets:
            h.addWidget(x)
        return w

    @staticmethod
    def _lier(a, b, signal, setter):
        getattr(a, signal).connect(getattr(b, setter))     # les setters n'émettent rien si la valeur
        getattr(b, signal).connect(getattr(a, setter))     # ne change pas : pas de boucle

    def _clarif(self, v):
        self.moteur.clarif = v * 10.0
        self.lbl_clarif.setText(f"{v * 10:+d} Hz")
        self.lbl_clarif2.setText(f"{v * 10:+d} Hz")
        if self.moteur.sel is not None:
            self.spin_freq.blockSignals(True)
            self.spin_freq.setValue((self.canaux[self.moteur.sel].freq_hz + v * 10) / 1e6)
            self.spin_freq.blockSignals(False)

    def _freq_saisie(self, mhz):
        if self.moteur.sel is not None:
            self.sld_clarif.setValue(round((mhz * 1e6 - self.canaux[self.moteur.sel].freq_hz) / 10))

    def _seuil(self, v):
        self.moteur.seuil_db = float(v)
        self.lbl_seuil.setText(f"{v} dB")

    def bandes_changees(self):
        cochees = {b for b, c in self.cases.items() if c.isChecked()}
        for b, boite in self.groupes.items():
            boite.setVisible(b in cochees)
        indices = [i for i, c in enumerate(self.canaux) if c.bande in cochees]
        if self.moteur.sel is not None and self.moteur.sel not in indices:
            self.choisir(self.moteur.sel)          # canal plus surveillé : on arrête l'écoute
        self.moteur.configurer(indices)
        self._n_captures = len(decouper([self.canaux[i] for i in indices])) if indices else 0
        self.maj_couverture()

    def maj_couverture(self):
        n = self._n_captures
        self.lbl_couverture.setText(
            "Aucune bande cochée." if n == 0 else
            "Une seule capture : tous les canaux cochés sont surveillés en continu." if n == 1 else
            "Deux captures, une par clé : tous les canaux cochés sont surveillés en continu, "
            "même pendant une écoute." if n == 2 and self.idx_cle2 is not None else
            f"Trop large pour une clé (2 MHz) : elle alterne entre {n} captures. Une émission très "
            "courte peut être manquée, et pendant une écoute les canaux grisés ne sont plus surveillés."
            + ("" if self.cmb_cle is None else " Une 2ᵉ clé règle ça."))

    def basculer_panorama(self, actif):
        if actif and self.moteur.sel is not None:
            self.choisir(self.moteur.sel)          # le panorama coupe le son : l'écoute s'arrête
        if actif:
            self.vue_pano.vider()
        self.moteur.panorama = actif
        self.vue_pano.setVisible(actif)
        self.maj_texte_pano()

    def maj_texte_pano(self):
        self.lbl_pano.setText(
            "" if not self.btn_pano.isChecked() else
            "Son coupé. Les deux clés balayent chacune une moitié de la bande : une ligne toutes les 0,1 s."
            if self.idx_cle2 is not None else
            "Son coupé. La clé balaye les deux moitiés de la bande à tour de rôle : "
            "une ligne toutes les 0,4 s environ. Cliquez sur une émission pour l'écouter.")

    def ecouter_depuis_panorama(self, f):
        i = min(range(len(self.canaux)), key=lambda k: abs(self.canaux[k].freq_hz - f))
        self.btn_pano.setChecked(False)
        case = self.cases[self.canaux[i].bande]
        if not case.isChecked():
            case.setChecked(True)                 # la bande de ce canal passe sous surveillance
        self.choisir(i)

    def choisir(self, i):
        if self.btn_pano.isChecked() and self.moteur.sel != i:
            self.btn_pano.setChecked(False)       # choisir un canal ramène à l'écoute
        if self.moteur.sel == i:                  # re-clic : arrête l'écoute
            self.moteur.sel = None
            self.boutons[i].setChecked(False)
            self.lbl_canal.setText("—")
            self.lbl_canal.setStyleSheet("font-size: 28px; font-weight: 600;")
            self.lbl_info.setText("Cliquez sur un canal pour l'écouter")
            self.lbl_mode.setText("")
            self.lbl_mode2.setText("")
            self.signal.setWindowTitle("Signal — (pas d'écoute)")
            return
        for k, b in enumerate(self.boutons):
            b.setChecked(k == i)
        self.moteur.sel = i
        c = self.boutons[i].canal
        self.spin_freq.blockSignals(True)
        self.spin_freq.setRange((c.freq_hz - 5000) / 1e6, (c.freq_hz + 5000) / 1e6)
        self.spin_freq.blockSignals(False)
        self.sld_clarif.setValue(0)
        self._clarif(0)                            # remet le champ fréquence sur le canal
        groupe = f" {c.groupe.upper()}" if c.groupe else ""
        self.lbl_canal.setText(f"Canal {c.numero}{groupe}")
        self.lbl_canal.setStyleSheet(f"font-size: 28px; font-weight: 600; "
                                     f"color: {COULEUR_BANDE[c.bande] if c.groupe else TEXTE};")
        self.lbl_info.setText(f"Bande {c.bande} — {c.freq_mhz} MHz")
        self.signal.vider(f"canal {c.numero}{groupe} ({c.freq_mhz} MHz)")
        self.signal.show()

    def maj(self, niv, actif, surveille, mode_auto, y2):
        for b, n, a, s in zip(self.boutons, niv, actif, surveille):
            b.maj(float(n), bool(a), bool(s))
        actifs = tuple(sorted(map(int, np.nonzero(actif)[0]), key=lambda i: self.canaux[i].freq_hz))
        if actifs != self._actifs_affiches:
            self._actifs_affiches = actifs
            self.maj_bandeau()
        if self.moteur.sel is not None:
            texte = f"reconnu : {mode_auto}" if mode_auto else "reconnu : …"
            self.lbl_mode.setText(texte)
            self.lbl_mode2.setText(texte)
        if y2 is not None and self.signal.isVisible():
            self.signal.ajouter(y2)

    def maj_bandeau(self):
        """Une pastille par canal actif, rangées par fréquence (elles ne sautent pas de place)."""
        for p in self.pastilles:
            p.deleteLater()
        self.pastilles = []
        for i in self._actifs_affiches:
            c = self.canaux[i]
            coul = COULEUR_BANDE[c.bande] if c.groupe else VERT.name()
            p = QPushButton(f"● {c.numero}" + (f" {c.bande} {c.groupe.upper()}" if c.groupe else ""))
            p.setToolTip(f"Écouter le canal {c.nom} — {c.freq_mhz} MHz")
            p.setCursor(Qt.PointingHandCursor)
            p.setStyleSheet(f"QPushButton {{ background: {CARTE}; color: {coul}; border: 1px solid {coul};"
                            f" border-radius: 12px; padding: 4px 12px; font-weight: 600; }}"
                            f"QPushButton:hover {{ background: #233044; }}")
            p.clicked.connect(lambda _=False, i=i: self.moteur.sel != i and self.choisir(i))
            self.bandeau.insertWidget(self.bandeau.count() - 1, p)   # avant l'espace final
            self.pastilles.append(p)
        self.lbl_calme.setVisible(not self.pastilles)

    def panne(self, message):
        for b in self.boutons:
            b.maj(0.0, False, False)
        self.setWindowTitle(f"Scanner CB {__version__} — ARRÊTÉ")
        QMessageBox.critical(self, "Réception arrêtée",
                             f"{message}\n\nRebranchez la clé puis relancez le programme.")

    def closeEvent(self, e):
        self.sauver_reglages()
        self.moteur.arreter()
        self.signal.close()
        super().closeEvent(e)


def afficher_mention(fenetre):
    """La mention d'attribution (NOTICE, article 7), toujours visible dans la barre d'état."""
    lbl = QLabel(MENTION)
    lbl.setStyleSheet(f"color: {DISCRET};")
    lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
    fenetre.statusBar().addPermanentWidget(lbl)


def theme_sombre(app):
    app.setStyle("Fusion")
    pal = QPalette()
    for role, coul in [(QPalette.Window, FOND), (QPalette.Base, CARTE), (QPalette.AlternateBase, FOND),
                       (QPalette.Button, CARTE), (QPalette.Text, TEXTE), (QPalette.WindowText, TEXTE),
                       (QPalette.ButtonText, TEXTE), (QPalette.Highlight, "#1f6feb"),
                       (QPalette.ToolTipBase, CARTE), (QPalette.ToolTipText, TEXTE)]:
        pal.setColor(role, QColor(coul))
    app.setPalette(pal)
    app.setStyleSheet(f"QGroupBox {{ border: 1px solid {BORD}; border-radius: 10px; margin-top: 14px;"
                      f" padding: 10px; color: {DISCRET}; }}"
                      "QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; }"
                      "QPushButton:checked { background: #1f6feb; border: 1px solid #1f6feb; color: white; }")
