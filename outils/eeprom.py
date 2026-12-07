# Sémaphore, par ETDEL — https://github.com/theptitprince/Semaphore
# Copyright (C) 2026 ETDEL · Licence GPL-3.0-or-later (voir les fichiers LICENSE et NOTICE)
"""Mémoire d'identité (EEPROM) d'une clé RTL-SDR : lecture + sauvegarde, et écriture du seul n° de série.

    python outils/eeprom.py lire  00000001             lit et sauvegarde dans sauvegardes/ (jamais écrasée)
    python outils/eeprom.py ecrire 00000001 SMART-02   change le seul n° de série (même longueur)
    python outils/eeprom.py ecrire SMART-02 00000001   pour revenir en arrière
Format (comme rtl_eeprom) : 0x28 0x32, VID, PID, 0xA5 si n° de série, options, puis trois chaînes
(fabricant, produit, n° de série) : [longueur, 0x03, caractères en UTF-16 (octet bas, 0x00)].
"""
import ctypes
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rtlsdr import RtlSdr
from rtlsdr.librtlsdr import librtlsdr as L
from cbscanner.sources import lister_cles

TAILLE = 256
SAUVEGARDES = Path(__file__).resolve().parents[1] / "sauvegardes"


def chaines(d):
    pos, res = 9, []
    for _ in range(3):
        n = d[pos]
        if d[pos + 1] != 0x03 or n < 2:
            raise ValueError(f"chaîne invalide à l'octet {pos}")
        res.append((pos, n, bytes(d[pos + 2:pos + n:2]).decode("ascii", errors="replace")))
        pos += n
    return res


action, serie = sys.argv[1], sys.argv[2]
index = next(i for i, s, _ in lister_cles() if s == serie)
sdr = RtlSdr(device_index=index)
dev = ctypes.c_void_p(ctypes.cast(sdr.dev_p, ctypes.c_void_p).value)
for nom in ("rtlsdr_read_eeprom", "rtlsdr_write_eeprom"):
    getattr(L, nom).argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint8), ctypes.c_uint8, ctypes.c_uint16]
buf = (ctypes.c_uint8 * TAILLE)()
r = L.rtlsdr_read_eeprom(dev, buf, 0, TAILLE)
d = bytearray(buf)
try:
    if r < 0:
        raise SystemExit(f"lecture impossible (code {r}) : pas de mémoire lisible, on n'écrit rien")
    if d[0:2] != b"\x28\x32":
        raise SystemExit(f"en-tête inattendu {d[0:2].hex()} : mémoire vide ou d'un autre format, on n'écrit rien")
    (pf, nf, fab), (pp, npr, prod), (ps, ns, num) = chaines(d)
    print(f"VID:PID {d[3]:02X}{d[2]:02X}:{d[5]:02X}{d[4]:02X} · n° de série présent : {d[6] == 0xA5}")
    print(f"fabricant {fab!r} · produit {prod!r} · n° de série {num!r} (octets {ps}–{ps + ns - 1})")
    if action == "lire":
        SAUVEGARDES.mkdir(exist_ok=True)
        fichier = SAUVEGARDES / f"eeprom_cle_{serie}.bin"
        if not fichier.exists():                   # ne jamais écraser la sauvegarde d'origine
            fichier.write_bytes(bytes(d))
        print(f"sauvegarde : {fichier} ({fichier.stat().st_size} octets)")
    elif action == "ecrire":
        nouveau = sys.argv[3]
        if len(nouveau) != len(num) or not nouveau.isascii():
            raise SystemExit("le nouveau n° doit avoir la même longueur que l'ancien et rester en ASCII")
        if not (SAUVEGARDES / f"eeprom_cle_{serie}.bin").exists():
            raise SystemExit("pas de sauvegarde : lancez d'abord « lire »")
        neuf = bytearray(d)
        for k, c in enumerate(nouveau):
            neuf[ps + 2 + 2 * k] = ord(c)
            neuf[ps + 3 + 2 * k] = 0
        debut, fin = ps + 2, ps + ns
        part = (ctypes.c_uint8 * (fin - debut)).from_buffer_copy(bytes(neuf[debut:fin]))
        r = L.rtlsdr_write_eeprom(dev, part, debut, fin - debut)
        print("écriture :", "faite" if r == 0 else f"ÉCHEC (code {r})")
        L.rtlsdr_read_eeprom(dev, buf, 0, TAILLE)
        relu = bytearray(buf)
        print("relecture :", "identique à ce qui était voulu" if relu == neuf else "DIFFÉRENTE : à restaurer !")
        print("n° de série relu :", chaines(relu)[2][2])
finally:
    sdr.close()

