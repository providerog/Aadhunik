<!-- coderabbit-ai-generated:v1 -->

# Corning Media Automation

One private Telegram controller for an owner and several **already deployed** Corning bots. Each post requires approval. Use only source channels where you have permission to redistribute the selected posts, including via a Corning public link. This project needs no user session.

## Prepare Telegram

1. Create a **separate** automation bot with @BotFather, and get API ID and hash from my.telegram.org. Use your numeric Telegram user ID for OWNER_ID. Start a private conversation with the controller.
2. Make it an administrator in each authorized private source and grant it Post Messages on each private database and destination channel. Keep sources and databases unprotected. Protected posts are rejected. Use distinct channels for each role.
3. For every running Corning bot verify its live deployment's CHANNEL_ID, numeric bot ID (numeric prefix of its own token), and username. Give it administrator and posting rights on that database. Restrict database writes and edits to trusted operators. **Never repoint that bot to another database**: old Corning links depend on its current configuration.
4. In .env set CORNING_BINDINGS to comma-separated username:numericBotId:negativeDatabaseId triples. This is the trusted configuration; Telegram admin membership alone cannot prove another process's CHANNEL_ID. Only the controller's token goes in BOT_TOKEN. Set SOURCE_CHANNELS to comma-separated full negative channel IDs, DESTINATION_CHANNEL to one such ID and LINK_POSITION to before or after. Use a staging destination first.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:2a77cd64c063129da43b8134348910c60998f2e547d3b9d078354ca8c0f1a9b1 -->

## Clone from Aadhunik

On your VPS, clone this branch and enter the project folder:

```sh
git clone --single-branch --branch coderabbit/telegram-media-automation-bot/5969fb87 https://github.com/providerog/Aadhunik.git
cd Aadhunik/corning-media
```

Configure Telegram and Docker as described below. If using this clone, skip the ZIP transfer, unzip and `cd corning-media` steps.

## Android to Ubuntu VPS

<!-- /coderabbit-ai-generated:v1 -->

Download corning-media.zip. In Termux:

```sh
pkg install openssh
termux-setup-storage
scp ~/storage/downloads/corning-media.zip user@VPS_IP:~/
ssh user@VPS_IP
```

On an Ubuntu 24.04 VPS with sudo (skip Docker installation if Docker Engine and Compose v2+ are already installed):

```sh
sudo apt update
sudo apt install -y docker.io docker-compose-v2 unzip nano
sudo systemctl enable --now docker
unzip corning-media.zip
cd corning-media
umask 077
cp -n .env.example .env
chmod 600 .env
nano .env
sudo docker compose config --quiet
sudo docker compose up -d --build
sudo docker compose ps
sudo docker compose logs --tail 40 automation
```

Save nano with Ctrl+O, Enter, Ctrl+X. No inbound application ports required. Re-run up after configuration changes. The named state volume holds data/queue.sqlite and its WAL. Keep the project directory name stable. Back up the whole volume with the worker stopped; never use down -v for upgrades. Use one replica; the process locks the volume. Docker restarts exited workers unless stopped manually. Health checks measure the connected client's event loop heartbeat, not end-to-end delivery. Inspect logs and restart with `sudo docker compose restart automation` if unhealthy.

## Private commands

```text
/filebot add @ExampleBot -1001234567892
/filebot use @ExampleBot
/filebot list
https://t.me/c/1234567890/42
/preview
/confirm 1
```

Submit 1–50 whitespace-separated private post links. One album member selects the group. Wait for the automatic media preview and the matching job number, bot, URL and destination. **Open the link and check its contents before confirming**, especially when onboarding a new bot. /preview resends the pending preview. /confirm ID authorizes that job only. Processing waits at each preview.

