# Sémaphore, par ETDEL — https://github.com/theptitprince/Semaphore
# Copyright (C) 2026 ETDEL · Licence GPL-3.0-or-later (voir les fichiers LICENSE et NOTICE)
"""Plan de fréquences simplifié (France / Europe) : à quoi sert probablement une fréquence.

C'est une étiquette « service probable » tirée de la bande et de la largeur du signal, pas un décodage.
Les limites sont arrondies ; une émission peut très bien ne pas correspondre à sa bande.
"""

MHZ = 1e6

# catégorie → couleur d'affichage
CATEGORIES = {
    "Radiodiffusion": "#f0a03c",
    "Aéronautique": "#4fc3f7",
    "Maritime": "#26c6da",
    "Radioamateurs": "#39d353",
    "Téléphonie mobile": "#b388ff",
    "Objets / ISM": "#e6c84f",
    "Services / pro": "#8b949e",
    "Satellites": "#f06292",
    "CB / loisirs": "#79c0ff",
}
COULEUR_PARASITES = "#6e7681"

# (début MHz, fin MHz, nom, catégorie) — du plus précis au plus général : la première bande qui contient gagne
PLAN = [
    (26.965, 27.405, "CB (40 canaux)", "CB / loisirs"),
    (26.0, 28.0, "CB hors bande légale", "CB / loisirs"),
    (28.0, 29.7, "Radioamateurs 10 m", "Radioamateurs"),
    (40.66, 40.7, "ISM 40 MHz", "Objets / ISM"),
    (50.0, 52.0, "Radioamateurs 6 m", "Radioamateurs"),
    (70.0, 70.5, "Radioamateurs 4 m", "Radioamateurs"),
    (29.7, 87.5, "Réseaux professionnels VHF bas", "Services / pro"),
    (87.5, 108.0, "Radio FM", "Radiodiffusion"),
    (108.0, 118.0, "Aviation : balises VOR / ILS", "Aéronautique"),
    (118.0, 137.0, "Aviation : phonie", "Aéronautique"),
    (137.0, 138.0, "Satellites météo (NOAA, Meteor)", "Satellites"),
    (144.0, 146.0, "Radioamateurs 2 m", "Radioamateurs"),
    (161.95, 162.05, "AIS (positions des navires)", "Maritime"),
    (156.0, 162.05, "Marine VHF", "Maritime"),
    (169.4, 169.8, "Télérelève / compteurs", "Objets / ISM"),
    (138.0, 174.0, "Réseaux professionnels VHF", "Services / pro"),
    (174.0, 240.0, "Radio numérique DAB+", "Radiodiffusion"),
    (240.0, 380.0, "Aviation militaire / gouvernement", "Aéronautique"),
    (380.0, 400.0, "Services publics (réseau numérique chiffré)", "Services / pro"),
    (400.0, 406.0, "Radiosondes météo", "Satellites"),
    (406.0, 406.1, "Balises de détresse (Cospas-Sarsat)", "Satellites"),
    (433.05, 434.79, "Télécommandes / objets 433 MHz", "Objets / ISM"),
    (430.0, 440.0, "Radioamateurs 70 cm", "Radioamateurs"),
    (446.0, 446.2, "Talkies-walkies PMR446", "CB / loisirs"),
    (466.0, 466.3, "Radiomessagerie (bips)", "Services / pro"),
    (406.1, 470.0, "Réseaux professionnels UHF", "Services / pro"),
    (470.0, 694.0, "Télévision TNT", "Radiodiffusion"),
    (758.0, 788.0, "Mobile 700 MHz (antennes relais)", "Téléphonie mobile"),
    (694.0, 790.0, "Mobile 700 MHz (téléphones)", "Téléphonie mobile"),
    (791.0, 821.0, "Mobile 4G 800 MHz (antennes relais)", "Téléphonie mobile"),
    (821.0, 862.0, "Mobile 4G 800 MHz (téléphones)", "Téléphonie mobile"),
    (863.0, 870.0, "Objets 868 MHz (LoRa, alarmes, Sigfox)", "Objets / ISM"),
    (880.0, 915.0, "Mobile 900 MHz (téléphones)", "Téléphonie mobile"),
    (925.0, 960.0, "Mobile 900 MHz (antennes relais)", "Téléphonie mobile"),
    (1089.0, 1091.0, "Transpondeurs avions / ADS-B 1090", "Aéronautique"),
    (1029.0, 1031.0, "Interrogation radar secondaire 1030", "Aéronautique"),
    (960.0, 1215.0, "Aviation : DME / radionavigation", "Aéronautique"),
    (1240.0, 1300.0, "Radioamateurs 23 cm", "Radioamateurs"),
    (1215.0, 1300.0, "Radars / GNSS L2-L5", "Satellites"),
    (1452.0, 1492.0, "Bande L (mobile / satellite)", "Téléphonie mobile"),
    (1525.0, 1559.0, "Satellites mobiles (Inmarsat)", "Satellites"),
    (1559.0, 1610.0, "GNSS : GPS, Galileo, GLONASS", "Satellites"),
    (1610.0, 1626.5, "Satellites mobiles (Iridium, Globalstar)", "Satellites"),
    (1670.0, 1710.0, "Satellites météo (Meteosat, GOES)", "Satellites"),
    (1710.0, 1785.0, "Mobile 1800 MHz (téléphones)", "Téléphonie mobile"),
    (1805.0, 1880.0, "Mobile 1800 MHz (antennes relais)", "Téléphonie mobile"),
    (0.148, 0.283, "Radio grandes ondes", "Radiodiffusion"),
    (0.526, 1.606, "Radio ondes moyennes", "Radiodiffusion"),
    (1.8, 30.0, "Ondes courtes (radiodiffusion, amateurs, utilitaires)", "Radiodiffusion"),
]


def bande(f_hz):
    """(nom, catégorie) de la bande qui contient f, ou (« Hors plan », None)."""
    mhz = f_hz / MHZ
    for lo, hi, nom, cat in PLAN:
        if lo <= mhz < hi:
            return nom, cat
    return "Hors plan", None


def genre(largeur_hz):
    """Nature probable du signal d'après sa largeur."""
    if largeur_hz < 5e3:
        return "porteuse / signal très étroit"
    if largeur_hz < 30e3:
        return "bande étroite (phonie, données)"
    if largeur_hz < 300e3:
        return "large (FM, numérique)"
    if largeur_hz < 3e6:
        return "très large (multiplex, numérique)"
    return "bloc très large (TV, mobile)"


HORLOGE = 28.8e6     # quartz des clés RTL-SDR : ses multiples ressortent en raies parasites


def parasite(f_hz, largeur_hz):
    """Raie étroite pile sur un multiple de 28,8 MHz : fabriquée par la clé elle-même, pas reçue."""
    return largeur_hz < 20e3 and abs(f_hz - round(f_hz / HORLOGE) * HORLOGE) < 15e3


def presence_texte(p):
    return "permanente" if p >= 0.9 else "fréquente" if p >= 0.3 else "occasionnelle"
