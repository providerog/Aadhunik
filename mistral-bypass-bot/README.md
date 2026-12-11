<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:fcdd84f17d60dddfb3b81514122e28c1994b5e4a7783592333d5bd8b6aa06f56 -->

# Shortener Redirect Telegram Bot

A standalone Telegram bot that resolves Mistral verification links and detects HTTP redirects, HTML refresh redirects, and simple literal JavaScript redirects on other public sites. It returns the next URL without visiting it.

Some sites require additional provider-specific steps, JavaScript, CAPTCHA, login, or other verification. Those links may not be supported; the bot does not generate new bypass code. The next link may also require verification.

<!-- /coderabbit-ai-generated:v1 -->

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

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:7e5b9e4d72456572e78694b17d94e6b1c2abd41e5ce2242149c04e8487bf2a44 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:6ef440ffaf12ef5552bdfbd076863a69f9fe6ff402d4b0ae0b6fa2c4ececa4c0 -->

Send up to five links directly in a private chat, or use `/bypass https://example.com/short-link`. `/start` shows usage. The bot fetches only public HTTP(S) hosts on standard ports and does not automatically open the returned destination.

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 -->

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
