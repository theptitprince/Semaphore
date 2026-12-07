# Sémaphore, par ETDEL — https://github.com/theptitprince/Semaphore
# Copyright (C) 2026 ETDEL · Licence GPL-3.0-or-later (voir les fichiers LICENSE et NOTICE)
"""Décodeur RDS (Radio Data System) : nom de la station, texte, type de programme, infos trafic, alarme.

Le RDS est une sous-porteuse à 57 kHz dans le signal FM démodulé (« MPX »), modulée en phase
à 1187,5 bit/s (codage biphase et différentiel). Les bits forment des blocs de 26 bits
(16 de données + 10 de contrôle) groupés par quatre : A, B, C (ou C'), D.
"""

import numpy as np
from scipy import signal

DEBIT = 1187.5
POLY = 0x5B9                                    # x¹⁰ + x⁸ + x⁷ + x⁵ + x⁴ + x³ + 1
OFFSETS = {"A": 252, "B": 408, "C": 360, "C'": 848, "D": 436}   # mots de décalage (norme RDS)
RANG = {"A": 0, "B": 1, "C": 2, "C'": 2, "D": 3}
SUIVANT = {"A": "B", "B": "C", "C": "D", "C'": "D", "D": "A"}

PTY = ["", "Infos", "Actualité", "Service", "Sport", "Éducation", "Fiction", "Culture", "Sciences",
       "Divers", "Pop", "Rock", "Variétés", "Classique léger", "Classique", "Autre musique", "Météo",
       "Économie", "Enfants", "Société", "Religion", "Ligne ouverte", "Voyages", "Loisirs", "Jazz",
       "Country", "Musique nationale", "Rétro", "Folk", "Documentaire", "TEST ALARME", "ALARME"]
# caractères accentués du jeu RDS (0x80 à 0x9B) ; le reste en dessous de 0x7F est de l'ASCII
_ACCENTS = "áàéèíìóòúùÑÇŞß¡Ĳâäêëîïôöûüñç"


def syndrome(x, n):
    """Reste de x·x¹⁰ modulo le polynôme RDS (x sur n bits)."""
    reg = 0
    for i in range(n, 0, -1):
        reg = (reg << 1) | ((x >> (i - 1)) & 1)
        if reg & 0x400:
            reg ^= POLY
    for _ in range(10):
        reg <<= 1
        if reg & 0x400:
            reg ^= POLY
    return reg & 0x3FF


SYNDROMES = {syndrome(o, 26): t for t, o in OFFSETS.items()}   # syndrome d'un bloc juste → son type


def caractere(c):
    if 0x20 <= c < 0x7F:
        return chr(c)
    if 0x80 <= c < 0x80 + len(_ACCENTS):
        return _ACCENTS[c - 0x80]
    return " "


