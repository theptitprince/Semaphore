<div align="center">

# Sémaphore — Veille radio par clés SDR

**Trois programmes pour écouter et surveiller les ondes avec des clés RTL-SDR : un scanner CB à
voyants, une radio FM à cadran avec RDS, et un scanner large bande qui partage tout le spectre
entre plusieurs clés.**

![Version](https://img.shields.io/badge/version-0.10.1-2ea44f)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![PySide6](https://img.shields.io/badge/interface-PySide6%20(Qt)-41CD52?logo=qt&logoColor=white)
![NumPy / SciPy](https://img.shields.io/badge/calcul-NumPy%20%2F%20SciPy-013243?logo=numpy&logoColor=white)
![RTL-SDR](https://img.shields.io/badge/mat%C3%A9riel-RTL--SDR-8A2BE2)
![Plateforme](https://img.shields.io/badge/plateforme-Windows-0078D6?logo=windows&logoColor=white)
![Licence](https://img.shields.io/badge/licence-GPL--3.0--or--later-blue)
![Statut](https://img.shields.io/badge/statut-en%20d%C3%A9veloppement-orange)

</div>

**Français** · [English](README.en.md)

---

> [!NOTE]
>
> **Windows, Python 3.10 ou plus récent, et au moins une clé RTL-SDR** (puce RTL2832U, par exemple
> une Nooelec NESDR SMArt). Le seul piège de l'installation est le **pilote WinUSB**, à poser une fois
> avec Zadig (section 1). Sans clé, chaque programme se lance aussi en **simulation**. Et rien ne
> remplace une vraie antenne : les petites antennes fournies avec les clés captent mal sous 100 MHz.

**À qui ça sert.** À qui veut voir et entendre ce qui passe sur les ondes autour de lui : la CB et ses
240 canaux, la radio FM avec ses informations RDS, et tout le reste du spectre — balises, relais,
aviation, objets connectés — repéré et classé automatiquement.

Version actuelle : 0.10.1 — l'historique des livraisons est dans [CHANGELOG.md](CHANGELOG.md).

## Sommaire

- [1. Installation](#1-installation)
- [2. Les fichiers](#2-les-fichiers)
- [3. Lancement](#3-lancement)
- [4. Le scanner CB](#4-le-scanner-cb)
- [5. La radio FM](#5-la-radio-fm)
- [6. Le scanner large bande](#6-le-scanner-large-bande)
- [7. Plusieurs clés SDR](#7-plusieurs-cl%C3%A9s-sdr)
- [8. Ce que les programmes enregistrent](#8-ce-que-les-programmes-enregistrent)
- [9. Ce que l'on a le droit d'écouter](#9-ce-que-lon-a-le-droit-d%C3%A9couter)
- [10. En cas de souci](#10-en-cas-de-souci)
- [11. Licence](#11-licence)

---

## 1. Installation

### Python et les bibliothèques

Installez **Python 3.10 ou plus récent** depuis <https://www.python.org/downloads/> (cochez
`Add Python to PATH`), puis, dans le dossier de Sémaphore :

```powershell
python -m pip install -r requirements.txt
```

Cela installe NumPy, SciPy, PySide6 (l'interface), sounddevice (le son) et pyrtlsdr avec la
bibliothèque des clés (`librtlsdr`, fournie pour Windows).

### Le pilote de la clé (une seule fois)

Windows ne sait pas parler à une clé RTL-SDR tant qu'on ne lui a pas posé le pilote **WinUSB** :

1. branchez la clé ;
2. téléchargez **Zadig** sur <https://zadig.akeo.ie> et lancez-le ;
3. menu *Options* → cochez *List All Devices*, puis choisissez **Bulk-In, Interface (Interface 0)** ;
4. pilote **WinUSB**, puis *Replace Driver*.

À refaire pour chaque nouvelle clé (une clé déjà connue garde son pilote, même rebranchée ailleurs).

---

## 2. Les fichiers

Récupérez le dépôt (bouton **Code → Download ZIP**, ou `git clone
https://github.com/theptitprince/Semaphore.git`).

| Fichier ou dossier | Rôle |
|---|---|
| `cbscanner/` | le scanner CB, et ce que partagent les trois programmes (lecture des clés, traitement du signal, RDS, thème) |
| `radio_fm.py` | la radio FM |
| `sdrscan/` | le scanner large bande |
| `outils/eeprom.py` | lire, sauvegarder et renommer la mémoire d'identité d'une clé (section 7) |
| `requirements.txt` | les bibliothèques à installer |
| `CHANGELOG.md` | le journal des versions |
| `LICENSE`, `NOTICE` | la licence et ses conditions additionnelles (section 11) |

---

## 3. Lancement

Depuis le dossier de Sémaphore :

```powershell
python -m cbscanner
```

```powershell
python radio_fm.py
```

```powershell
python -m sdrscan
```

Sans clé, ajoutez `--simu` au scanner CB ou au scanner large bande : ils tournent alors sur un trafic
fictif. `python radio_fm.py 99.5` ouvre la radio sur une fréquence ; `python radio_fm.py --scan`
liste les stations reçues sans ouvrir de fenêtre.

Une clé ne sert qu'à **un programme à la fois** : avec deux clés, le scanner CB peut tourner sur l'une
et la radio sur l'autre.

---

## 4. Le scanner CB

![Le scanner CB : bandes C, D et E surveillées, canaux actifs allumés, écoute du canal 33 en USB](docs/captures/scanner_cb.png)

- **Tous les canaux d'un coup** : la clé voit 2 MHz à la fois, les 40 canaux de la bande légale
  (26,965 – 27,405 MHz) sont donc surveillés en même temps, sans balayage. Les bandes A à F des postes
  « 240 canaux » se cochent dans le panneau de droite ; les « inf » sont en bleu, les « sup » en orange.
- **Un voyant par canal** qui s'allume quand on émet, et le bandeau **En cours** en haut, qui liste les
  canaux actifs : un clic sur un canal ou une pastille l'écoute.
- **Modulation reconnue toute seule** : AM, FM, USB ou LSB ; on peut la forcer. Le **clarifieur**
  (±5 kHz) rattrape une BLU mal calée ; la **fenêtre du signal** montre le spectre et la cascade du
  canal écouté.
- **Squelch** : le son est coupé quand le canal se tait.
- **Panorama** : toute la bande CB en cascade, sans filtre de détection, pour voir ce qui passe — y
  compris hors des canaux. Avec une seule clé le son est coupé pendant ce temps.

| La fenêtre du signal (ici une BLU haute) | Le panorama de toute la bande CB |
|---|---|
| ![Spectre et cascade du canal écouté, modulation reconnue USB](docs/captures/scanner_cb_signal.png) | ![Cascade de toute la bande CB, des bandes A à F](docs/captures/scanner_cb_panorama.png) |

*Captures prises en mode simulation (`--simu`).*

---

## 5. La radio FM

- **Cadran** de toute la bande (87,5 – 108 MHz) et **grande cascade** : on règle en cliquant, en
  glissant, à la molette ou au clavier (← → : 50 kHz, Page↑ Page↓ : 1 MHz). Le cadre teinté du cadran
  montre la zone affichée ; on étire ses bords pour en changer la largeur.
- **Cascade de détail** de la station écoutée (±100 kHz).
- **RDS** : nom de la station, texte diffusé, type de programme, code PI, et voyants *trafic*,
  *annonce* et *alarme*.
- **Toute la bande** : avec une deuxième clé, une cascade de 87,5 à 108 MHz tourne en continu ; avec
  une seule, le bouton *Panorama* l'affiche en coupant le son, et un clic sur une station y revient.
- Son en mono ; la stéréo n'est pas décodée.

---

## 6. Le scanner large bande

Il balaye **en permanence toutes les fréquences permises par les clés branchées** (24 à 1766 MHz pour
les clés courantes) et dresse la liste de **ce qu'il y a dans les airs**, sans rien écouter.

![Le scanner large bande : carte de toute la bande avec la position des deux clés, zoom sur la bande FM, liste des émissions par catégorie](docs/captures/scanner_large_bande.png)

*Capture prise en mode simulation, avec deux clés.*

- **Le partage entre clés** : la plage est découpée en tranches de 1,8 MHz ; chaque clé libre prend la
  tranche la plus anciennement lue parmi celles que son **antenne** reçoit le mieux. Des clés
  identiques se répartissent la bande (à mi-bande pour deux) ; une tranche qui attend trop est prise
  par n'importe quelle clé qui sait la capter.
- **Le temps d'un tour** : une clé fait environ 12 sauts par seconde, soit un tour complet en ~70 s
  pour 24 – 1766 MHz ; deux clés, ~35 s. Une émission brève peut donc échapper au scan.
- **La carte de toute la bande**, par lignes de 200 MHz : le niveau capté, la **position de chaque
  clé** (repère numéroté) et la **fraîcheur** du scan (bande blanche) ; un clic place le **zoom**
  (spectre et cascade).
- **« Dans les airs »** : les émissions repérées, regroupées par catégorie (radiodiffusion, aviation,
  téléphonie mobile…), avec leur largeur, leur niveau, leur présence et leur **service probable**
  tiré d'un plan de fréquences simplifié (France / Europe) — une étiquette, pas un décodage. Les
  colonnes se déplacent en glissant leur titre ; un double-clic montre l'émission dans le zoom.
- **Les parasites des clés** (raies sur les multiples de 28,8 MHz, fabriquées par la clé elle-même)
  sont rangés à part.
- **Les clés et leurs antennes** : le tableau liste les clés branchées et ce qu'elles savent capter ;
  on y choisit l'antenne de chacune (14 types, avec sa fréquence d'accord pour les antennes
  réglables). Les autres familles de clés (HackRF, Airspy, SDRplay, Pluto, LimeSDR, bladeRF, FUNcube,
  USRP) sont reconnues mais **pas encore pilotées** ; leurs caractéristiques sont à vérifier. Une clé
  inconnue se paramètre à la main.

---

## 7. Plusieurs clés SDR

Chaque programme retient ses clés par leur **numéro de série**. Or les clés sans marque sortent
souvent toutes d'usine avec le même numéro, `00000001` : deux d'entre elles seraient confondues.

`outils/eeprom.py` règle cela, en changeant **le seul numéro de série** de la clé (même longueur que
l'ancien, rien d'autre ne bouge) :

```powershell
python outils\eeprom.py lire 00000001
```

```powershell
python outils\eeprom.py ecrire 00000001 SMART-02
```

La lecture sauvegarde d'abord la mémoire d'origine dans `sauvegardes/` (jamais écrasée) ; l'écriture
la refuse tant que cette sauvegarde n'existe pas, et relit ensuite pour vérifier. Débranchez et
rebranchez la clé pour que Windows voie le nouveau numéro. Pour revenir en arrière :
`python outils\eeprom.py ecrire SMART-02 00000001`.

---

## 8. Ce que les programmes enregistrent

| Quoi | Où |
|---|---|
| Réglages (bandes cochées, volume, clés, antennes, largeurs…) | Registre Windows : `HKEY_CURRENT_USER\Software\ETDEL\ScannerCB`, `…\RadioFM`, `…\ScannerLarge` |
| Émissions repérées par le scanner large bande | `%APPDATA%\ETDEL\ScannerLarge\emissions.sqlite` |
| Sauvegardes de la mémoire des clés | `sauvegardes/`, dans le dossier de Sémaphore |

Effacer ces réglages ou cette base ramène simplement aux valeurs par défaut.

---

## 9. Ce que l'on a le droit d'écouter

Les programmes **reçoivent**, ils n'émettent rien. La radiodiffusion et la CB s'écoutent librement.
En revanche, intercepter, enregistrer ou divulguer des **communications privées** est interdit (en
France, article 226-15 du code pénal). Le scanner large bande se contente de repérer la présence des
émissions, sans en écouter le contenu. Renseignez-vous sur les règles qui s'appliquent chez vous.

---

## 10. En cas de souci

- **« Clé SDR introuvable » ou « Access denied »** : le pilote WinUSB n'est pas posé (section 1), ou
  la clé sert déjà à un autre programme — une clé, un programme.
- **Rien ne s'allume, aucune station** : vérifiez l'antenne ; à l'intérieur, près d'un PC, le bruit
  local masque les signaux faibles.
- **Des raies sur les multiples de 28,8 MHz** : ce sont les parasites de la clé, pas des émissions.
- **Le son hache** : un portable sur batterie ralentit le traitement ; branchez-le sur secteur.

---

## 11. Licence

Sémaphore est un **logiciel libre**, distribué sous la licence **GNU General Public License, version 3
ou ultérieure** (GPL-3.0-or-later).

Copyright © 2026 ETDEL.

Vous pouvez utiliser le programme librement, l'étudier, le modifier et le redistribuer — à condition
que toute version redistribuée, modifiée ou non, reste sous la même licence, avec son code source et
la mention de copyright. Le programme est fourni **sans aucune garantie**.

### Conditions additionnelles (article 7)

Elles sont dans le fichier [`NOTICE`](NOTICE), en français et en anglais :

- **Attribution** : toute copie ou version modifiée doit garder, visible pour l'utilisateur et dans sa
  documentation, la mention :

  > Sémaphore, par ETDEL — https://github.com/theptitprince/Semaphore

  Une version modifiée peut la faire précéder de « D'après » et ajouter ses propres crédits, sans la
  retirer ni la masquer. Dans Sémaphore, elle s'affiche dans la barre d'état de chaque programme.
- **Origine** : une version modifiée doit dire clairement qu'elle est modifiée, et ne doit se
  présenter ni comme l'original, ni comme approuvée par ETDEL.

Le texte intégral de la licence est dans le fichier `LICENSE` et sur
<https://www.gnu.org/licenses/gpl-3.0.html>. Chaque fichier source porte l'en-tête de licence
correspondant.

---

*Sémaphore — ETDEL 2026 — GPL-3.0-or-later*
