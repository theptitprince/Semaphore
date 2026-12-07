# Sémaphore, par ETDEL — https://github.com/theptitprince/Semaphore
# Copyright (C) 2026 ETDEL · Licence GPL-3.0-or-later (voir les fichiers LICENSE et NOTICE)
"""Traitement du signal : détection d'activité, extraction d'un canal, démodulation,
reconnaissance automatique de la modulation."""

from collections import Counter, deque

import numpy as np
from scipy import signal

FS = 2_400_000          # échantillonnage de la clé (éch/s)
BLOC = 240_000          # 0,1 s de signal par bloc
FS_AUDIO = 48_000
DEC1, DEC2 = 10, 5      # 2,4 M -> 240 k -> 48 k
MODES = ("AM", "FM", "USB", "LSB")
_DEUX_PI = 2 * np.pi


def niveaux_relatifs(iq, fc, fen, demi=0.9e6, fs=FS):
    """Spectre d'une capture en dB au-dessus du bruit local : (fréquences absolues, niveaux).

    Le fond de bruit de la clé penche d'un bord à l'autre de la capture : il est mesuré par
    tranches de ~100 kHz et retranché, sinon un panorama de plusieurs captures ferait des dents de scie.
    """
    nfft = len(fen)
    n = len(iq) // nfft
    p = np.fft.fftshift(np.mean(np.abs(np.fft.fft(iq[:n * nfft].reshape(n, nfft) * fen, axis=1)) ** 2, axis=0))
    f = (np.arange(nfft) - nfft // 2) * fs / nfft
    garde = np.abs(f) <= demi
    db, f = 10 * np.log10(p[garde] + 1e-20), f[garde]
    tranches = np.array_split(np.arange(len(db)), max(1, round(2 * demi / 100e3)))
    fond = np.interp(f, [f[t].mean() for t in tranches], [np.median(db[t]) for t in tranches])
    return fc + f, db - fond


class Detecteur:
    """Mesure la puissance de chaque canal par rapport au bruit de fond."""

    def __init__(self, freqs_hz, fc, fs=FS, nfft=4096, demi_largeur=3000):
        self.nfft = nfft
        self.fenetre = signal.windows.blackmanharris(nfft).astype(np.float32)
        f = (np.arange(nfft) - nfft // 2) * fs / nfft
        self.idx = [np.nonzero(np.abs(f - (fk - fc)) <= demi_largeur)[0] for fk in freqs_hz]
        # Bruit : zone utile de la capture, hors bords (filtre de la clé) et hors raie centrale.
        self.bins_bruit = np.nonzero((np.abs(f) < 0.85 * fs / 2) & (np.abs(f) > 2000))[0]
        # Le fond de bruit de la clé penche (~10 dB d'un bord à l'autre) : on le mesure par
        # tranches de ~100 kHz et chaque canal est comparé au bruit de sa tranche.
        self.tranches = np.array_split(self.bins_bruit, round(len(self.bins_bruit) * fs / nfft / 100e3))
        self.f_tranches = np.array([f[t].mean() for t in self.tranches])
        self.f_canaux = np.asarray(freqs_hz, float) - fc
        n = len(freqs_hz)
        self.actif = np.zeros(n, bool)
        self.dernier = np.full(n, -1e9)
        self.seuil_db = 8.0
        self.hysteresis_db = 3.0
        self.maintien_s = 1.5   # garde le voyant allumé pendant les pauses de la voix

    def spectre(self, iq):
        n = len(iq) // self.nfft
        tr = iq[: n * self.nfft].reshape(n, self.nfft) * self.fenetre
        psd = np.mean(np.abs(np.fft.fft(tr, axis=1)) ** 2, axis=0)
        return np.fft.fftshift(psd)

    def analyser(self, iq, t):
        """Renvoie (niveaux en dB au-dessus du bruit, canaux actifs)."""
        psd = self.spectre(iq)
        bruits = np.array([np.median(psd[t]) for t in self.tranches])
        bruit = np.interp(self.f_canaux, self.f_tranches, bruits) + 1e-30
        niv = np.array([psd[i].mean() for i in self.idx]) / bruit
        niv_db = 10 * np.log10(np.maximum(niv, 1e-12))
        franchi = niv_db >= self.seuil_db
        tenu = self.actif & (niv_db >= self.seuil_db - self.hysteresis_db)
        self.dernier[franchi | tenu] = t
        self.actif = (t - self.dernier) <= self.maintien_s
        return niv_db, self.actif.copy()


class Demodulateur:
    """Extrait un canal de la capture large et le démodule."""

    def __init__(self, fs=FS):
        self.fs = fs
        self.sos1 = signal.butter(6, 20e3, fs=fs, output="sos")
        self.sos2 = signal.butter(8, 8e3, fs=fs / DEC1, output="sos")
        self.sos_canal = signal.butter(8, 4500, fs=FS_AUDIO, output="sos")
        self.sos_blu = signal.butter(8, 1350, fs=FS_AUDIO, output="sos")
        self.sos_audio = signal.butter(4, [250, 3000], btype="band", fs=FS_AUDIO, output="sos")
        self.reinit(0.0)

    @staticmethod
    def _zi(sos, cplx=True):
        return np.zeros((sos.shape[0], 2), complex if cplx else float)

    def reinit(self, decalage_hz):
        self.decalage = decalage_hz
        self.phase = 0.0
        self.ph_blu = 0.0
        self.z1, self.z2 = self._zi(self.sos1), self._zi(self.sos2)
        self.zc, self.zb = self._zi(self.sos_canal), self._zi(self.sos_blu)
        self.za = self._zi(self.sos_audio, cplx=False)
        self.prec = 1 + 0j
        self.niveau_agc = 1e-3
        self.gain_prec = 1.0
        self.y2 = np.zeros(0, complex)
        self.hist = deque(maxlen=5)         # 5 blocs = 0,5 s pour la reconnaissance
        self.votes = deque(maxlen=5)
        self.n_blocs = 0
        self.mode_auto = None

    # --- extraction du canal -------------------------------------------------
    def canaliser(self, iq):
        """Ramène le canal en bande de base à 48 kéch/s (signal complexe)."""
        n = len(iq)
        w = -_DEUX_PI * self.decalage / self.fs
        x = iq * np.exp(1j * (self.phase + w * np.arange(n)))
        self.phase = (self.phase + w * n) % _DEUX_PI
        y, self.z1 = signal.sosfilt(self.sos1, x, zi=self.z1)
        y = y[::DEC1]
        y, self.z2 = signal.sosfilt(self.sos2, y, zi=self.z2)
        self.y2 = y[::DEC2]
        self.hist.append(self.y2)
        self.n_blocs += 1
        if self.n_blocs % 3 == 0:
            m = classer(np.concatenate(self.hist), self.sos_canal)
            if m:
                self.votes.append(m)
                self.mode_auto = Counter(self.votes).most_common(1)[0][0]
        return self.y2

    # --- démodulation --------------------------------------------------------
    def demoduler(self, mode):
        y2 = self.y2
        if mode in ("USB", "LSB"):
            s = 1 if mode == "USB" else -1
            # Décale la voix (300-3000 Hz d'un côté) autour de 0, filtre, puis remet en place.
            w = -s * _DEUX_PI * 1650 / FS_AUDIO
            dec = np.exp(1j * (self.ph_blu + w * np.arange(len(y2))))
            self.ph_blu = (self.ph_blu + w * len(y2)) % _DEUX_PI
            u, self.zb = signal.sosfilt(self.sos_blu, y2 * dec, zi=self.zb)
            a = np.real(u * np.conj(dec))
        else:
            xc, self.zc = signal.sosfilt(self.sos_canal, y2, zi=self.zc)
            if mode == "FM":
                prev = np.concatenate(([self.prec], xc[:-1]))
                self.prec = xc[-1]
                a = np.angle(xc * np.conj(prev)) / (_DEUX_PI * 2000 / FS_AUDIO)
            else:  # AM
                a = np.abs(xc)
        a, self.za = signal.sosfilt(self.sos_audio, a, zi=self.za)
        return self._agc(a).astype(np.float32)

    def _agc(self, a, taille=480, cible=0.25, gmax=5000.0):
        n = len(a) // taille * taille
        a = a[:n]
        rms = np.sqrt(np.mean(a.reshape(-1, taille) ** 2, axis=1))
        gains = np.empty(len(rms))
        for i, r in enumerate(rms):
            if r > self.niveau_agc:
                self.niveau_agc = 0.5 * self.niveau_agc + 0.5 * r      # attaque rapide
            else:
                self.niveau_agc = max(self.niveau_agc * 0.985, 1e-7)    # retour lent
            gains[i] = min(cible / self.niveau_agc, gmax)
        # Rampe linéaire d'un gain au suivant, pour éviter les claquements.
        debut = np.concatenate(([self.gain_prec], gains[:-1]))
        rampe = np.linspace(0, 1, taille, endpoint=False)
        g = (debut[:, None] + (gains - debut)[:, None] * rampe).ravel()
        self.gain_prec = gains[-1]
        return np.clip(a * g, -1, 1)


def classer(x, sos_canal, fs=FS_AUDIO):
    """Devine la modulation d'un canal en bande de base (≈0,5 s de signal).

    - BLU : toute l'énergie vocale d'un seul côté de la porteuse (USB au-dessus, LSB en dessous).
    - AM  : porteuse nette au centre et enveloppe qui varie avec la voix.
    - FM  : enveloppe constante, spectre symétrique.
    Renvoie None si le signal est trop faible pour trancher.
    """
    f, p = signal.welch(x, fs=fs, nperseg=1024, return_onesided=False, detrend=False)
    gauche = np.median(p[(f > -7000) & (f < -5000)])
    droite = np.median(p[(f > 5000) & (f < 7000)])
    bruit = min(gauche, droite)          # un canal voisin fort ne pollue qu'un côté
    sig = np.maximum(p - bruit, 0)
    c = np.abs(f) < 150
    pos = (f >= 300) & (f <= 3000)
    neg = (f <= -300) & (f >= -3000)
    pc, pp, pm = sig[c].sum(), sig[pos].sum(), sig[neg].sum()
    tot = pc + pp + pm
    bruit_tot = bruit * (c.sum() + pos.sum() + neg.sum())
    snr = tot / (bruit_tot + 1e-30)
    if snr < 1.0:
        return None
    asym = 10 * np.log10((pp + 1e-30) / (pm + 1e-30))
    if pc < 0.3 * tot and abs(asym) > 6:
        return "USB" if asym > 0 else "LSB"
    if snr > 10:
        # L'AM fait varier l'amplitude, la FM fait varier la phase : on compare les deux.
        # Le bruit pèse autant sur l'une que sur l'autre, la comparaison reste juste.
        xc = signal.sosfilt(sos_canal, x)[500:]
        var_ampl = np.std(np.log(np.abs(xc) + 1e-30))
        var_phase = np.std(signal.detrend(np.unwrap(np.angle(xc))))  # tendance = décalage de fréquence
        return "AM" if var_ampl > var_phase else "FM"
    return "AM" if pc > 0.3 * tot else "FM"
