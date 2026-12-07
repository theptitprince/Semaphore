# Journal des versions — Sémaphore

Format : `X.Y.Z` — `Z` correctif, `Y` fonction ou comportement nouveau, `X` quand les réglages ou données
d'avant ne se relisent plus. `0.x` tant que l'ensemble n'est pas considéré comme abouti.

## 0.10.1 — 2026-12-07

- Outil `outils/eeprom.py` : lit et sauvegarde la mémoire d'identité d'une clé RTL-SDR, et change son
  seul numéro de série (utile pour distinguer deux clés restées aux réglages d'usine « 00000001 »).
- La mention d'attribution (fichier `NOTICE`) s'affiche dans la barre d'état des trois programmes.

## 0.10.0 — 2026-11-28

- **Scanner large bande** (`python -m sdrscan`) : scan permanent de toutes les fréquences permises par
  les clés branchées, partagées par tranches de 1,8 MHz entre autant de clés que voulu.
- Base des clés : RTL-SDR reconnues par leur tuner (R820T/R820T2, R828D, E4000, FC0012, FC0013, FC2580) ;
  autres familles (HackRF, Airspy, SDRplay, Pluto, LimeSDR, bladeRF, FUNcube, USRP) reconnues mais pas
  encore pilotées ; clé inconnue réglable à la main.
- Antenne par clé (14 types, fréquence d'accord pour les antennes réglables) : chaque bande est surtout
  lue par la clé la mieux équipée ; des clés identiques se répartissent la bande (à mi-bande pour deux).
- Repérage des émissions : largeur, niveau, présence, service probable (plan de fréquences France /
  Europe) ; blocs larges (TNT, DAB) d'un seul tenant ; raies parasites des clés (multiples de 28,8 MHz)
  écartées ; historique conservé dans une base SQLite.
- Interface : carte de toute la bande avec la position de chaque clé et la fraîcheur du scan, zoom
  (spectre et cascade), liste « Dans les airs » par catégorie, colonnes déplaçables.

## 0.9.0 — 2026-11-22

- Scanner CB : deuxième clé — avec les bandes A à F, chaque clé tient une moitié de la bande en continu.
- Scanner CB : panorama de toute la bande CB (A à F) en cascade, sans filtre de détection ; un clic
  écoute le canal le plus proche.

## 0.8.0 — 2026-11-22

- Radio FM : choix de la clé d'écoute et de la clé de balayage ; panorama de toute la bande FM (en
  continu avec une deuxième clé, son coupé avec une seule) ; style sobre, commun avec le scanner CB.
- Scanner CB : choix de la clé SDR.

## 0.7.1 — 2026-11-22

- Radio FM : le cadre du cadran montre la zone affichée par la grande cascade, et ses bords s'étirent.

## 0.7.0 — 2026-11-22

- Radio FM : largeur de la grande cascade réglable ; informations RDS (nom de la station, texte, type de
  programme, code PI, voyants trafic, annonce et alarme).

## 0.6.0 — 2026-11-22

- Radio FM : cadran, aiguille, grande cascade qui suit l'aiguille, cascade de détail de la station.

## 0.5.0 — 2026-11-22

- Scanner CB : bandeau « En cours » des canaux actifs, cliquables.
- Premier programme de radio FM, pour essayer la clé.

## 0.4.1 — 2026-11-22

- Scanner CB : le bruit de fond est mesuré par tranches de 100 kHz (la pente du fond de la clé allumait
  de faux voyants).

## 0.4.0 — 2026-11-21

- Scanner CB : fréquence précise (±5 kHz), lecture de la clé dans un fil séparé, message si la clé est
  débranchée, focus clavier visible, réglages retenus.

## 0.3.0 — 2026-11-21

- Scanner CB : modulation et clarifieur dans la fenêtre du signal.

## 0.2.0 — 2026-11-21

- Scanner CB : 240 canaux (bandes A à F), bandes « inf » et « sup » en couleur, fenêtre du signal
  (spectre et cascade).

## 0.1.0 — 2026-11-21

- Scanner CB : 40 canaux avec voyants, écoute d'un clic, reconnaissance automatique AM / FM / USB / LSB,
  mode simulation sans clé.