- /filebot remove @ExampleBot removes it from the saved list. /filebot off disables new submissions. Both preserve existing jobs and their routes. To revoke a route remove the binding and restart.
- /queue shows up to 50 active or problematic jobs. /queue done shows the last 50 terminal or uncertain jobs.
- /queue pause stops after the current operation; /queue resume continues. /queue cancel drops the first waiting job; /queue discard drops all waiting jobs. In-flight sends and stored uploads are not deleted.
- /queue resolve ID retries a failed job using existing receipts and requires fresh confirmation. For Uncertain, first inspect database and destination history. Use /queue resolve ID retry **only after verifying the send did not happen**. Otherwise /queue resolve ID cancel closes the job without another send; reconcile any missing IDs manually. Cancelled posts can be submitted again.
- Missing rights: check all three channels and both bots. A changed source, database mismatch or edited file blocks delivery. Inspect the source and receipt before retrying. Overlong captions fail instead of truncating.

## Architecture and compatibility

- [Corning 8f110dc](https://github.com/providerog/Corning/tree/8f110dc0bf4eb897e1faf7505bd6414f4a909a82): plugins/link_generator.py, helper_func.py and plugins/start.py implement public links. mapping.py implements that format locally: URL-safe unpadded base64 of get- followed by message ID times absolute database ID, with an optional second endpoint. The encoded payload is the Corning file ID. Ranges must be contiguous and fit 64 characters. Existing Corning access gates still apply. No bot-to-bot chat is needed.
- [Save v3 9c208ed](https://github.com/devgaganin/Save-Restricted-Content-Bot-v3/tree/9c208ed8f184511a8d6de2c716952fadb8cfc5e6): shared_client.py and plugins/batch.py use multiple clients, JSON batch progress and direct sends. This independent implementation adopts sequential processing and Telegram file reuse with one Pyrofork bot. No login, download fallback or protection bypass.
- app.py accepts incoming owner DMs only. queue_store.py stores settings, job snapshots, upload receipts and events. Each job binds source, album members, numeric bot ID, username, database, destination and link position at submission or first read. The jobs.data JSON includes uploads, token, link and published IDs. Duplicate detection is per source member and destination.
- worker.py checks current channel rights and binding, snapshots the source, sends cached media, validates returned channel and ordered file identities, records IDs, then reads those exact IDs back. Approval repeats verification and recomputes the link. No search for the newest file. Telegram does not offer an atomic lock across channels: later database edits, username transfers or incorrect external configuration cannot be ruled out by this worker.
- Videos, photos, documents, audio and GIF animations reuse existing files without transcoding. Albums use Telegram media groups. Caption entities retain UTF-16 offsets; the link goes on the first caption or first item. Single posts retain HTTP(S) URL buttons only. Telegram can normalize whitespace and restrict metadata. Callbacks and album keyboards are omitted.
- Processing resumes after restart. Interrupted Uploading or Publishing becomes Uncertain. Safe temporary errors retry up to three times with backoff or FloodWait. Ambiguous sends require inspection. SQLite events persist status changes and sanitized errors.

## Validation

Run `python -m pip install -r requirements.txt` and `python -m unittest -v` from this directory in a Python 3.13 virtual environment. Eight tests passed inside the Docker image using synthetic Telegram responses: ordered 20-post processing, bot switching and duplicates, albums and gaps, caption offsets, stale receipts, changed files, restart and link failure recovery, protection and ambiguous uploads. Compose config passed. The sandbox build needed host networking for DNS.

Before production, test all media types on private staging channels, open the preview link in each Corning bot, check file names, entities and order, confirm and compare the destination. Restart with a pending preview, revoke posting rights and verify rejection, then restore rights and resolve. Live Telegram, external Corning delivery and a VPS reboot have not been exercised.

## Publish a standalone repository

Create an empty private GitHub repository named corning-media. In a fresh extracted directory outside any existing checkout, with Git and your GitHub SSH key configured:

```sh
git init -b main
git add .
git status --short
git commit -m "Add Corning media automation worker"
git remote add origin git@github.com:providerog/corning-media.git
git push -u origin main
```

Keep .env and data/ out of Git.
