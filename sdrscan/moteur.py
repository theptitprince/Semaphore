# Sémaphore, par ETDEL — https://github.com/theptitprince/Semaphore
# Copyright (C) 2026 ETDEL · Licence GPL-3.0-or-later (voir les fichiers LICENSE et NOTICE)
"""Scan permanent : les clés se partagent la bande par tranches, on en tire les émissions présentes.

Chaque clé libre prend la tranche la plus anciennement visitée parmi celles que son antenne reçoit
au moins presque aussi bien que la meilleure des antennes disponibles ; si une autre tranche qu'elle
sait capter attend depuis bien plus longtemps, elle l'aide. Rien n'est jamais oublié, et chaque bande
est surtout lue par la clé la mieux équipée pour elle.
"""

import bisect
import copy
import sqlite3
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass

import numpy as np
from scipy import signal
from scipy.ndimage import uniform_filter1d

from .materiel import TUNERS, qualite_antenne

DEBIT = 2.4e6
UTILE = 0.9e6                 # la clé voit proprement ±0,9 MHz autour de son centre
PAS_TRANCHE = 2 * UTILE
GRILLE_MIN, GRILLE_MAX, PAS_GRILLE = 0.0, 2300e6, 2.5e3
N_GRILLE = int(round((GRILLE_MAX - GRILLE_MIN) / PAS_GRILLE)) + 1
TRANCHES = np.arange(UTILE, GRILLE_MAX, PAS_TRANCHE)
NFFT = 2048                   # ~1,2 kHz par point
LECTURE = 65536               # 27 ms de signal par tranche (32 spectres moyennés)
JETE = 16384                  # échantillons jetés après un saut (temps que la clé se cale)
SEUIL_DB = 8.0                # une émission dépasse le fond d'au moins 8 dB
VOISINS = 11                  # fond de bruit : minimum sur ±11 tranches (±20 MHz)
AIDE_S = 20.0                 # une clé aide ailleurs si une tranche y attend 20 s de plus


# =========================================================================== clés
class CleRTL:
    """Clé RTL-SDR en lectures courtes : un saut, quelques ms jetées, 27 ms lues."""

    def __init__(self, materiel, gain_db=30.0):
        from rtlsdr import RtlSdr
        self.sdr = RtlSdr(device_index=materiel.index)
        self.sdr.sample_rate = DEBIT
        gains = [g / 10 for g in self.sdr.get_gains()]
        self.sdr.gain = min(gains, key=lambda g: abs(g - gain_db))   # fixe : niveaux comparables d'un saut à l'autre
        nom, plages = TUNERS.get(self.sdr.get_tuner_type(), ("tuner inconnu", []))
        materiel.infos["tuner"] = nom
        if not materiel.plages:              # sinon : plages réglées à la main par l'utilisateur
            materiel.plages = list(plages)

    def mesurer(self, fc):
        self.sdr.center_freq = fc
        # une seule lecture de taille fixe (deux tailles différentes provoquaient des « short read »),
        # dont on jette le début, lu pendant que la clé se calait sur la nouvelle fréquence
        return self.sdr.read_samples(JETE + LECTURE)[JETE:].astype(np.complex64)

    def fermer(self):
        self.sdr.close()


class CleSimulee:
    """Clé fictive qui « reçoit » une liste d'émissions : pour essayer le programme sans matériel."""

    def __init__(self, air, graine=0, pente_db=10.0, pause=0.05):
        self.air, self.pause = air, pause
        self.rng = np.random.default_rng(graine)
        self.f = np.fft.fftfreq(LECTURE, 1 / DEBIT)
        self.pente = 10 ** (-(self.f / DEBIT) * pente_db / 20)   # fond penché, comme une vraie clé

    def mesurer(self, fc):
        r = self.rng
        x = r.standard_normal(LECTURE) + 1j * r.standard_normal(LECTURE)
        for fe, largeur, niv_db, presence in self.air:
            off = fe - fc
            if abs(off) - largeur / 2 > DEBIT / 2 or (presence < 1 and r.random() > presence):
                continue                    # hors de la capture (une émission plus large en garde la partie visible)
            m = np.abs(self.f - off) <= max(largeur / 2, DEBIT / LECTURE)
            x[m] += 10 ** (niv_db / 20) * (r.standard_normal(m.sum()) + 1j * r.standard_normal(m.sum()))
        if self.pause:
            time.sleep(self.pause)
        return np.fft.ifft(x * self.pente).astype(np.complex64)

    def fermer(self):
        pass


