# Sémaphore, par ETDEL — https://github.com/theptitprince/Semaphore
# Copyright (C) 2026 ETDEL · Licence GPL-3.0-or-later (voir les fichiers LICENSE et NOTICE)
"""Sources d'échantillons IQ : la clé RTL-SDR, ou un simulateur de trafic CB."""

import queue
import threading
import time

import numpy as np
from scipy import signal

from .dsp import BLOC, FS, FS_AUDIO


def lister_cles():
    """[(index, série, nom affiché)] des clés RTL-SDR branchées ; une clé ouverte ailleurs est dite occupée."""
    import ctypes
    try:
        from rtlsdr.librtlsdr import librtlsdr
        n = librtlsdr.rtlsdr_get_device_count()
    except Exception:                           # bibliothèque absente
        return []
    cles = []
    for i in range(n):
        m, p, s = ((ctypes.c_ubyte * 256)() for _ in range(3))
        if librtlsdr.rtlsdr_get_device_usb_strings(i, m, p, s) == 0:
            serie = bytes(s).split(b"\0")[0].decode(errors="replace")
            cles.append((i, serie, f"Clé {i + 1} — n° {serie}"))
        else:
            cles.append((i, "", f"Clé {i + 1} — occupée par un autre programme"))
    return cles


def index_cle(serie, cles):
    """Index de la clé de ce numéro de série, sinon de la première clé (None s'il n'y en a pas)."""
    return next((i for i, s, _ in cles if s and s == serie), cles[0][0] if cles else None)


class SourceRTL:
    """Clé RTL-SDR (Nooelec Smart v5 ou autre).

    Un fil lit la clé en continu pendant que le traitement travaille : sans lui, la clé
    déborde pendant les calculs et le son hache.
    """

    nom = "Clé SDR"
    LECTURE = 256 * 1024    # la lecture USB préfère des multiples de 512

    def __init__(self, fc, fs=FS, bloc=BLOC, gain="auto", ppm=0, index=0):
        from rtlsdr import RtlSdr
        self.sdr = RtlSdr(device_index=index)
        self.sdr.sample_rate = fs
        self.sdr.center_freq = fc
        if ppm:
            self.sdr.freq_correction = ppm
        self.sdr.gain = gain
        self.bloc = bloc
        self.perdus = 0                         # paquets jetés parce que le traitement était en retard
        self._reste = np.zeros(0, np.complex64)
        self._file = queue.Queue(maxsize=16)    # ~1,7 s de marge
        self._panne = None
        self._arret = False
        self._fil = threading.Thread(target=self._lire_en_continu, daemon=True)
        self._fil.start()

    def _lire_en_continu(self):
        try:
            self.sdr.read_samples_async(self._recu, self.LECTURE)
        except Exception as e:                  # à l'arrêt, librtlsdr finit toujours par une erreur USB
            if not self._arret:
                self._panne = e

    def _recu(self, iq, _ctx):
        iq = iq.astype(np.complex64)
        try:
            self._file.put_nowait(iq)
        except queue.Full:                      # en retard : on jette le plus ancien, la latence ne grimpe pas
            try:
                self._file.get_nowait()
            except queue.Empty:
                pass
            self._file.put_nowait(iq)
            self.perdus += 1

    def _paquet(self):
        try:
            return self._file.get(timeout=2)
        except queue.Empty:
            raise RuntimeError(f"La clé SDR n'envoie plus rien (débranchée ?)"
                               f"{f' : {self._panne}' if self._panne else ''}") from None

    def accorder(self, fc):
        self.sdr.center_freq = fc
        while not self._file.empty():
            self._file.get_nowait()
        self._reste = np.zeros(0, np.complex64)
        self._paquet()                           # à cheval sur le changement de fréquence : jeté

    def gains(self):
        return [g / 10 for g in self.sdr.get_gains()]

    def regler_gain(self, gain):
        self.sdr.gain = gain

    def lire(self):
        while len(self._reste) < self.bloc:
            self._reste = np.concatenate((self._reste, self._paquet()))
        out, self._reste = self._reste[: self.bloc], self._reste[self.bloc:]
        return out

    def fermer(self):
        self._arret = True
        self.sdr.cancel_read_async()
        self._fil.join(timeout=2)
        self.sdr.close()


