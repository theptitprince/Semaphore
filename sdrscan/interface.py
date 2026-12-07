# Sémaphore, par ETDEL — https://github.com/theptitprince/Semaphore
# Copyright (C) 2026 ETDEL · Licence GPL-3.0-or-later (voir les fichiers LICENSE et NOTICE)
"""Fenêtre du scanner large bande : carte de toute la bande, zoom, liste des émissions, menu des clés."""

import math
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSettings, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMainWindow,
                               QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QToolTip,
                               QVBoxLayout, QWidget)

from cbscanner import __version__
from cbscanner.gui import BLEU, BORD, CARTE, DISCRET, FOND, TEXTE, afficher_mention, palette_cascade

from .materiel import ANTENNES, ANTENNE_DEFAUT, MHZ, Materiel, lister_autres, lister_rtl
from .moteur import (AIR_SIMULE, GRILLE_MIN, PAS_GRILLE, TRANCHES, CleRTL, CleSimulee, Etat, Ordonnanceur,
                     Registre, Travailleur)
from .plan import CATEGORIES, COULEUR_PARASITES, PLAN, bande, genre, parasite, presence_texte

LUT = palette_cascade()
COULEURS_CLES = [QColor(c) for c in ("#ff7b72", "#d2a8ff", "#7ee787", "#ffa657", "#79c0ff")]
VIDE = 0xFF0D1117                               # jamais lu / pas couvert
LIGNE_MHZ = 200                                 # la carte montre la bande par lignes de 200 MHz


def couleurs(niv_db):
    """dB au-dessus du fond (NaN : rien) → couleurs ARGB."""
    v = np.nan_to_num(np.clip(niv_db / 30, 0, 1), nan=0)
    c = LUT[(v * 255).astype(int)]
    c[np.isnan(niv_db)] = VIDE
    return c