class DecodeurRDS:
    """Reçoit le MPX (sortie du discriminateur FM, avant désaccentuation) par blocs."""

    def __init__(self, fs=240_000):
        self.fs = fs
        self.T = fs / DEBIT                     # échantillons par bit (non entier : 202,1 à 240 kHz)
        self.sos = signal.butter(6, 2400, fs=fs, output="sos")
        L = int(round(self.T))
        self.h = np.r_[np.ones(L // 2), -np.ones(L - L // 2)]   # un bit biphase : + puis −
        self.reinit()

    def reinit(self):
        """À appeler à chaque changement de station."""
        self.z = np.zeros((self.sos.shape[0], 2), complex)
        self.ph = 0.0
        self.theta = None
        self.queue = np.zeros(len(self.h) - 1)
        self.abs = 0                            # index absolu du prochain échantillon reçu
        self.Y, self.Y0 = np.zeros(0), 0        # sortie du filtre adapté et index absolu de Y[0]
        self.prochain = None                    # index absolu (réel) du début du prochain bit
        self.prec = 0
        self.reg, self.nbits = 0, 0
        self.attendu, self.cpt, self.rates = None, 0, 0
        self.candidats = []                     # (position, type) des blocs justes trouvés hors synchro
        self.groupe = {}
        self.blocs_ok = 0
        self.ps, self.rt = [" "] * 8, [" "] * 64
        self.vu = {}                            # segments de texte vus une fois (acceptés à la 2ᵉ)
        self.ab = None
        self.infos = {"synchro": False, "pi": "", "ps": "", "rt": "", "pty": "", "tp": False, "ta": False,
                      "alarme": False}
        self._publie = None

    # ------------------------------------------------------------------ signal → bits
    def traiter(self, mpx):
        """Traite un bloc ; renvoie les infos si elles ont changé, sinon None."""
        n = len(mpx)
        w = 2 * np.pi * 57_000 / self.fs
        m = mpx * np.exp(-1j * (self.ph + w * np.arange(n)))
        self.ph = (self.ph + w * n) % (2 * np.pi)
        z, self.z = signal.sosfilt(self.sos, m, zi=self.z)
        # phase de la sous-porteuse : le carré efface la modulation (±1) ; ambiguïté de π levée
        # en restant proche de l'estimation précédente (et le codage différentiel s'en moque)
        th = 0.5 * np.angle(np.sum(z * z))
        if self.theta is not None and abs(np.angle(np.exp(1j * (th - self.theta)))) > np.pi / 2:
            th += np.pi
        self.theta = th
        r = np.real(z * np.exp(-1j * th))
        plein = np.concatenate((self.queue, r))
        self.queue = plein[-(len(self.h) - 1):]
        y = np.convolve(plein, self.h[::-1], "valid")   # y[i] : un bit qui commencerait là
        debut = self.abs - len(self.h) + 1
        self.abs += n
        if len(self.Y) == 0:
            self.Y0 = debut
        self.Y = np.concatenate((self.Y, y))
        garde = int(0.6 * self.fs)
        if len(self.Y) > garde:
            self.Y0 += len(self.Y) - garde
            self.Y = self.Y[-garde:]
        if len(self.Y) >= int(0.5 * self.fs):   # rythme des bits estimé sur ≥ 0,5 s
            self._bits()
        return self._publier()

    def _bits(self):
        k = np.arange(int((len(self.Y) - self.T) // self.T))
        decalages = np.arange(0, self.T, 2.0)
        energie = [np.mean(np.abs(self.Y[(o + k * self.T).astype(int)])) for o in decalages]
        grille = (self.Y0 + decalages[int(np.argmax(energie))]) % self.T
        if self.prochain is None:
            self.prochain = self.Y0 + (grille - self.Y0) % self.T
        else:                                   # recalage sur la grille estimée
            self.prochain -= (self.prochain - grille + self.T / 2) % self.T - self.T / 2
        fin = self.Y0 + len(self.Y)
        while self.prochain + 1 < fin:
            i = int(round(self.prochain - self.Y0))
            if i >= 0:
                b = 1 if self.Y[i] > 0 else 0
                self._bit(b ^ self.prec)        # décodage différentiel
                self.prec = b
            self.prochain += self.T

    # ------------------------------------------------------------------ bits → blocs
    def _bit(self, d):
        self.reg = ((self.reg << 1) | d) & 0x3FFFFFF
        self.nbits += 1
        if self.attendu is None:
            self._chercher_synchro()
            return
        self.cpt += 1
        if self.cpt < 26:
            return
        self.cpt = 0
        attendu = self.attendu
        donnee, controle = self.reg >> 10, self.reg & 0x3FF
        s = syndrome(donnee, 16)
        juste = next((t for t in ((attendu, "C'") if attendu == "C" else (attendu,))
                      if s ^ OFFSETS[t] == controle), None)
        self.attendu = SUIVANT[attendu]
        if juste:
            self.rates = 0
            self._bloc(juste, donnee)
        else:
            self.rates += 1
            self.groupe = {}
            if self.rates >= 10:                # trop d'erreurs d'affilée : synchro perdue
                self.attendu, self.candidats = None, []
                self.infos["synchro"] = False

    def _chercher_synchro(self):
        """Un bloc juste au hasard arrive ~6 fois/s : on exige un 2ᵉ bloc à la bonne distance et du bon type."""
        t = SYNDROMES.get(syndrome(self.reg, 26))
        if not t:
            return
        for pos, t0 in self.candidats:
            ecart = self.nbits - pos
            if ecart % 26 == 0 and 0 < ecart <= 104 and (RANG[t] - RANG[t0]) % 4 == (ecart // 26) % 4:
                self.attendu, self.cpt, self.rates = SUIVANT[t], 0, 0
                self.infos["synchro"] = True
                self._bloc(t, self.reg >> 10)
                return
        self.candidats = [(p, x) for p, x in self.candidats if self.nbits - p < 104] + [(self.nbits, t)]

    # ------------------------------------------------------------------ blocs → informations
    def _bloc(self, t, donnee):
        self.blocs_ok += 1
        if t == "A":
            self.groupe = {"A": donnee}
            return
        self.groupe[t] = donnee
        if t == "D" and "B" in self.groupe:
            self._groupe(self.groupe)
            self.groupe = {}

    def _texte(self, nom, pos, car):
        cle = (nom, pos)
        if self.vu.get(cle) == car:             # même segment reçu deux fois : on l'accepte
            getattr(self, nom)[pos:pos + len(car)] = car
        self.vu[cle] = car

    def _groupe(self, g):
        B, D = g["B"], g["D"]
        typ, version = B >> 12, (B >> 11) & 1
        pi = g.get("A", g.get("C'"))
        if pi is not None:
            self.infos["pi"] = f"{pi:04X}"
        pty = (B >> 5) & 0x1F
        self.infos.update(tp=bool((B >> 10) & 1), pty=PTY[pty], alarme=pty >= 30)
        if typ == 0:                            # nom de la station, 2 caractères par groupe
            self.infos["ta"] = bool((B >> 4) & 1)
            self._texte("ps", 2 * (B & 3), [caractere(D >> 8), caractere(D & 0xFF)])
            self.infos["ps"] = "".join(self.ps)
        elif typ == 2:                          # texte : 4 caractères (2A) ou 2 (2B) par groupe
            ab = (B >> 4) & 1
            if ab != self.ab:                   # nouveau texte annoncé : on efface l'ancien
                self.ab, self.rt = ab, [" "] * 64
                self.vu = {k: v for k, v in self.vu.items() if k[0] != "rt"}
            adr = B & 0xF
            if version == 0 and "C" in g:
                C = g["C"]
                car = [caractere(C >> 8), caractere(C & 0xFF), caractere(D >> 8), caractere(D & 0xFF)]
                self._texte("rt", 4 * adr, car)
            elif version == 1:
                self._texte("rt", 2 * adr, [caractere(D >> 8), caractere(D & 0xFF)])
            texte = "".join(self.rt)
            self.infos["rt"] = texte.split("\r")[0].strip()

    def _publier(self):
        etat = tuple(sorted(self.infos.items()))
        if etat == self._publie:
            return None
        self._publie = etat
        return dict(self.infos)
