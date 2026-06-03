# KVR Munich emergency appointment watcher

Polls the Munich city portal for emergency residence permit appointments (`Notfall-Hilfe Aufenthaltstitel`) and tries to book when a slot appears.

## What it does

### 1. Telegram alerts

When a slot is detected, the bot sends a message to your Telegram group. When booking finishes (if enabled), it sends a confirmation.

Setup:

1. Create a bot via [@BotFather](https://t.me/BotFather), copy the token.
2. Create a group, add the bot (and anyone who should see alerts).
3. Send any message in the group, then open  
   `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates`  
   and copy `chat.id` (group ids are usually negative).

Put both values in `config.py`. Do not commit real tokens if the repo is public.

### 2. Automatic booking (optional)

Not battle-tested for every form layout. If you set a [DeepSeek](https://platform.deepseek.com) API key, the bot can try to fill the contact form and submit after a slot is found. It uses your data from `config.py` (name, email, phone, German note text, optional PDF upload path).

Set `DRY_RUN = False` only when you are ready for real submissions. With `DRY_RUN = True`, it still alerts on slots but does not submit.

## Setup

```bash
# edit config.py with your tokens and personal data

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

Run (keep Mac awake on power):

```bash
caffeinate -i python bot.py
```

Test mode (does not poll for real slots the same way):

```bash
python bot.py --test
```

## Slot release times (Munich site)

Emergency slots are released on weekdays only, roughly:

- Mon, Wed, Fri: 06:30
- Tue, Thu: 07:30

The bot polls every 15-30 seconds by default. Shorten `MIN_DELAY_SECONDS` / `MAX_DELAY_SECONDS` near release time if you want; longer intervals reduce load on the site.

## Files

| File | Purpose |
|------|---------|
| `config.py` | Tokens and personal data (edit before run) |
| `bot.py` | Main script |
| `requirements.txt` | Dependencies |

## Disclaimer

Unofficial tool. Use at your own risk. Appointments on the official Munich portal are free; ignore paid third-party offers. This project is not affiliated with the City of Munich or KVR.