def max_par_pixel(niveaux, f0, f1, px):
    """Maximum de la grille sur [f0, f1] ramené à px colonnes (NaN si rien de lu)."""
    i0 = int((f0 - GRILLE_MIN) / PAS_GRILLE)
    i1 = int((f1 - GRILLE_MIN) / PAS_GRILLE)
    tranche = niveaux[max(0, i0):max(0, i1)]
    if px <= 0 or len(tranche) == 0:
        return np.full(max(px, 0), np.nan)
    par = max(1, len(tranche) // px)
    x = np.where(np.isnan(tranche[:par * px]), -np.inf, tranche[:par * px])
    if len(x) < px * par:
        x = np.concatenate((x, np.full(px * par - len(x), -np.inf)))
    m = x.reshape(px, par).max(axis=1) if par > 1 else np.interp(np.linspace(0, len(x) - 1, px), np.arange(len(x)), x)
    m[np.isinf(m)] = np.nan
    return m


def pas_lisible(largeur, n=8):
    """Pas de graduation « rond » pour environ n traits."""
    brut = largeur / n
    p = 10 ** math.floor(math.log10(brut))
    return next(k * p for k in (1, 2, 5, 10) if k * p >= brut)


def fmt_mhz(f):
    return f"{f / MHZ:.4f}".rstrip("0").rstrip(".").replace(".", ",")


def depuis(s):
    """Durée écoulée en mots : « à l'instant », « il y a 3 min »…"""
    return ("à l'instant" if s < 10 else f"il y a {s} s" if s < 60 else f"il y a {s // 60} min" if s < 3600
            else f"il y a {s // 3600} h" if s < 86400 else f"il y a {s // 86400} j")


class Cellule(QTableWidgetItem):
    """Case de tableau : texte lisible, tri sur la valeur réelle (une fréquence, une durée…)."""

    def __init__(self, texte, cle, couleur=None):
        super().__init__(texte)
        self.cle = cle
        if couleur:
            self.setForeground(QColor(couleur))

    def __lt__(self, autre):
        return self.cle < getattr(autre, "cle", 0)


# =========================================================================== carte de toute la bande
class CarteBande(QWidget):
    """Toute la plage couverte, par lignes de 200 MHz ; un clic y place le zoom."""

    clic = Signal(float)
    H_LIGNE, H_FRAIS, H_PLAN, MARGE = 14, 3, 4, 54
    H_RANG = H_LIGNE + H_FRAIS + H_PLAN + 5

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self.debut, self.fin = 0.0, 1800 * MHZ
        self.zoom = None
        self.image = None
        self.niveaux = None
        self.positions = []                    # [(fréquence, couleur, numéro)] : où lit chaque clé
        self.fraicheur = None                  # (centres des tranches, âges en s, durée du tour)

    def lignes(self):
        return max(1, math.ceil((self.fin - self.debut) / (LIGNE_MHZ * MHZ)))

    def regler_plage(self, fmin, fmax):
        self.debut = math.floor(fmin / (LIGNE_MHZ * MHZ)) * LIGNE_MHZ * MHZ
        self.fin = fmax
        self.setFixedHeight(self.lignes() * self.H_RANG + 4)

    def maj(self, niveaux):
        self.niveaux = niveaux
        px = max(1, self.width() - self.MARGE - 6)
        rangs = []
        for k in range(self.lignes()):
            a = self.debut + k * LIGNE_MHZ * MHZ
            rangs.append(couleurs(max_par_pixel(niveaux, a, a + LIGNE_MHZ * MHZ, px)))
        self._img = np.ascontiguousarray(np.array(rangs, np.uint32))
        self.image = QImage(self._img.data, px, len(rangs), 4 * px, QImage.Format_RGB32)
        self.update()

    def _ligne_x(self, f):
        k = int((f - self.debut) // (LIGNE_MHZ * MHZ))
        a = self.debut + k * LIGNE_MHZ * MHZ
        return k, self.MARGE + (f - a) / (LIGNE_MHZ * MHZ) * (self.width() - self.MARGE - 6)

    def _f(self, pos):
        k = int((pos.y() - 2) // self.H_RANG)
        x = (pos.x() - self.MARGE) / max(1, self.width() - self.MARGE - 6)
        if not 0 <= x <= 1 or not 0 <= k < self.lignes():
            return None
        return self.debut + (k + x) * LIGNE_MHZ * MHZ

    def mousePressEvent(self, e):
        f = self._f(e.position())
        if f is not None:
            self.clic.emit(f)

    def mouseMoveEvent(self, e):
        f = self._f(e.position())
        if f is not None:
            nom = bande(f)[0]
            niv = ""
            if self.niveaux is not None:
                v = self.niveaux[int((f - GRILLE_MIN) / PAS_GRILLE)]
                niv = " · pas encore lu" if np.isnan(v) else f" · {v:.0f} dB"
            QToolTip.showText(e.globalPosition().toPoint(), f"{fmt_mhz(f)} MHz — {nom}{niv}", self)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(CARTE))
        h = self.H_RANG
        larg = self.width() - self.MARGE - 6
        ligne_mhz = LIGNE_MHZ * MHZ

        def x(f, a):
            return self.MARGE + (f - a) / ligne_mhz * larg

        f = p.font()
        f.setPointSize(8)
        p.setFont(f)
        for k in range(self.lignes()):
            y = 2 + k * h
            a = self.debut + k * ligne_mhz
            p.setPen(QColor(DISCRET))
            p.drawText(QRectF(0, y, self.MARGE - 6, self.H_LIGNE), Qt.AlignRight | Qt.AlignVCenter,
                       f"{a / MHZ:.0f}")
            if self.image is not None:
                p.drawImage(QRectF(self.MARGE, y, larg, self.H_LIGNE), self.image, QRectF(0, k, self.image.width(), 1))
            if self.fraicheur is not None:              # fraîcheur : blanc vif = vient d'être lu, s'efface ensuite
                centres, ages, tour = self.fraicheur
                dans = (centres >= a) & (centres < a + ligne_mhz) & np.isfinite(ages)
                for c, age in zip(centres[dans], ages[dans]):
                    alpha = int(230 * max(0.0, 1 - age / tour))
                    if alpha > 8:
                        x0 = x(c - 0.9 * MHZ, a)
                        p.fillRect(QRectF(x0, y + self.H_LIGNE + 1, x(c + 0.9 * MHZ, a) - x0, self.H_FRAIS),
                                   QColor(255, 255, 255, alpha))
            for lo, hi, nom, cat in PLAN:              # bandes du plan, en couleur sous chaque ligne
                lo, hi = max(lo * MHZ, a), min(hi * MHZ, a + ligne_mhz)
                if hi > lo:
                    p.fillRect(QRectF(x(lo, a), y + self.H_LIGNE + self.H_FRAIS + 2, max(1, x(hi, a) - x(lo, a)),
                                      self.H_PLAN), QColor(CATEGORIES[cat]))
        if self.zoom:                                   # zone du zoom
            g, d = self.zoom
            p.setPen(QPen(BLEU, 1.5))
            p.setBrush(Qt.NoBrush)
            for k in range(self.lignes()):
                a = self.debut + k * ligne_mhz
                lo, hi = max(g, a), min(d, a + ligne_mhz)
                if hi > lo:
                    p.drawRect(QRectF(x(lo, a) - 1, 1 + k * h, max(2, x(hi, a) - x(lo, a) + 2), h - 3))
        for fq, coul, num in self.positions:            # où lit chaque clé en ce moment
            k, xp = self._ligne_x(fq)
            if 0 <= k < self.lignes():
                y = 2 + k * h
                p.setPen(QPen(coul, 2))
                p.drawLine(QPointF(xp, y - 1), QPointF(xp, y + h - 4))
                p.setPen(Qt.NoPen)
                p.setBrush(coul)
                p.drawEllipse(QPointF(xp, y - 1), 5, 5)
                p.setPen(QColor("#0d1117"))
                p.drawText(QRectF(xp - 5, y - 6, 10, 10), Qt.AlignCenter, str(num))


# =========================================================================== zoom
class VueZoom(QWidget):
    """Spectre, cascade (une ligne par seconde) et émissions repérées sur une portion de la bande."""

    recentrer = Signal(float)
    HAUTEUR = 240

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(330)
        self.setCursor(Qt.CrossCursor)
        self.setToolTip("Cliquez pour centrer · molette : élargir / resserrer")
        self.centre, self.largeur = 100 * MHZ, 20 * MHZ
        self.spectre = None
        self.cascade = None
        self.emissions = []
        self.positions = []

    def bornes(self):
        return self.centre - self.largeur / 2, self.centre + self.largeur / 2

    def regler(self, centre, largeur):
        self.centre, self.largeur = centre, min(max(largeur, 0.5 * MHZ), 400 * MHZ)
        self.cascade = None
        self.update()

    def maj(self, niveaux, emissions):
        g, d = self.bornes()
        px = max(1, self.width())
        self.spectre = max_par_pixel(niveaux, g, d, px)
        ligne = couleurs(self.spectre)
        if self.cascade is None or self.cascade.shape[1] != px:
            self.cascade = np.full((self.HAUTEUR, px), VIDE, np.uint32)
        self.cascade = np.vstack((ligne[None, :], self.cascade[:-1]))
        self.emissions = [e for e in emissions if e.fin > g and e.debut < d]
        self.update()

    def _x(self, f):
        g, d = self.bornes()
        return (f - g) / (d - g) * self.width()

    def mousePressEvent(self, e):
        g, d = self.bornes()
        self.recentrer.emit(g + e.position().x() / self.width() * (d - g))

    def wheelEvent(self, e):
        self.regler(self.centre, self.largeur * (0.5 if e.angleDelta().y() > 0 else 2))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        zs = QRectF(0, 0, w, 110)
        zp = QRectF(0, zs.bottom() + 2, w, 16)
        ze = QRectF(0, h - 22, w, 22)
        zc = QRectF(0, zp.bottom() + 2, w, ze.top() - zp.bottom() - 2)
        p.fillRect(self.rect(), QColor(CARTE))
        g, d = self.bornes()
        if self.cascade is not None:
            img = QImage(self.cascade.data, self.cascade.shape[1], self.HAUTEUR, 4 * self.cascade.shape[1],
                         QImage.Format_RGB32)
            p.drawImage(zc, img)
        if self.spectre is not None:
            pts = [QPointF(i, zs.bottom() - min(max(v, 0), 40) / 40 * zs.height())
                   for i, v in enumerate(self.spectre) if not np.isnan(v)]
            if len(pts) > 1:
                p.setPen(QPen(BLEU, 1))
                p.drawPolyline(QPolygonF(pts))
        f = p.font()
        f.setPointSize(8)
        p.setFont(f)
        for lo, hi, nom, cat in PLAN:                   # bandes du plan, nommées si la place le permet
            x0, x1 = self._x(max(lo * MHZ, g)), self._x(min(hi * MHZ, d))
            if x1 > x0:
                coul = QColor(CATEGORIES[cat])
                p.fillRect(QRectF(x0, zp.top(), x1 - x0, zp.height()), QColor(coul.red(), coul.green(),
                                                                                coul.blue(), 70))
                if x1 - x0 > p.fontMetrics().horizontalAdvance(nom) + 8:
                    p.setPen(coul)
                    p.drawText(QRectF(x0, zp.top(), x1 - x0, zp.height()), Qt.AlignCenter, nom)
        for e in self.emissions:                        # émissions repérées
            x = self._x(e.f)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(TEXTE))
            p.drawPolygon(QPolygonF([QPointF(x - 4, 0), QPointF(x + 4, 0), QPointF(x, 7)]))
        for fq, coul, num in self.positions:            # une clé lit dans le zoom : sa tranche est entourée
            if g - 0.9 * MHZ < fq < d + 0.9 * MHZ:
                x0, x1 = self._x(fq - 0.9 * MHZ), self._x(fq + 0.9 * MHZ)
                p.setPen(QPen(coul, 1.5, Qt.DashLine))
                p.setBrush(Qt.NoBrush)
                p.drawRect(QRectF(x0, 1, x1 - x0, zs.height() - 2))
                p.drawText(QRectF(x0 + 3, 2, 60, 14), Qt.AlignLeft, f"clé {num}")
        p.fillRect(ze, QColor("#161b22"))
        pas = pas_lisible(d - g)
        p.setPen(QColor(TEXTE))
        for k in range(math.ceil(g / pas), math.floor(d / pas) + 1):
            x = self._x(k * pas)
            p.drawLine(QPointF(x, ze.top()), QPointF(x, ze.top() + 6))
            if 30 < x < w - 30:
                p.drawText(QRectF(x - 40, ze.top() + 5, 80, 16), Qt.AlignCenter, fmt_mhz(k * pas))


# =========================================================================== réglage d'une clé inconnue
class DialogueCle(QDialog):
    def __init__(self, parent, materiel):
        super().__init__(parent)
        self.setWindowTitle(f"Paramétrer {materiel.nom}")
        self.nom = QLineEdit(materiel.modele)
        self.plages = QLineEdit("; ".join(f"{a / MHZ:g}-{b / MHZ:g}" for a, b in materiel.plages))
        self.plages.setPlaceholderText("ex. 24-1766 ou 146-308; 438-924")
        form = QFormLayout(self)
        form.addRow("Modèle", self.nom)
        form.addRow("Plages (MHz)", self.plages)
        form.addRow(QLabel("Débit utilisé : 2,4 Méch/s (±0,9 MHz par saut)."))
        boutons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        boutons.accepted.connect(self.accept)
        boutons.rejected.connect(self.reject)
        form.addRow(boutons)

    def lire_plages(self):
        """[(fmin, fmax)] en Hz, ou None si la saisie est invalide."""
        res = []
        for morceau in self.plages.text().replace(",", ".").split(";"):
            if morceau.strip():
                try:
                    a, b = (float(x) for x in morceau.split("-"))
                except ValueError:
                    return None
                if not 0 < a < b <= 7000:
                    return None
                res.append((a * MHZ, b * MHZ))
        return res or None


# =========================================================================== fenêtre principale
class FenetreScan(QMainWindow):
    COLONNES = ["Service probable", "Fréquence", "Largeur", "Nature", "Présence", "Niveau", "Vue"]

    def __init__(self, simulation=False):
        super().__init__()
        self.simulation = simulation
        self.setWindowTitle(f"Scanner large bande {__version__}" + (" — SIMULATION" if simulation else ""))
        afficher_mention(self)
        self.etat, self.ordo, self.registre = Etat(), Ordonnanceur(), Registre()
        dossier = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)
        Path(dossier).mkdir(parents=True, exist_ok=True)
        self.base = str(Path(dossier) / ("emissions_simulation.sqlite" if simulation else "emissions.sqlite"))
        self.registre.charger(self.base)
        self.materiels, self.cles, self.travailleurs = [], {}, []

        self.lbl_etat = QLabel()
        self.lbl_etat.setStyleSheet("font-size: 15px; font-weight: 600;")
        self.carte = CarteBande()
        self.carte.clic.connect(lambda f: self.zoomer(f, self.zoom.largeur))
        self.zoom = VueZoom()
        self.zoom.recentrer.connect(lambda f: self.zoomer(f, self.zoom.largeur))
        largeurs = QHBoxLayout()
        largeurs.addWidget(QLabel("Largeur du zoom :"))
        for mhz in (2, 10, 50, 200):
            b = QPushButton(f"{mhz} MHz")
            b.clicked.connect(lambda _=False, mhz=mhz: self.zoomer(self.zoom.centre, mhz * MHZ))
            largeurs.addWidget(b)
        largeurs.addStretch()
        self.lbl_zoom = QLabel()
        self.lbl_zoom.setStyleSheet(f"color: {DISCRET};")
        largeurs.addWidget(self.lbl_zoom)

        gauche = QVBoxLayout()
        gauche.addWidget(self.lbl_etat)
        gauche.addWidget(self._boite("Toute la bande (lignes de 200 MHz) — cliquez pour zoomer", self.carte))
        boite_zoom = QGroupBox("Zoom")
        lz = QVBoxLayout(boite_zoom)
        lz.addLayout(largeurs)
        lz.addWidget(self.zoom, 1)
        gauche.addWidget(boite_zoom, 1)

        # ---- émissions
        self.filtre = QLineEdit()
        self.filtre.setPlaceholderText("Filtrer : fréquence ou service (ex. 446, FM, aviation)")
        self.presence_min = QSpinBox()
        self.presence_min.setRange(0, 100)
        self.presence_min.setSuffix(" %")
        self.presence_min.setPrefix("présence ≥ ")
        self.chk_une_fois = QCheckBox("Masquer les émissions vues une seule fois")
        self.chk_une_fois.setChecked(True)
        self.filtre.textChanged.connect(self.maj_tableau)
        self.presence_min.valueChanged.connect(self.maj_tableau)
        self.chk_une_fois.toggled.connect(self.maj_tableau)
        self.tableau = QTableWidget(0, len(self.COLONNES))
        self.tableau.setHorizontalHeaderLabels(self.COLONNES)
        self.tableau.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tableau.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tableau.verticalHeader().hide()
        entete = self.tableau.horizontalHeader()
        entete.setSectionResizeMode(QHeaderView.Interactive)
        entete.setStretchLastSection(True)
        entete.setSectionsMovable(True)          # on réordonne les colonnes en glissant leur titre
        entete.setToolTip("Glissez un titre pour déplacer la colonne · cliquez pour trier")
        for c, larg in enumerate((190, 105, 80, 170, 150, 70, 95)):
            self.tableau.setColumnWidth(c, larg)
        etat_entete = QSettings().value("tableau/entete")
        if etat_entete is not None:
            entete.restoreState(etat_entete)
        self.tableau.setSortingEnabled(True)
        self.tableau.sortByColumn(1, Qt.AscendingOrder)
        self.tableau.cellDoubleClicked.connect(self._aller_emission)

        # ---- « dans les airs » : ce qui est capté, par catégorie ; un clic filtre la liste
        self.categorie = None
        self.pastilles = {}
        grille_cat = QGridLayout()
        grille_cat.setSpacing(6)
        self.groupe_cat = QButtonGroup(self)
        for k, (cat, coul) in enumerate([("Tout", TEXTE)] + list(CATEGORIES.items()) + [("Hors plan", DISCRET),
                                                                                     ("Parasites", COULEUR_PARASITES)]):
            b = QPushButton(cat)
            b.setCheckable(True)
            b.setChecked(cat == "Tout")
            b.setStyleSheet(f"QPushButton {{ color: {coul}; border: 1px solid {coul}; border-radius: 11px;"
                            f" padding: 3px 10px; background: transparent; }}"
                            f"QPushButton:checked {{ background: {coul}; color: #0d1117; }}")
            b.clicked.connect(lambda _=False, cat=cat: self._choisir_categorie(cat))
            self.groupe_cat.addButton(b)
            grille_cat.addWidget(b, k // 4, k % 4)
            self.pastilles[cat] = b

        boite_em = QGroupBox("Dans les airs — double-clic sur une émission pour la voir")
        le = QVBoxLayout(boite_em)
        le.addLayout(grille_cat)
        ligne_f = QHBoxLayout()
        ligne_f.addWidget(self.filtre, 1)
        ligne_f.addWidget(self.presence_min)
        le.addLayout(ligne_f)
        le.addWidget(self.chk_une_fois)
        le.addWidget(self.tableau, 1)

        # ---- clés
        self.tab_cles = QTableWidget(0, 6)
        self.tab_cles.setHorizontalHeaderLabels(["Utiliser", "Clé", "Plages (MHz)", "Antenne", "Accord (MHz)", "État"])
        self.tab_cles.verticalHeader().hide()
        self.tab_cles.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tab_cles.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.tab_cles.horizontalHeader().setStretchLastSection(True)
        self.tab_cles.setMinimumHeight(150)
        btn_relire = QPushButton("Relire les clés branchées")
        btn_relire.clicked.connect(self.relire)
        btn_param = QPushButton("Paramétrer la clé choisie…")
        btn_param.setToolTip("Pour une clé que le programme ne connaît pas, ou pour restreindre ses plages")
        btn_param.clicked.connect(self.parametrer)
        boite_cles = QGroupBox("Clés SDR — chacune avec son antenne")
        lc = QVBoxLayout(boite_cles)
        lc.addWidget(self.tab_cles)
        lb = QHBoxLayout()
        lb.addWidget(btn_relire)
        lb.addWidget(btn_param)
        lb.addStretch()
        lc.addLayout(lb)

        droite = QVBoxLayout()
        droite.addWidget(boite_em, 3)
        droite.addWidget(boite_cles, 2)
        cote = QWidget()
        cote.setLayout(droite)
        cote.setMinimumWidth(520)
        cote.setMaximumWidth(680)                # les tableaux défilent plutôt que d'élargir la fenêtre
        self.lbl_etat.setWordWrap(True)
        centre = QWidget()
        h = QHBoxLayout(centre)
        h.addLayout(gauche, 3)
        h.addWidget(cote, 2)
        self.setCentralWidget(centre)
        self.resize(1500, 940)

        self.minuteur = QTimer(self)
        self.minuteur.timeout.connect(self.rafraichir)
        self.minuteur.start(1000)
        self.minuteur_lent = QTimer(self)
        self.minuteur_lent.timeout.connect(self.maj_tableau)
        self.minuteur_lent.start(3000)
        self.minuteur_base = QTimer(self)
        self.minuteur_base.timeout.connect(lambda: self.registre.sauver(self.base))
        self.minuteur_base.start(30000)

        self.relire()
        self.zoomer(98 * MHZ, 20 * MHZ)
        self.maj_tableau()

    @staticmethod
    def _boite(titre, w):
        b = QGroupBox(titre)
        QVBoxLayout(b).addWidget(w)
        return b

    # ---- clés
    def _reglages(self, m):
        """Applique à une clé ce que l'utilisateur avait choisi pour elle (antenne, accord, plages, actif)."""
        s = QSettings()
        s.beginGroup(f"cles/{m.cle}")
        m.antenne = s.value("antenne", m.antenne)
        acc = s.value("accord", None)
        m.accord = float(acc) if acc not in (None, "") else None
        m.actif = s.value("actif", m.actif, type=bool)
        plages = s.value("plages", "")
        if plages:
            m.plages = [tuple(float(x) * MHZ for x in p.split("-")) for p in plages.split(";")]
            m.infos["manuel"] = True
        modele = s.value("modele", "")
        if modele:
            m.modele = modele
        s.endGroup()

    def _sauver_reglages(self, m):
        s = QSettings()
        s.beginGroup(f"cles/{m.cle}")
        s.setValue("antenne", m.antenne)
        s.setValue("accord", m.accord if m.accord is not None else "")
        s.setValue("actif", m.actif)
        s.endGroup()

    def arreter(self):
        for w in self.travailleurs:
            w.marche = False
        for w in self.travailleurs:
            w.join(timeout=2)
        self.travailleurs = []

    def relire(self):
        """Ferme tout, relit les clés branchées, rouvre celles qu'on peut piloter."""
        self.arreter()
        for c in self.cles.values():
            try:
                c.fermer()
            except Exception:
                pass
        self.cles = {}
        if self.simulation:
            self.materiels = [Materiel(f"Clé simulée {k + 1}", "Simulée (R820T)", [(24 * MHZ, 1766 * MHZ)],
                                       serie=f"SIM{k + 1}", pilotable=True, antenne=a)
                              for k, a in enumerate(("Discône", "Antenne aviation (VHF aéro)"))]
        else:
            self.setCursor(Qt.WaitCursor)
            self.materiels = lister_rtl() + lister_autres()
            self.unsetCursor()
        for m in self.materiels:
            self._reglages(m)
            if not m.pilotable or m.etat:
                continue
            try:
                self.cles[m.cle] = CleSimulee(AIR_SIMULE, graine=len(self.cles)) if self.simulation else CleRTL(m)
            except Exception as e:
                m.etat = f"indisponible : {e}"
        self.remplir_tableau_cles()
        self.demarrer()

    def demarrer(self):
        self.arreter()
        actives = [m for m in self.materiels if m.actif and m.cle in self.cles and m.plages]
        self.ordo.configurer([(m.plages, m.antenne, m.accord) for m in actives])
        self.travailleurs = [Travailleur(k, self.cles[m.cle], m, self.ordo, self.etat, self.registre)
                             for k, m in enumerate(actives)]
        for w in self.travailleurs:
            w.start()
        couv = [p for m in actives for p in m.plages]
        self.carte.regler_plage(min(a for a, _ in couv) if couv else 24 * MHZ,
                                max(b for _, b in couv) if couv else 1766 * MHZ)

    def remplir_tableau_cles(self):
        t = self.tab_cles
        t.setRowCount(len(self.materiels))
        for r, m in enumerate(self.materiels):
            chk = QCheckBox()
            chk.setChecked(m.actif)
            chk.setEnabled(m.cle in self.cles)
            chk.setToolTip("Faire participer cette clé au scan")
            chk.toggled.connect(lambda v, m=m: self._changer(m, actif=v))
            t.setCellWidget(r, 0, chk)
            t.setItem(r, 1, QTableWidgetItem(f"{m.nom} — {m.modele}" + (f" (n° {m.serie})" if m.serie else "")))
            plages = "; ".join(f"{a / MHZ:g}–{b / MHZ:g}" for a, b in m.plages) or "?"
            if m.infos.get("tuner"):
                plages += f"  ({m.infos['tuner']})"
            if m.infos.get("manuel"):
                plages += "  (réglé à la main)"
            t.setItem(r, 2, QTableWidgetItem(plages))
            cmb = QComboBox()
            cmb.addItems(list(ANTENNES))
            cmb.setCurrentText(m.antenne if m.antenne in ANTENNES else ANTENNE_DEFAUT)
            cmb.setEnabled(m.pilotable)
            cmb.currentTextChanged.connect(lambda nom, m=m, r=r: self._changer(m, antenne=nom, ligne=r))
            t.setCellWidget(r, 3, cmb)
            acc = QDoubleSpinBox()
            acc.setRange(1, 6000)
            acc.setDecimals(1)
            acc.setValue(m.accord or ANTENNES.get(m.antenne, {}).get("accord", 100))
            acc.setEnabled("accord" in ANTENNES.get(m.antenne, {}))
            acc.setToolTip("Fréquence sur laquelle l'antenne est réglée (antennes réglables seulement)")
            acc.editingFinished.connect(lambda m=m, acc=acc: self._changer(m, accord=acc.value()))
            t.setCellWidget(r, 4, acc)
            t.setItem(r, 5, QTableWidgetItem(m.etat or "en attente"))

    def _changer(self, m, actif=None, antenne=None, accord=None, ligne=None):
        if actif is not None:
            m.actif = actif
        if antenne is not None:
            m.antenne = antenne
            m.accord = None
            acc = self.tab_cles.cellWidget(ligne, 4)
            acc.setEnabled("accord" in ANTENNES[antenne])
            acc.setValue(ANTENNES[antenne].get("accord", acc.value()))
        if accord is not None:
            m.accord = accord
        self._sauver_reglages(m)
        self.demarrer()                          # l'ordonnanceur repart avec les nouvelles antennes

    def parametrer(self):
        r = self.tab_cles.currentRow()
        if r < 0:
            QMessageBox.information(self, "Paramétrer", "Choisissez d'abord une clé dans la liste.")
            return
        m = self.materiels[r]
        dlg = DialogueCle(self, m)
        if dlg.exec() != QDialog.Accepted:
            return
        plages = dlg.lire_plages()
        if plages is None:
            QMessageBox.warning(self, "Paramétrer", "Plages invalides : écrivez par exemple « 24-1766 ».")
            return
        s = QSettings()
        s.setValue(f"cles/{m.cle}/plages", ";".join(f"{a / MHZ:g}-{b / MHZ:g}" for a, b in plages))
        s.setValue(f"cles/{m.cle}/modele", dlg.nom.text())
        self.relire()

    # ---- affichage
    def zoomer(self, centre, largeur):
        self.zoom.regler(centre, largeur)
        self.carte.zoom = self.zoom.bornes()
        g, d = self.zoom.bornes()
        self.lbl_zoom.setText(f"{fmt_mhz(g)} – {fmt_mhz(d)} MHz")
        self.carte.update()

    def rafraichir(self):
        with self.etat.lock:
            niveaux = self.etat.niveaux.copy()
        emissions = self.registre.copie()
        positions = [(w.freq, COULEURS_CLES[w.k % len(COULEURS_CLES)], w.k + 1)
                     for w in self.travailleurs if w.is_alive() and w.freq]
        self.carte.positions = self.zoom.positions = positions
        maintenant = time.monotonic()
        with self.ordo.lock:
            ages = np.where(self.ordo.dernier > 0, maintenant - self.ordo.dernier, np.inf)
        self.carte.fraicheur = (TRANCHES, ages, max(5.0, self.ordo.plus_vieille(maintenant) or 30.0))
        self.carte.maj(niveaux)
        self.zoom.maj(niveaux, emissions)
        self.carte.zoom = self.zoom.bornes()
        actifs = [w for w in self.travailleurs if w.is_alive()]
        for w in self.travailleurs:
            if w.erreur and not w.materiel.etat.startswith("erreur"):
                w.materiel.etat = f"erreur : {w.erreur}"
        for r, m in enumerate(self.materiels):
            w = next((w for w in self.travailleurs if w.materiel is m), None)
            texte = m.etat or ("à l'arrêt" if not m.actif else "en attente")
            if w and w.is_alive() and w.freq:
                texte = f"● clé {w.k + 1} : {fmt_mhz(w.freq)} MHz · {w.sauts_par_s():.1f} sauts/s"
            item = self.tab_cles.item(r, 5)
            if item and item.text() != texte:
                item.setText(texte)
                item.setForeground(COULEURS_CLES[w.k % len(COULEURS_CLES)] if w and w.is_alive()
                                   else QColor(TEXTE))
        age = self.ordo.plus_vieille(time.monotonic())
        n = sum(1 for e in emissions if e.vu > 1)
        self.lbl_etat.setText(
            (f"Tour complet : {age:.0f} s" if age else "Premier tour en cours…")
            + f"   ·   {len(actifs)} clé{'s' if len(actifs) > 1 else ''} au travail"
            + f"   ·   {n} émissions repérées (vues au moins deux fois)")

    def _choisir_categorie(self, cat):
        self.categorie = None if cat == "Tout" else cat
        self.maj_tableau()

    def maj_tableau(self):
        filtre = self.filtre.text().strip().lower().replace(",", ".")
        pmin = self.presence_min.value() / 100
        maintenant = time.time()
        comptes, lignes = {}, []
        for e in self.registre.copie():
            if (self.chk_une_fois.isChecked() and e.vu < 2) or e.presence < pmin:
                continue
            if parasite(e.f, e.largeur):
                service, cat = "Parasite des clés (quartz 28,8 MHz)", "Parasites"
            else:
                service, cat = bande(e.f)
                cat = cat or "Hors plan"
            comptes[cat] = comptes.get(cat, 0) + 1
            if cat != self.categorie and (self.categorie or cat == "Parasites"):   # parasites : sur demande
                continue
            if filtre and filtre not in f"{e.f / MHZ:.4f} {service} {genre(e.largeur)} {cat}".lower():
                continue
            lignes.append((e, service, cat))
        for cat, b in self.pastilles.items():          # « Radiodiffusion 12 », « Aviation 3 »…
            n = sum(v for c, v in comptes.items() if c != "Parasites") if cat == "Tout" else comptes.get(cat, 0)
            b.setText(f"{cat}  {n}")
        t = self.tableau
        t.setSortingEnabled(False)
        t.setRowCount(len(lignes))
        for r, (e, service, cat) in enumerate(lignes):
            vue = int(maintenant - e.derniere)
            cellules = [
                Cellule(service, service, CATEGORIES.get(cat, COULEUR_PARASITES if cat == "Parasites" else DISCRET)),
                Cellule(f"{e.f / MHZ:.3f} MHz".replace(".", ","), e.f),
                Cellule(f"{e.largeur / 1e3:.0f} kHz" if e.largeur < 1e6 else
                        f"{e.largeur / 1e6:.2f} MHz".replace(".", ","), e.largeur),
                Cellule(genre(e.largeur), e.largeur),
                Cellule(f"{presence_texte(e.presence)} ({100 * e.presence:.0f} %)", e.presence),
                Cellule(f"+{e.niveau:.0f} dB", e.niveau),
                Cellule(depuis(vue), vue),
            ]
            cellules[0].setData(Qt.UserRole + 1, (e.f, e.largeur))
            for c, item in enumerate(cellules):
                t.setItem(r, c, item)
        t.setSortingEnabled(True)

    def _aller_emission(self, r, _c):
        f, larg = self.tableau.item(r, 0).data(Qt.UserRole + 1)
        self.zoomer(f, max(2 * MHZ, 4 * larg))

    def closeEvent(self, e):
        QSettings().setValue("tableau/entete", self.tableau.horizontalHeader().saveState())
        self.minuteur.stop()
        self.arreter()
        for c in self.cles.values():
            try:
                c.fermer()
            except Exception:
                pass
        self.registre.sauver(self.base)
        super().closeEvent(e)
