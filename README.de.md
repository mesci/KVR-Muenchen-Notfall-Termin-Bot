# KVR München Notfall-Termin Bot

Überwacht das Münchner Stadtportal auf freie Notfall-Termine (`Notfall-Hilfe Aufenthaltstitel`) und versucht bei Verfügbarkeit zu buchen.

## Funktionen

### 1. Telegram-Benachrichtigung

Bei einem freien Termin schickt der Bot eine Nachricht in eure Telegram-Gruppe. Nach erfolgreicher Buchung (falls aktiviert) eine Bestätigung.

Einrichtung:

1. Bot bei [@BotFather](https://t.me/BotFather) anlegen, Token kopieren.
2. Gruppe erstellen, Bot hinzufügen.
3. In der Gruppe eine Nachricht senden, dann  
   `https://api.telegram.org/bot<DEIN_TOKEN>/getUpdates`  
   öffnen und `chat.id` kopieren (Gruppen-IDs oft negativ).

Werte in `config.py` eintragen. Bei öffentlichem Repo keine echten Tokens committen.

### 2. Automatische Buchung (optional)

Nicht für jedes Formular ausführlich getestet. Mit [DeepSeek](https://platform.deepseek.com) API-Key kann der Bot das Kontaktformular ausfüllen und absenden. Daten kommen aus `config.py` (Name, E-Mail, Telefon, deutscher Begründungstext, optional PDF-Pfad).

`DRY_RUN = False` nur setzen, wenn echte Buchungen gewünscht sind. Bei `DRY_RUN = True` nur Benachrichtigung, kein Absenden.

## Installation

```bash
# config.py anpassen

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

Start (Mac am Netzteil, z. B. mit caffeinate):

```bash
caffeinate -i python bot.py
```

Testmodus:

```bash
python bot.py --test
```

## Freigabezeiten (laut Stadtportal)

Notfall-Termine werktags, ungefähr:

- Mo, Mi, Fr: 06:30 Uhr
- Di, Do: 07:30 Uhr

Standard-Abstand zwischen Versuchen: 15-30 Sekunden (`MIN_DELAY_SECONDS`, `MAX_DELAY_SECONDS`).

## Dateien

| Datei | Zweck |
|-------|--------|
| `config.py` | Zugangsdaten und Personendaten |
| `bot.py` | Hauptskript |
| `requirements.txt` | Abhängigkeiten |

## Hinweis

Inoffizielles Hilfsmittel. Nutzung auf eigenes Risiko. Termine über das offizielle Portal sind kostenlos. Keine Verbindung zur Landeshauptstadt München oder zum KVR.
