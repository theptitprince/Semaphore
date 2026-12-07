<div align="center">

# Sémaphore — Radio watch with SDR dongles

**Three programs to listen to and watch the airwaves with RTL-SDR dongles: a CB scanner with
activity lights, an FM radio with a tuning dial and RDS, and a wideband scanner that shares the
whole spectrum between several dongles.**

![Version](https://img.shields.io/badge/version-0.10.1-2ea44f)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![PySide6](https://img.shields.io/badge/UI-PySide6%20(Qt)-41CD52?logo=qt&logoColor=white)
![NumPy / SciPy](https://img.shields.io/badge/maths-NumPy%20%2F%20SciPy-013243?logo=numpy&logoColor=white)
![RTL-SDR](https://img.shields.io/badge/hardware-RTL--SDR-8A2BE2)
![Platform](https://img.shields.io/badge/platform-Windows-0078D6?logo=windows&logoColor=white)
![License](https://img.shields.io/badge/license-GPL--3.0--or--later-blue)
![Status](https://img.shields.io/badge/status-in%20development-orange)

</div>

[Français](README.md) · **English**

---

> [!NOTE]
>
> **Windows, Python 3.10 or newer, and at least one RTL-SDR dongle** (RTL2832U chip, for example a
> Nooelec NESDR SMArt). The only installation trap is the **WinUSB driver**, installed once with Zadig
> (section 1). Without a dongle, each program also runs in **simulation**. And nothing replaces a real
> antenna: the small antennas shipped with the dongles receive poorly below 100 MHz.

**Who it is for.** Anyone who wants to see and hear what is on the air around them: CB and its 240
channels, FM radio with its RDS information, and the rest of the spectrum — beacons, repeaters,
aviation, connected devices — found and sorted automatically.

The interface is in French.

Current version: 0.10.1 — the release history is in [CHANGELOG.md](CHANGELOG.md) (in French).

## Contents

- [1. Installation](#1-installation)
- [2. The files](#2-the-files)
- [3. Starting the programs](#3-starting-the-programs)
- [4. The CB scanner](#4-the-cb-scanner)
- [5. The FM radio](#5-the-fm-radio)
- [6. The wideband scanner](#6-the-wideband-scanner)
- [7. Several SDR dongles](#7-several-sdr-dongles)
- [8. What the programs store](#8-what-the-programs-store)
- [9. What you may listen to](#9-what-you-may-listen-to)
- [10. Troubleshooting](#10-troubleshooting)
- [11. License](#11-license)

---

## 1. Installation

### Python and the libraries

Install **Python 3.10 or newer** from <https://www.python.org/downloads/> (tick `Add Python to PATH`),
then, in the Sémaphore folder:

```powershell
python -m pip install -r requirements.txt
```

This installs NumPy, SciPy, PySide6 (the interface), sounddevice (audio) and pyrtlsdr with the dongle
library (`librtlsdr`, bundled for Windows).

### The dongle driver (once)

Windows cannot talk to an RTL-SDR dongle until the **WinUSB** driver is installed:

1. plug in the dongle;
2. download **Zadig** from <https://zadig.akeo.ie> and run it;
3. *Options* menu → tick *List All Devices*, then choose **Bulk-In, Interface (Interface 0)**;
4. **WinUSB** driver, then *Replace Driver*.

Repeat for each new dongle (a known dongle keeps its driver, even when plugged in elsewhere).

---

## 2. The files

Get the repository (**Code → Download ZIP**, or `git clone
https://github.com/theptitprince/Semaphore.git`).

| File or folder | Role |
|---|---|
| `cbscanner/` | the CB scanner, and what the three programs share (dongle access, signal processing, RDS, theme) |
| `radio_fm.py` | the FM radio |
| `sdrscan/` | the wideband scanner |
| `outils/eeprom.py` | read, back up and rename a dongle's identity memory (section 7) |
| `requirements.txt` | the libraries to install |
| `CHANGELOG.md` | the release history |
| `LICENSE`, `NOTICE` | the license and its additional terms (section 11) |

---

## 3. Starting the programs

From the Sémaphore folder:

```powershell
python -m cbscanner
```

```powershell
python radio_fm.py
```

```powershell
python -m sdrscan
```

Without a dongle, add `--simu` to the CB scanner or the wideband scanner: they then run on simulated
traffic. `python radio_fm.py 99.5` opens the radio on a frequency; `python radio_fm.py --scan` lists the
stations received without opening a window.

A dongle serves **one program at a time**: with two dongles, the CB scanner can run on one and the
radio on the other.

---

## 4. The CB scanner

![The CB scanner: bands C, D and E watched, active channels lit, listening to channel 33 in USB](docs/captures/scanner_cb.png)

- **All channels at once**: the dongle sees 2 MHz at a time, so the 40 channels of the legal band
  (26.965 – 27.405 MHz) are watched simultaneously, without sweeping. The A to F bands of "240-channel"
  radios are ticked in the right-hand panel; the lower ones are blue, the upper ones orange.
- **One light per channel** that comes on when someone transmits, and the **En cours** (on air) strip
  at the top listing the active channels: click a channel or a chip to listen to it.
- **Modulation recognised automatically**: AM, FM, USB or LSB; it can be forced. The **clarifier**
  (±5 kHz) corrects an SSB station slightly off frequency; the **signal window** shows the spectrum and
  waterfall of the channel being heard.
- **Squelch**: audio is muted while the channel is silent.
- **Panorama**: the whole CB band as a waterfall, without detection filters, to see everything on the
  air — including off-channel signals. With a single dongle, audio is muted meanwhile.

| The signal window (here upper sideband) | The panorama of the whole CB band |
|---|---|
| ![Spectrum and waterfall of the channel being heard, modulation recognised as USB](docs/captures/scanner_cb_signal.png) | ![Waterfall of the whole CB band, bands A to F](docs/captures/scanner_cb_panorama.png) |

*Screenshots taken in simulation mode (`--simu`).*

---

## 5. The FM radio

- A **dial** for the whole band (87.5 – 108 MHz) and a **large waterfall**: tune by clicking, dragging,
  with the mouse wheel or the keyboard (← →: 50 kHz, Page↑ Page↓: 1 MHz). The tinted frame on the dial
  shows the area displayed; drag its edges to change its width.
- A **detail waterfall** of the station being heard (±100 kHz).
- **RDS**: station name, broadcast text, programme type, PI code, and *traffic*, *announcement* and
  *alarm* lights.
- **The whole band**: with a second dongle, an 87.5 – 108 MHz waterfall runs continuously; with only
  one, the *Panorama* button shows it while muting the audio, and clicking a station goes back to it.
- Mono audio; stereo is not decoded.

---

## 6. The wideband scanner

It **continuously sweeps every frequency the plugged-in dongles can receive** (24 to 1766 MHz for
common dongles) and builds the list of **what is on the air**, without listening to anything.

![The wideband scanner: map of the whole band with the position of both dongles, zoom on the FM band, transmissions listed by category](docs/captures/scanner_large_bande.png)

*Screenshot taken in simulation mode, with two dongles.*

- **Sharing between dongles**: the range is cut into 1.8 MHz slices; each free dongle takes the slice
  read longest ago among those its **antenna** receives best. Identical dongles split the band (half a
  band apart for two); a slice that has waited too long is taken by any dongle able to receive it.
- **Time for a full sweep**: one dongle makes about 12 hops per second, i.e. a full sweep of
  24 – 1766 MHz in ~70 s; two dongles, ~35 s. A short transmission can therefore be missed.
- **The whole-band map**, in 200 MHz rows: the level received, the **position of each dongle**
  (numbered marker) and the **freshness** of the sweep (white strip); a click places the **zoom**
  (spectrum and waterfall).
- **"Dans les airs"** (on the air): the transmissions found, grouped by category (broadcasting,
  aviation, mobile networks…), with their width, level, presence and **probable service** taken from a
  simplified frequency plan (France / Europe) — a label, not a decoding. Columns move by dragging their
  header; a double-click shows the transmission in the zoom.
- **Dongle spurs** (lines on multiples of 28.8 MHz, made by the dongle itself) are filed separately.
- **Dongles and their antennas**: the table lists the dongles plugged in and what they can receive;
  choose each one's antenna there (14 types, with the tuned frequency for adjustable antennas). Other
  dongle families (HackRF, Airspy, SDRplay, Pluto, LimeSDR, bladeRF, FUNcube, USRP) are recognised but
  **not driven yet**; their specifications are still to be checked. An unknown dongle can be set up by
  hand.

---

## 7. Several SDR dongles

Each program remembers its dongles by their **serial number**. But unbranded dongles often all leave
the factory with the same number, `00000001`: two of them would be mixed up.

`outils/eeprom.py` fixes this by changing **only the dongle's serial number** (same length as the old
one, nothing else moves):

```powershell
python outils\eeprom.py lire 00000001
```

```powershell
python outils\eeprom.py ecrire 00000001 SMART-02
```

Reading (`lire`) first backs up the original memory in `sauvegardes/` (never overwritten); writing
(`ecrire`) refuses to run until that backup exists, then reads back to check. Unplug and replug the
dongle so that Windows sees the new number. To go back:
`python outils\eeprom.py ecrire SMART-02 00000001`.

---

## 8. What the programs store

| What | Where |
|---|---|
| Settings (ticked bands, volume, dongles, antennas, widths…) | Windows registry: `HKEY_CURRENT_USER\Software\ETDEL\ScannerCB`, `…\RadioFM`, `…\ScannerLarge` |
| Transmissions found by the wideband scanner | `%APPDATA%\ETDEL\ScannerLarge\emissions.sqlite` |
| Backups of the dongles' memory | `sauvegardes/`, in the Sémaphore folder |

Deleting these settings or this database simply brings back the defaults.

---

## 9. What you may listen to

The programs **receive**; they transmit nothing. Broadcasting and CB may be listened to freely. On the
other hand, intercepting, recording or disclosing **private communications** is forbidden (in France,
article 226-15 of the penal code). The wideband scanner only detects the presence of transmissions,
without listening to their content. Check the rules that apply where you live.

---

## 10. Troubleshooting

- **"Clé SDR introuvable" or "Access denied"**: the WinUSB driver is not installed (section 1), or the
  dongle is already used by another program — one dongle, one program.
- **No lights, no station**: check the antenna; indoors, close to a PC, local noise hides weak signals.
- **Lines on multiples of 28.8 MHz**: these are dongle spurs, not transmissions.
- **Choppy audio**: a laptop on battery slows down processing; plug it into the mains.

---

## 11. License

Sémaphore is **free software**, distributed under the **GNU General Public License, version 3 or later**
(GPL-3.0-or-later).

Copyright © 2026 ETDEL.

You may use the program freely, study it, modify it and redistribute it — provided that any
redistributed version, modified or not, stays under the same license, with its source code and the
copyright notice. The program comes **without any warranty**.

### Additional terms (section 7)

They are in the [`NOTICE`](NOTICE) file, in French and English (the French text prevails):

- **Attribution**: every copy or modified version must keep, visible to the user and in its
  documentation, the notice:

  > Sémaphore, par ETDEL — https://github.com/theptitprince/Semaphore

  A modified version may prefix it with "D'après" (or "Based on") and add its own credits, without
  removing or hiding it. In Sémaphore, it is shown in the status bar of each program.
- **Origin**: a modified version must state clearly that it has been modified, and must not present
  itself as the original, nor as endorsed by ETDEL.

The full license text is in the `LICENSE` file and at <https://www.gnu.org/licenses/gpl-3.0.html>.
Each source file carries the corresponding license header.

---

*Sémaphore — ETDEL 2026 — GPL-3.0-or-later*
