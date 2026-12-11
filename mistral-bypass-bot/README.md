<!-- coderabbit-ai-generated:v1 -->

# Mistral Redirect Telegram Bot

A standalone Telegram bot that resolves the verification step of a `links.apps.mistral.run/redirect/` link and returns the next URL. The next site may require its own verification; this bot does not bypass that step.

## Setup

Requires Python 3.11. Obtain `API_ID` and `API_HASH` from [Telegram](https://my.telegram.org/) and a bot token from [BotFather](https://t.me/BotFather).

```bash
cd mistral-bypass-bot
python3.11 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
export API_ID="your_api_id"
export API_HASH="your_api_hash"
export BOT_TOKEN="your_bot_token"
python bot.py
```

Send `/bypass https://links.apps.mistral.run/redirect/LINK` to the bot in a private chat. `/start` shows usage.

## Docker

```bash
docker build -t mistral-bypass-bot .
docker run --rm -e API_ID -e API_HASH -e BOT_TOKEN mistral-bypass-bot
```

Set the three environment variables in your shell before running the container. Keep these credentials private.

## Tests

```bash
python -m unittest discover -s tests -v
```
