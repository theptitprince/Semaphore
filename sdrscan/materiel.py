# Sémaphore, par ETDEL — https://github.com/theptitprince/Semaphore
# Copyright (C) 2026 ETDEL · Licence GPL-3.0-or-later (voir les fichiers LICENSE et NOTICE)
"""Ce que le programme sait des clés SDR et des antennes, et comment il reconnaît les clés branchées."""

import ctypes
import re
import subprocess
from dataclasses import dataclass, field

import numpy as np

MHZ = 1e6

# --- clés RTL-SDR : la puce RTL2832U annonce son tuner, c'est lui qui fixe les fréquences captées.
# Numéros renvoyés par librtlsdr (rtlsdr_get_tuner_type).
TUNERS = {
    1: ("Elonics E4000", [(52 * MHZ, 1100 * MHZ), (1250 * MHZ, 2200 * MHZ)]),   # trou ~1100–1250 MHz
    2: ("Fitipower FC0012", [(22 * MHZ, 948.6 * MHZ)]),
    3: ("Fitipower FC0013", [(22 * MHZ, 1100 * MHZ)]),
    4: ("FCI FC2580", [(146 * MHZ, 308 * MHZ), (438 * MHZ, 924 * MHZ)]),
    5: ("Rafael R820T/R820T2", [(24 * MHZ, 1766 * MHZ)]),
    6: ("Rafael R828D", [(24 * MHZ, 1766 * MHZ)]),
}

# --- autres familles courantes : reconnues par leur identifiant USB, pas encore pilotées
# (la v1 ne pilote que les RTL-SDR ; les autres demanderont SoapySDR).
# « vérifié » : identifiant USB et plage confirmés par plusieurs sources ; sinon valeurs constructeur à vérifier.
FAMILLES = [
    {"nom": "HackRF One", "usb": ["1D50:6089"], "plages": [(1 * MHZ, 6000 * MHZ)], "debit": 20e6, "bits": 8,
     "verifie": True},
    {"nom": "Airspy R2 / Mini", "usb": ["1D50:60A1"], "plages": [(24 * MHZ, 1800 * MHZ)], "debit": 10e6,
     "bits": 12, "verifie": True},
    {"nom": "Airspy HF+ (Discovery)", "usb": ["03EB:800C"],
     "plages": [(0.009 * MHZ, 31 * MHZ), (60 * MHZ, 260 * MHZ)], "debit": 0.768e6, "bits": 16, "verifie": False},
    {"nom": "SDRplay RSP (RSP1A, RSPdx, RSPduo…)", "usb": ["1DF7:"], "plages": [(0.001 * MHZ, 2000 * MHZ)],
     "debit": 10e6, "bits": 14, "verifie": False},
    {"nom": "ADALM-Pluto (PlutoSDR)", "usb": ["0456:B673"], "plages": [(325 * MHZ, 3800 * MHZ)],
     "debit": 61.44e6, "bits": 12, "verifie": False},
    {"nom": "LimeSDR Mini", "usb": ["0403:601F"], "plages": [(10 * MHZ, 3500 * MHZ)], "debit": 30.72e6,
     "bits": 12, "verifie": False},
    {"nom": "LimeSDR USB", "usb": ["1D50:6108"], "plages": [(0.1 * MHZ, 3800 * MHZ)], "debit": 61.44e6,
     "bits": 12, "verifie": False},
    {"nom": "bladeRF", "usb": ["2CF0:"], "plages": [(47 * MHZ, 6000 * MHZ)], "debit": 61.44e6, "bits": 12,
     "verifie": False},
    {"nom": "FUNcube Dongle Pro+", "usb": ["04D8:FB31"],
     "plages": [(0.15 * MHZ, 240 * MHZ), (420 * MHZ, 1900 * MHZ)], "debit": 0.192e6, "bits": 16, "verifie": False},
    {"nom": "Ettus USRP B200/B210", "usb": ["2500:0020"], "plages": [(70 * MHZ, 6000 * MHZ)], "debit": 56e6,
     "bits": 12, "verifie": False},
]
USB_RTL = {"0BDA:2838", "0BDA:2832"}

# --- antennes : où chacune reçoit bien (1), moyennement (0,5) ; ailleurs elle capte encore un peu (0,15).
# « accord » : antennes dont la longueur ou la conception visent une fréquence (réglable dans le programme).
ANTENNES = {
    "Dipôle télescopique (fournie)": {"bon": [(100, 1000)], "moyen": [(30, 1700)]},
    "Dipôle en V (réglable)": {"accord": 137, "bon_rel": 0.2, "moyen": [(50, 1000)]},
    "Fouet / quart d'onde (réglable)": {"accord": 145, "bon_rel": 0.15, "moyen_rel": 1.0},
    "Discône": {"bon": [(100, 1300)], "moyen": [(25, 1800)]},
    "Yagi directionnelle (réglée)": {"accord": 433, "bon_rel": 0.08, "moyen_rel": 0.25},
    "Log-périodique (directionnelle)": {"bon": [(300, 3000)], "moyen": [(200, 6000)]},
    "Antenne CB 27 MHz": {"bon": [(26, 28.5)], "moyen": [(20, 35)]},
    "Antenne aviation (VHF aéro)": {"bon": [(108, 137)], "moyen": [(80, 180)]},
    "Bi-bande VHF/UHF (radioamateur)": {"bon": [(140, 150), (425, 445)], "moyen": [(120, 180), (380, 480)]},
    "Antenne TV UHF (râteau)": {"bon": [(470, 790)], "moyen": [(400, 900)]},
    "Antenne ADS-B 1090 MHz": {"bon": [(1050, 1130)], "moyen": [(900, 1300)]},
    "Long fil / boucle HF": {"bon": [(0.1, 30)], "moyen": [(0.05, 60)]},
    "Active large bande": {"bon": [(20, 1000)], "moyen": [(0.01, 2000)]},
    "Autre / inconnue": {"moyen": [(0, 1e6)]},
}
ANTENNE_DEFAUT = "Dipôle télescopique (fournie)"