class SourceSimulee:
    """Génère du trafic CB fictif (AM, FM, USB, LSB) pour essayer sans la clé."""

    nom = "Simulation"
    _UP = FS // FS_AUDIO          # 50
    _PAD = 16

    def __init__(self, canaux, fc, fs=FS, bloc=BLOC, temps_reel=True, graine=None,
                 stations=None, bruit=0.01):
        self.fc, self.fs, self.bloc = fc, fs, bloc
        self.temps_reel = temps_reel
        self.rng = np.random.default_rng(graine)
        self.bruit = bruit
        self.k = 0                 # index du bloc courant
        self.t_depart = time.monotonic()
        self.h = signal.firwin(401, 20e3, fs=fs) * self._UP
        if stations is None:
            stations = self._stations_aleatoires(canaux)
        self.stations = stations

    def _stations_aleatoires(self, canaux):
        choix = [("19", "AM"), ("27", "FM"), ("11", "AM"), ("38", "LSB"), ("33", "USB"), ("9", "FM"),
                 ("C19", "AM"), ("C30", "FM"), ("E5", "FM"), ("E12", "USB"), ("A30", "AM"), ("F12", "LSB")]
        par_nom = {c.nom: c for c in canaux}
        res = []
        for nom, mode in choix:
            if nom in par_nom:
                res.append(self.station(par_nom[nom].freq_hz, mode,
                                        amp=self.rng.uniform(0.006, 0.03), active=None))
        return res

    def station(self, freq_hz, mode, amp=0.02, active=True):
        """active=True/False : toujours allumée/éteinte ; None : alterne au hasard."""
        r = self.rng
        return {
            "freq": freq_hz, "mode": mode, "amp": amp, "fixe": active,
            "on": bool(active) if active is not None else False,
            "bascule": r.uniform(0.5, 6.0),
            "tons": r.uniform(350, 2600, 5), "a": r.uniform(0.3, 1.0, 5),
            "phi": r.uniform(0, 2 * np.pi, 5), "syl": r.uniform(2.0, 4.0),
        }

    @staticmethod
    def _voix(st, t):
        """Pseudo-voix : quelques tons modulés au rythme des syllabes. Renvoie (env, tons)."""
        env = 0.55 + 0.45 * np.sin(2 * np.pi * st["syl"] * t) * np.sin(2 * np.pi * 0.37 * t)
        return env, st["a"] / st["a"].sum()

    def _bande_de_base(self, st, t):
        env, a = self._voix(st, t)
        arg = 2 * np.pi * st["tons"][:, None] * t + st["phi"][:, None]
        m = st["mode"]
        if m == "AM":
            s = (a[:, None] * np.cos(arg)).sum(0)
            return (1 + 0.8 * env * s).astype(complex)
        if m == "FM":
            ph = (2000 * a[:, None] / st["tons"][:, None] * np.sin(arg)).sum(0) * env
            return np.exp(1j * ph)
        sgn = 1 if m == "USB" else -1
        return env * (a[:, None] * np.exp(1j * sgn * arg)).sum(0)

    def _planifier(self, t):
        for st in self.stations:
            if st["fixe"] is not None:
                continue
            if t >= st["bascule"]:
                st["on"] = not st["on"]
                st["bascule"] = t + (self.rng.uniform(3, 9) if st["on"] else self.rng.uniform(2, 12))

    def lire(self):
        n48 = self.bloc // self._UP
        t0 = self.k * self.bloc / self.fs
        self._planifier(t0)
        bruit = self.bruit * (self.rng.standard_normal(self.bloc)
                              + 1j * self.rng.standard_normal(self.bloc))
        x = bruit.astype(np.complex64)
        k48 = np.arange(-self._PAD, n48 + self._PAD) + self.k * n48
        t48 = k48 / FS_AUDIO
        t24 = (self.k * self.bloc + np.arange(self.bloc)) / self.fs
        debut = self._PAD * self._UP + (len(self.h) - 1) // 2
        for st in self.stations:
            if not st["on"] or abs(st["freq"] - self.fc) > self.fs / 2:
                continue                        # hors de la fenêtre : le filtre de la vraie clé l'élimine
            bb = self._bande_de_base(st, t48) * st["amp"]
            up = signal.upfirdn(self.h, bb, up=self._UP)[debut: debut + self.bloc]
            x += (up * np.exp(2j * np.pi * (st["freq"] - self.fc) * t24)).astype(np.complex64)
        self.k += 1
        if self.temps_reel:
            attente = self.t_depart + self.k * self.bloc / self.fs - time.monotonic()
            if attente > 0:
                time.sleep(attente)
        return x

    def accorder(self, fc):
        self.fc = fc

    def gains(self):
        return []

    def regler_gain(self, gain):
        pass

    def fermer(self):
        pass
