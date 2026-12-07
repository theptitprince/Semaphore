# Sémaphore, par ETDEL — https://github.com/theptitprince/Semaphore
# Copyright (C) 2026 ETDEL · Licence GPL-3.0-or-later (voir les fichiers LICENSE et NOTICE)
"""Sortie son : tampon entre le traitement (blocs de 0,1 s) et la carte son."""

import threading
from collections import deque

import sounddevice as sd

from .dsp import FS_AUDIO


class SortieAudio:
    AMORCE = int(0.15 * FS_AUDIO)     # attend 150 ms de son avant de jouer
    MAXI = int(0.5 * FS_AUDIO)        # au-delà, on jette le plus ancien (dérive d'horloge)

    def __init__(self):
        self.volume = 0.7
        self._buf = deque()
        self._n = 0
        self._joue = False
        self._lock = threading.Lock()
        self.flux = sd.OutputStream(samplerate=FS_AUDIO, channels=1, dtype="float32",
                                    blocksize=1024, callback=self._rappel)
        self.flux.start()

    def pousser(self, x):
        with self._lock:
            self._buf.append(x)
            self._n += len(x)
            while self._n > self.MAXI and len(self._buf) > 1:
                self._n -= len(self._buf.popleft())

    def vider(self):
        with self._lock:
            self._buf.clear()
            self._n = 0
            self._joue = False

    def _rappel(self, sortie, frames, _t, _status):
        sortie.fill(0)
        with self._lock:
            if not self._joue:
                if self._n < self.AMORCE:
                    return
                self._joue = True
            i = 0
            while i < frames and self._buf:
                tete = self._buf[0]
                k = min(frames - i, len(tete))
                sortie[i:i + k, 0] = tete[:k]
                i += k
                if k == len(tete):
                    self._buf.popleft()
                else:
                    self._buf[0] = tete[k:]
                self._n -= k
            if i < frames:          # tampon vide : on se ré-amorce
                self._joue = False
        sortie *= self.volume

    def fermer(self):
        self.flux.stop()
        self.flux.close()


class SortieMuette:
    """Remplace la sortie son quand aucune carte son n'est disponible."""
    volume = 0.0

    def pousser(self, x):
        pass

    def vider(self):
        pass

    def fermer(self):
        pass


def ouvrir_sortie():
    try:
        return SortieAudio()
    except Exception:  # pas de carte son
        return SortieMuette()
