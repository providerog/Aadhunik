<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:fcdd84f17d60dddfb3b81514122e28c1994b5e4a7783592333d5bd8b6aa06f56 -->

# Shortener Redirect Telegram Bot

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:55fa5a5cd93f08a2afbf1c0848e0649100ce0699360b081c22975b0a3ef09c8a -->

A standalone Telegram bot that resolves Mistral verification links and detects HTTP redirects, HTML refresh redirects, and simple literal JavaScript redirects on other public sites. For recognized Mask Shield launch pages, it also visits the matching Mistral verification page before returning its next URL. It does not visit the returned URL.

<!-- /coderabbit-ai-generated:v1 -->

Some sites require additional provider-specific steps, JavaScript, CAPTCHA, login, or other verification. Those links may not be supported; the bot does not generate new bypass code. The next link may also require verification.

<!-- /coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:611ad07dae9b2dbf4b065f2d48a4f50043fc9f3d2242c95c68682bf434782eb8 -->

## Setup

Requires Python 3.11 or newer and a token from [BotFather](https://t.me/BotFather). The bot uses the Telegram Bot API and only reads `BOT_TOKEN`. You can remove `API_ID` and `API_HASH` from an existing `.env`.

From the repository root, create or edit `mistral-bypass-bot/.env` with `BOT_TOKEN="your_bot_token"`. Then run:

```bash
cd mistral-bypass-bot
set -a
. ./.env
set +a
python3 bot.py
```

Stop any other process polling with the same token before starting this one.

<!-- /coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:7e5b9e4d72456572e78694b17d94e6b1c2abd41e5ce2242149c04e8487bf2a44 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:6ef440ffaf12ef5552bdfbd076863a69f9fe6ff402d4b0ae0b6fa2c4ececa4c0 -->

Send up to five links directly in a private chat, or use `/bypass https://example.com/short-link`. `/start` shows usage. The bot fetches only public HTTP(S) hosts on standard ports and does not automatically open the returned destination.

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:14bf29a056671c572d540629d8e6774f54cb5fa96f6580ddbec915a11fb1eac1 -->

## Docker

From the bot folder:

```bash
docker build -t mistral-bypass-bot .
docker run --rm --env-file .env mistral-bypass-bot
```

For Docker's `--env-file`, write `BOT_TOKEN=your_bot_token` without quotes. Keep your token private.

<!-- /coderabbit-ai-generated:v1 -->

## Tests

```bash
python -m unittest discover -s tests -v
```