def qualite_antenne(nom, f, accord=None):
    """Qualité de réception (0,15 à 1) de l'antenne `nom` aux fréquences f (Hz, tableau)."""
    a = ANTENNES.get(nom, ANTENNES["Autre / inconnue"])
    mhz = np.asarray(f, float) / MHZ
    q = np.full(mhz.shape, 0.15)
    centre = accord or a.get("accord")
    if centre:
        if "moyen_rel" in a:
            q[np.abs(mhz - centre) <= a["moyen_rel"] * centre] = 0.5
        q[np.abs(mhz - centre) <= a["bon_rel"] * centre] = 1.0
    for lo, hi in a.get("moyen", []):
        q[(mhz >= lo) & (mhz <= hi) & (q < 0.5)] = 0.5
    for lo, hi in a.get("bon", []):
        q[(mhz >= lo) & (mhz <= hi)] = 1.0
    return q


@dataclass
class Materiel:
    """Une clé vue par le programme."""
    nom: str
    modele: str
    plages: list                      # [(fmin, fmax)] en Hz
    index: int = None                 # index librtlsdr (clés RTL-SDR seulement)
    serie: str = ""
    pilotable: bool = False
    etat: str = ""                    # « occupée », « non pilotée (v1) »…
    antenne: str = ANTENNE_DEFAUT
    accord: float = None              # MHz, pour les antennes réglables
    actif: bool = True
    infos: dict = field(default_factory=dict)

    @property
    def cle(self):
        return self.serie or self.nom


def _textes_usb(librtlsdr, i):
    m, p, s = ((ctypes.c_ubyte * 256)() for _ in range(3))
    if librtlsdr.rtlsdr_get_device_usb_strings(i, m, p, s) != 0:
        return None
    return tuple(bytes(x).split(b"\0")[0].decode(errors="replace") for x in (m, p, s))


def modele_rtl(fabricant, produit):
    texte = f"{fabricant} {produit}".lower()
    if "blog" in texte and "v4" in texte:
        return "RTL-SDR Blog V4"
    if "blog" in texte:
        return "RTL-SDR Blog V3"
    if "nooelec" in texte or "nesdr" in texte:
        return produit or "Nooelec NESDR"
    if "realtek" in texte or not produit:      # réglages d'usine de la puce : clé sans marque
        return "RTL-SDR générique"
    return produit


def lister_rtl():
    """Clés RTL-SDR branchées : [Materiel] (le tuner n'est connu qu'une fois la clé ouverte)."""
    try:
        from rtlsdr.librtlsdr import librtlsdr
        n = librtlsdr.rtlsdr_get_device_count()
    except Exception:
        return []
    res = []
    for i in range(n):
        t = _textes_usb(librtlsdr, i)
        if t is None:
            res.append(Materiel(f"Clé {i + 1}", "RTL-SDR", [], index=i, pilotable=True,
                                etat="occupée par un autre programme"))
        else:
            fab, prod, serie = t
            res.append(Materiel(f"Clé {i + 1}", modele_rtl(fab, prod), [], index=i, serie=serie, pilotable=True))
    return res


def lister_autres():
    """Autres familles branchées, reconnues par leur identifiant USB (liste Windows, ~1 s)."""
    try:
        sortie = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-PnpDevice -PresentOnly | ForEach-Object { $_.InstanceId + '|' + $_.FriendlyName }"],
            capture_output=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return []
    res, vus = [], set()
    # noms Windows dans la page de code de la console : seul l'identifiant USB (ASCII) compte
    for ligne in (sortie.stdout or b"").decode("utf-8", errors="replace").splitlines():
        m = re.search(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", ligne.upper())
        if not m:
            continue
        vidpid = f"{m.group(1)}:{m.group(2)}"
        for fam in FAMILLES:
            if any(vidpid.startswith(u) for u in fam["usb"]) and vidpid not in vus:
                vus.add(vidpid)
                nom_windows = ligne.split("|", 1)[1] if "|" in ligne else ""
                res.append(Materiel(fam["nom"], fam["nom"], fam["plages"], pilotable=False,
                                    etat="reconnue, pas encore pilotée (v1 : RTL-SDR seulement)"
                                    + ("" if fam["verifie"] else " · caractéristiques à vérifier"),
                                    infos={"usb": vidpid, "windows": nom_windows, "debit": fam["debit"],
                                           "bits": fam["bits"]}))
    return res
