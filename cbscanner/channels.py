# Sémaphore, par ETDEL — https://github.com/theptitprince/Semaphore
# Copyright (C) 2026 ETDEL · Licence GPL-3.0-or-later (voir les fichiers LICENSE et NOTICE)
"""Plans de canaux CB.

La bande « D » est la bande CB réglementaire (canaux 1 à 40, 26,965 à 27,405 MHz).
Les autres bandes des postes « 240 canaux » reprennent la même grille, décalée par pas de 450 kHz :
A, B, C en dessous (les « inf »), E, F au-dessus (les « sup »).
"""

from dataclasses import dataclass

# Fréquences (kHz) de la bande D, canal 1 à 40.
# Particularité historique : le canal 23 est au-dessus des 24 et 25.
_BANDE_D_KHZ = [
    26965, 26975, 26985, 27005, 27015, 27025, 27035, 27055, 27065, 27075,
    27085, 27105, 27115, 27125, 27135, 27155, 27165, 27175, 27185, 27205,
    27215, 27225, 27255, 27235, 27245, 27265, 27275, 27285, 27295, 27305,
    27315, 27325, 27335, 27345, 27355, 27365, 27375, 27385, 27395, 27405,
]

DECALAGE_KHZ = {"A": -1350, "B": -900, "C": -450, "D": 0, "E": +450, "F": +900}
BANDES = "ABCDEF"
GROUPE = {"A": "inf", "B": "inf", "C": "inf", "D": "", "E": "sup", "F": "sup"}


@dataclass(frozen=True)
class Canal:
    bande: str
    numero: int
    freq_hz: float

    @property
    def nom(self) -> str:
        return f"{self.bande}{self.numero}" if self.bande != "D" else str(self.numero)

    @property
    def groupe(self) -> str:
        return GROUPE[self.bande]

    @property
    def freq_mhz(self) -> str:
        return f"{self.freq_hz / 1e6:.3f}"


def canaux(bandes: str = BANDES) -> list[Canal]:
    """Liste des canaux des bandes demandées, ex. "D" ou "ABCDEF"."""
    return [Canal(b, i, (f + DECALAGE_KHZ[b]) * 1e3)
            for b in bandes for i, f in enumerate(_BANDE_D_KHZ, start=1)]


def frequence_centrale(liste: list[Canal]) -> float:
    """Centre de capture : milieu des canaux, arrondi à un multiple de 10 kHz.

    Les canaux tombent sur des fréquences en …5 kHz, le centre (où la clé produit
    une raie parasite) tombe donc toujours à 5 kHz d'un canal, entre deux voix.
    """
    fmin = min(c.freq_hz for c in liste)
    fmax = max(c.freq_hz for c in liste)
    return round((fmin + fmax) / 2 / 10e3) * 10e3


def decouper(liste: list[Canal], utile: float = 2.0e6) -> list[tuple[float, list[Canal]]]:
    """Répartit les canaux en captures d'au plus `utile` Hz (la clé voit ±1 MHz proprement).

    Renvoie [(fréquence centrale, canaux)] : une seule capture tant que tout tient dedans.
    """
    groupes: list[list[Canal]] = []
    for c in sorted(liste, key=lambda c: c.freq_hz):
        if groupes and c.freq_hz - groupes[-1][0].freq_hz <= utile - 20e3:
            groupes[-1].append(c)
        else:
            groupes.append([c])
    return [(frequence_centrale(g), g) for g in groupes]