AIR_SIMULE = (                               # (fréquence, largeur, dB au-dessus du bruit, présence)
    [(f * 1e6, 180e3, 30, 1.0) for f in (88.7, 89.7, 91.7, 94.5, 96.9, 100.5, 105.9, 106.8)]
    + [(202.928e6, 1.536e6, 20, 1.0), (225.648e6, 1.536e6, 18, 1.0),          # DAB+
       (490e6, 7.6e6, 16, 1.0), (586e6, 7.6e6, 16, 1.0),                      # TNT
       (118.7e6, 8e3, 25, 0.3), (156.8e6, 16e3, 25, 0.2),                     # aviation, marine
       (446.00625e6, 11e3, 25, 0.25), (466.025e6, 12e3, 22, 0.15),            # PMR446, radiomessagerie
       (433.92e6, 30e3, 20, 0.1), (868.3e6, 120e3, 15, 0.2)]                  # objets
    + [(f * 1e6, 200e3, 22, 1.0) for f in (940.2, 945.4, 950.6)]              # mobile 900 relais
    + [(1090e6, 1.5e6, 12, 0.5)])                                              # ADS-B


# =========================================================================== analyse d'une tranche
class Analyseur:
    """Spectre d'une tranche, débarrassé de la forme propre à la clé (sa pente de ~10 dB)."""

    def __init__(self):
        self.fen = signal.windows.blackmanharris(NFFT).astype(np.float32)
        f = (np.arange(NFFT) - NFFT // 2) * DEBIT / NFFT
        self.garde = np.abs(f) <= UTILE
        self.f = f[self.garde]
        self.formes = deque(maxlen=60)
        self.forme = None
        self.n = 0

    def niveaux(self, iq):
        """dB corrigés de la forme de la clé, ou None tant que cette forme n'est pas apprise."""
        n = len(iq) // NFFT
        p = np.mean(np.abs(np.fft.fft(iq[:n * NFFT].reshape(n, NFFT) * self.fen, axis=1)) ** 2, axis=0)
        db = 10 * np.log10(np.fft.fftshift(p)[self.garde] + 1e-20)
        # la forme de la clé est la même à toutes les fréquences : la médiane sur beaucoup de tranches
        # la révèle (les émissions tombent chaque fois ailleurs et disparaissent de la médiane)
        self.formes.append(db - np.median(db))
        self.n += 1
        if self.n % (5 if self.n < 60 else 50) == 0:    # vite au début, puis de temps en temps : elle bouge peu
            self.forme = uniform_filter1d(np.median(np.array(self.formes), axis=0), 31, mode="nearest")
        return None if self.forme is None else db - self.forme


@dataclass
class Detection:
    centre: float
    largeur: float
    niveau: float
    coupee: bool                              # touche le bord de la tranche : une partie d'un signal plus large
    debut: float
    fin: float


def detecter(f, niv, seuil=SEUIL_DB, trou=3):
    """Émissions d'une tranche : groupes de points au-dessus du seuil (trous de ≤ 3 points tolérés).

    Le spectre est d'abord lissé sur ~8 kHz : un signal large et faible (relais de téléphonie) frôle le
    seuil point par point et sortirait en dizaines de morceaux ; lissé, il reste d'un seul tenant.
    Un groupe n'est gardé que si un point au moins dépasse vraiment le seuil.
    """
    lisse = uniform_filter1d(niv, 7)
    idx = np.nonzero(lisse > seuil - 2)[0]
    if len(idx) == 0:
        return []
    pas = f[1] - f[0]
    res = []
    for g in np.split(idx, np.nonzero(np.diff(idx) > trou + 1)[0] + 1):
        i0, i1 = g[0], g[-1]
        seg = niv[i0:i1 + 1]
        if seg.max() <= seuil:
            continue
        poids = 10 ** (seg / 10)
        res.append(Detection(float(np.sum(f[i0:i1 + 1] * poids) / poids.sum()), float(f[i1] - f[i0] + pas),
                             float(seg.max()), bool(i0 <= 1 or i1 >= len(f) - 2), float(f[i0]), float(f[i1] + pas)))
    return res


# =========================================================================== état partagé
class Etat:
    """Ce que les clés ont vu : niveaux sur toute la grille, fonds de bruit par clé et par tranche."""

    def __init__(self):
        self.lock = threading.Lock()
        self.niveaux = np.full(N_GRILLE, np.nan, np.float32)   # dB au-dessus du fond, dernière lecture
        self.fonds = {}

    def ecrire(self, cle, t, f_abs, db, plages):
        """Range une tranche lue ; renvoie (fréquences, dB au-dessus du fond) des points dans les plages de la clé."""
        k10 = len(db) // 10
        p10 = np.partition(db, k10)[k10]                 # 10ᵉ centile, sans tri complet
        with self.lock:
            fonds = self.fonds.setdefault(cle, np.full(len(TRANCHES), np.nan))
            fonds[t] = p10
            # fond = minimum des voisines : un signal plus large qu'une tranche (TNT, DAB) en ressort
            fond = np.nanmin(fonds[max(0, t - VOISINS):t + VOISINS + 1])
        niv = db - fond
        dans = np.zeros(len(f_abs), bool)
        for a, b in plages:
            dans |= (f_abs >= a) & (f_abs <= b)
        f_abs, niv = f_abs[dans], niv[dans]
        if len(f_abs):
            idx = np.round((f_abs - GRILLE_MIN) / PAS_GRILLE).astype(int)
            u, debuts = np.unique(idx, return_index=True)
            with self.lock:
                self.niveaux[u] = np.maximum.reduceat(niv, debuts)
        return f_abs, niv


# =========================================================================== ordonnancement
class Ordonnanceur:
    def __init__(self):
        self.lock = threading.Lock()
        self.dernier = np.zeros(len(TRANCHES))             # 0 : jamais lue
        self.en_cours = np.zeros(len(TRANCHES), bool)
        self.eligible, self.prefere, self.position = [], [], []

    def configurer(self, postes):
        """postes : [(plages, antenne, accord)] des clés actives, dans l'ordre de leurs numéros."""
        elig, qual = [], []
        for plages, antenne, accord in postes:
            e = np.zeros(len(TRANCHES), bool)
            for a, b in plages:                            # au moins les 2/3 de la tranche dans la plage
                e |= (TRANCHES - UTILE >= a - 0.6e6) & (TRANCHES + UTILE <= b + 0.6e6)
            elig.append(e)
            qual.append(qualite_antenne(antenne, TRANCHES, accord))
        meilleure = np.max([q * e for q, e in zip(qual, elig)], axis=0) if postes else np.zeros(len(TRANCHES))
        with self.lock:
            self.eligible = elig
            self.prefere = [e & (q >= 0.8 * meilleure) for e, q in zip(elig, qual)]
            # chaque clé démarre à sa part de la bande (à mi-bande pour deux clés), puis poursuit son balayage
            self.position = []
            for k, p in enumerate(self.prefere):
                ts = np.nonzero(p)[0]
                self.position.append(int(ts[len(ts) * k // len(postes)]) - 1 if len(ts) else -1)

    def _suivante(self, k, candidats):
        """Parmi les tranches les plus anciennes (à 1 s près), la première après la position de la clé."""
        ages = self.dernier[candidats]
        proches = candidats[ages <= ages.min() + 1.0]
        t = proches[np.argmin((proches - self.position[k] - 1) % len(TRANCHES))]
        return t

    def couverte(self):
        """Tranches qu'au moins une clé active sait capter."""
        return np.any(self.eligible, axis=0) if self.eligible else np.zeros(len(TRANCHES), bool)

    def prendre(self, k):
        with self.lock:
            if k >= len(self.eligible):
                return None
            libres = ~self.en_cours
            pref = np.nonzero(self.prefere[k] & libres)[0]
            elig = np.nonzero(self.eligible[k] & libres)[0]
            if len(elig) == 0:
                return None
            t = self._suivante(k, elig)
            if len(pref):
                tp = self._suivante(k, pref)
                if self.dernier[t] >= self.dernier[tp] - AIDE_S:   # rien n'attend beaucoup plus ailleurs
                    t = tp
            self.en_cours[t] = True
            self.position[k] = int(t)
            return int(t)

    def rendre(self, t, quand):
        with self.lock:
            self.en_cours[t] = False
            self.dernier[t] = quand

    def plus_vieille(self, maintenant):
        """Âge (s) de la tranche couverte la plus anciennement lue : le temps d'un tour complet."""
        c = self.couverte() & (self.dernier > 0)
        return float(maintenant - self.dernier[c].min()) if c.any() else None


# =========================================================================== registre des émissions
@dataclass
class Emission:
    f: float
    largeur: float
    niveau: float
    premiere: float
    derniere: float
    vu: int = 1
    visites: int = 1

    @property
    def debut(self):
        return self.f - self.largeur / 2

    @property
    def fin(self):
        return self.f + self.largeur / 2

    @property
    def presence(self):
        return min(1.0, self.vu / max(1, self.visites))


class Registre:
    """Toutes les émissions repérées, avec leur présence (part des passages où on les a vues)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.emissions = []                    # triées par fréquence
        self._fs = []

    def _ranger(self):
        self.emissions.sort(key=lambda e: e.f)
        self._fs = [e.f for e in self.emissions]

    def _proches(self, a, b, marge=5e6):
        i, j = bisect.bisect_left(self._fs, a - marge), bisect.bisect_right(self._fs, b + marge)
        return [e for e in self.emissions[i:j] if e.debut < b and e.fin > a]

    def observer(self, fmin, fmax, detections, quand):
        with self.lock:
            for e in self._proches(fmin, fmax):            # tout ce qui chevauche la tranche a été « visité »
                e.visites += 1
            nouvelles, vues = [], set()
            for d in detections:
                if d.coupee:                               # morceau d'un signal large : on réunit
                    lies = self._proches(d.debut, d.fin)
                    if lies:
                        a = min([d.debut] + [e.debut for e in lies])
                        b = max([d.fin] + [e.fin for e in lies])
                        garde = max(lies, key=lambda e: e.visites)
                        for e in lies:
                            if e is not garde:
                                self.emissions.remove(e)
                                garde.premiere = min(garde.premiere, e.premiere)
                        garde.f, garde.largeur = (a + b) / 2, b - a
                        self._ranger()
                        cible = garde
                    else:
                        cible = None
                else:
                    i = bisect.bisect_left(self._fs, d.centre)
                    candidats = self.emissions[max(0, i - 3):i + 3] + self._proches(d.centre - 1, d.centre + 1)
                    cible = min((e for e in candidats
                                 if abs(e.f - d.centre) < max(5e3, 0.3 * max(e.largeur, d.largeur))),
                                key=lambda e: abs(e.f - d.centre), default=None)
                    if cible is not None and 0.5 < d.largeur / cible.largeur < 2:
                        cible.f = 0.8 * cible.f + 0.2 * d.centre
                        cible.largeur = 0.8 * cible.largeur + 0.2 * d.largeur
                if cible is None:
                    nouvelles.append(Emission(d.centre, d.largeur, d.niveau, quand, quand))
                    continue
                if id(cible) not in vues:              # une fois par passage, même si plusieurs morceaux
                    vues.add(id(cible))
                    cible.vu += 1
                cible.niveau = max(d.niveau, 0.9 * cible.niveau + 0.1 * d.niveau)
                cible.derniere = quand
            self.emissions += nouvelles
            self._ranger()

    def copie(self):
        with self.lock:
            return [copy.copy(e) for e in self.emissions]     # copie simple : asdict() était trop lent

    # ---- sauvegarde : une connexion, utilisée par un seul fil (celui de la fenêtre)
    def sauver(self, chemin):
        lignes = [tuple(asdict(e).values()) for e in self.copie()]
        with sqlite3.connect(chemin) as db:
            db.execute("CREATE TABLE IF NOT EXISTS emissions (f REAL, largeur REAL, niveau REAL, premiere REAL,"
                       " derniere REAL, vu INTEGER, visites INTEGER)")
            db.execute("DELETE FROM emissions")
            db.executemany("INSERT INTO emissions VALUES (?, ?, ?, ?, ?, ?, ?)", lignes)

    def charger(self, chemin):
        try:
            with sqlite3.connect(chemin) as db:
                lignes = db.execute("SELECT f, largeur, niveau, premiere, derniere, vu, visites FROM emissions")
                with self.lock:
                    self.emissions = [Emission(*l) for l in lignes]
                    self._ranger()
        except sqlite3.Error:
            pass                                   # pas encore de base : on part de zéro


# =========================================================================== une clé au travail
class Travailleur(threading.Thread):
    def __init__(self, k, cle, materiel, ordonnanceur, etat, registre):
        super().__init__(daemon=True)
        self.k, self.cle, self.materiel = k, cle, materiel
        self.ordo, self.etat, self.registre = ordonnanceur, etat, registre
        self.marche = True
        self.freq, self.sauts, self.debut, self.erreur = None, 0, time.monotonic(), None

    def sauts_par_s(self):
        return self.sauts / max(1e-3, time.monotonic() - self.debut)

    def run(self):
        an = Analyseur()
        echecs = 0
        while self.marche:
            t = self.ordo.prendre(self.k)
            if t is None:
                time.sleep(0.2)
                continue
            fc = TRANCHES[t]
            try:
                iq = self.cle.mesurer(fc)
                echecs = 0
            except Exception as e:                     # un raté USB passe ; cinq d'affilée : clé perdue
                echecs += 1
                if echecs >= 5:
                    self.erreur = str(e)
                    return
                continue
            finally:
                self.ordo.rendre(t, time.monotonic())
            self.freq, self.sauts = fc, self.sauts + 1
            db = an.niveaux(iq - iq.mean())            # - moyenne : efface la raie centrale de la clé
            if db is None:
                continue
            f, niv = self.etat.ecrire(self.materiel.cle, t, fc + an.f, db, self.materiel.plages)
            if len(f):
                self.registre.observer(f[0], f[-1], detecter(f, niv), time.time())
