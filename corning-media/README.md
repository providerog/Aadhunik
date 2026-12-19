<!-- coderabbit-ai-generated:v1 -->

# Corning Media Automation

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:d32de6810ab9039fc0b54a7fd358bcd4f1c22cec01ae5293f5aee7f0e7601ad2 -->

One private Telegram controller for an owner and several **already deployed** Corning bots. Each post requires approval. Use only source channels where you have permission to redistribute the selected posts, including via a Corning public link. A Telegram user session can read a joined source where the bot is not an administrator.

<!-- /coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:df258122d06da6d577feaa148c93a5fcbaf9204609f5c8cede877f8bd4d3e1d4 -->

## Prepare Telegram

1. Create a separate automation bot with @BotFather. Get API ID and hash from my.telegram.org. Start a private conversation with the controller and record your numeric Telegram user ID.
<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:2e7f1caeb807e89dca91099b58ea4a9225e16324bac4b8396c06e23ca72e7ecf -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:4001813cdc31f276c3cf23b0b299da0e380fe3bff572a579243c30e1979c29c9 -->

2. Connect a Telegram user account that is already a member and can read the source. The user account is required for sources with forwarding restricted. Grant the controller bot administrator and Post Messages rights on each database and destination channel. Database channels must be unprotected. Use different channels for each role.

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 -->
3. For each running Corning bot verify its actual `CHANNEL_ID` and username. Make that bot an administrator with posting rights on its own database. Restrict database writes and edits to trusted operators. Changing its database changes the meaning of old links.
4. Put only `API_ID`, `API_HASH`, the controller's `BOT_TOKEN`, and `OWNER_ID` in `.env`. For a private GitHub repository, also provide an optional read-only `GITHUB_TOKEN` for the updater. Add sources, destination, bots and position through the private Telegram chat. The bot/database pairing is trusted owner input: admin membership cannot prove another process's `CHANNEL_ID`. Use staging channels first.

Existing `.env` routing fields remain supported and are loaded until the first Telegram configuration change; afterward the persistent SQLite settings take precedence.


<!-- /coderabbit-ai-generated:v1 -->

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

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:096e3e98daa25bbdebcafc28133f7c54530f4544d1434052a9b8cece6d95634d -->

## Private commands

In the controller bot's private chat, signed in as the configured owner:

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:24c0ff37235cf9515f373b66a8e350ca8b0536daa49b84f57e5d3db629c76373 -->

```text
/start
/login
/settings
/source add -1001234567890
/destination set -1001234567891
/filebot add @ExampleBot -1001234567892
/filebot use @ExampleBot
/position after
https://t.me/c/1234567890/42
/preview
/confirm 1
```

<!-- /coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:666e67a1acd66a762383636840ba6e9db3b18070f9982af41ac3b0fbc283d6f7 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:abee5cb1cfc454c3d303f89eb1b51c3dd5c314f18c48191aca873269acdaa3a8 -->

Use `/login` in the owner-only private bot chat to connect the Telegram user account, then follow the prompts. `/login cancel` cancels an unfinished login; `/logout` removes the connected session. The account must already be a member of the source. `/source add ID` checks the exact channel ID, membership and read access; it does not require source admin rights. Forward-restricted sources require the user session. If no user is connected, the existing bot-admin flow remains available for unprotected sources. Adding a source means you assert permission to republish its content.

If Telegram rejects an expired login code, use `/login qr` in the owner-only bot chat. On a screen where the QR can be displayed, open the bot chat. In an already signed-in Telegram app, open Settings > Devices > Link Desktop Device and scan the QR. A second device or screen is usually needed. The QR refreshes automatically; `/login cancel` stops the attempt. If two-step verification is requested, send the password only to your own trusted bot. Bot chats are not end-to-end encrypted: the QR can authorize access to your account, so never share it. The bot deletes the QR message after use or cancellation when Telegram permits, but cannot erase copies or backups. Live Telegram compatibility must be verified with an authorized account.

<!-- /coderabbit-ai-generated:v1 -->

The old Save bot's login is not automatically shared with this bot: connect the same account here once. Bot chats are not end-to-end encrypted. Enter phone, login code and any two-step password only in your own trusted bot, never in a support chat. The bot attempts to delete each credential message before processing it and aborts if deletion fails; this does not guarantee deletion from copies or backups. The user session is encrypted in the persistent volume using a key derived from `API_HASH`; changing that value requires logging in again. Back up the volume securely.

`/source remove ID` removes an authorized source. `/position before` places the link first. The controller bot validates database and destination admin permissions independently and rechecks them before processing. Verify that each Corning deployment actually uses the database supplied in `/filebot add`: this is trusted owner input. Existing bot usernames cannot be rebound to a different database because their previous links depend on that pairing. Settings are saved in SQLite.

<!-- /coderabbit-ai-generated:v1 -->

Submit 1–50 whitespace-separated private post links. One album member selects the group. Each post waits for approval. **Open the preview link and check its contents before confirming.** `/preview` resends it. `/confirm ID` approves the matching job.

- `/filebot list`, `/filebot remove @ExampleBot` and `/filebot off` manage selection. Removal does not cancel existing jobs.
- `/queue` shows active and problematic jobs; `/queue done` shows recent completed jobs.
- `/queue pause` stops after the current operation; `/queue resume` continues. `/queue cancel` drops the first waiting job; `/queue discard` drops all waiting jobs.
<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:8d997de3b609b62b9abd8eef5ad543d137650d7a720696ec1ace211fabba2943 -->

- `/queue resolve ID` retries a failed job using its existing receipt and requires fresh confirmation.
- If the database upload is visible and the job is marked **Uncertain** during upload, inspect the actual post in the configured Corning database and enter `/queue resolve ID upload DB_MESSAGE_ID [DB_MESSAGE_ID ...]`. Supply every album message ID in order. The bot checks the job's upload window, channel, captions, album and media before it uses those messages for a new preview. Open the Corning link and verify it before running `/confirm ID`.
- Use `/queue resolve ID retry` only after verifying the send did not happen, or `/queue resolve ID cancel` to close an uncertain job. Never reuse IDs from the source or destination channel.

<!-- /coderabbit-ai-generated:v1 -->
- Changing a source, destination, or binding can cause older queued jobs to fail their rechecks. Overlong captions fail instead of being truncated.

## Update from Telegram

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:ab3f17389d6bd108d18df003ff59ea702a99b6c88bfdb7a49ef1ea45c29fd8fb -->

After the initial installation, send `/update` or press the Update keyboard button in the owner's private chat. The updater checks the configured origin and branch, refuses tracked local changes, fetches only fast-forward changes, rebuilds both images and replaces the automation and updater services. It waits for their health checks. The queue waits during the update, and the bot reports success or failure. Use `/update status` to check progress or `/update cancel` to cancel a request that has not started. An update already running cannot be cancelled.

<!-- /coderabbit-ai-generated:v1 -->

The updater requires a Git clone of this exact branch. A private GitHub repository needs a read-only token in `GITHUB_TOKEN` at initial installation. Keep that token private. The updater mounts the Docker socket and consequently has administrator-level control of the VPS Docker daemon. The automation container does not mount it. Keep the GitHub branch, bot token and owner account secure.

For an existing installation made before the updater was added, install it once from the VPS:

```sh
cd Aadhunik/corning-media
git pull --ff-only
sudo docker compose up -d --build
```

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:990b9941ce13b08bde1d1dc5d449fbd6bb6250eaf7422a1a82b4ea4473e7d86c -->

If the updater, network, credentials or Docker daemon are unavailable, VPS access may be needed for repair.

<!-- /coderabbit-ai-generated:v1 -->



<!-- /coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:0e6966dc61c29621296db08c5023533ddeaae924022197d0457c88c889f9afd4 -->

## Forward-restricted sources

The original project brief prohibited bypassing content protection. The owner subsequently requested forward-restricted source support, so an authorized logged-in user session can now process such sources. Membership and exact channel checks still apply, and adding a source asserts permission to republish. Database protection and publishing permissions are still enforced. If Telegram denies access or the uploaded file cannot be verified, the job stops without publishing.

## Architecture and compatibility

<!-- /coderabbit-ai-generated:v1 -->

- [Corning 8f110dc](https://github.com/providerog/Corning/tree/8f110dc0bf4eb897e1faf7505bd6414f4a909a82): plugins/link_generator.py, helper_func.py and plugins/start.py implement public links. mapping.py implements that format locally: URL-safe unpadded base64 of get- followed by message ID times absolute database ID, with an optional second endpoint. The encoded payload is the Corning file ID. Ranges must be contiguous and fit 64 characters. Existing Corning access gates still apply. No bot-to-bot chat is needed.
<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:2db95deb922f25ad93a83cdafd292a8674ea2f69627a1779f488f81b84ea7582 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:6f7c1f349a92a0cc44b8a0d599dd404a1968a57f7ffd914c35aceb4d0bb5259e -->

- [Save v3 9c208ed](https://github.com/devgaganin/Save-Restricted-Content-Bot-v3/tree/9c208ed8f184511a8d6de2c716952fadb8cfc5e6): shared_client.py, plugins/login.py and plugins/batch.py use a user account and bot clients. This independent implementation supports owner-only user login, sequential processing and verified transfer of accessible media, including forwarding-restricted sources.

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 -->
- app.py accepts incoming owner DMs only. queue_store.py stores settings, job snapshots, upload receipts and events. Each job binds source, album members, numeric bot ID, username, database, destination and link position at submission or first read. The jobs.data JSON includes uploads, token, link and published IDs. Duplicate detection is per source member and destination.
<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:e1326817d7e8c85ddcb56df3bf68a914fb5b4f5dddaa1560897ae29baaa85574 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:3a21d54c57d0ad1dac86679753e54d314051e8c22922d8715ad46f9eb27a8f90 -->

- worker.py reads the exact configured source through the logged-in user when available and checks database/destination access through the bot. It snapshots the source and first attempts cached media reuse with identity validation. If Telegram rejects a cross-account reference, it downloads accessible media through the user session, uploads it through the bot and verifies each database file against the source bytes before link generation and before publication. Upload IDs, source hashes and identities are bound to the job receipt. Approval repeats verification and recomputes the link. Telegram does not offer an atomic lock across channels: later database edits, username transfers or incorrect external configuration cannot be ruled out.

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 -->
<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:9d4f24d30a5ddaf8c3253b556fc28a0c9cc7aaf753b88a988d085aa6ae68c816 -->

- Videos, photos, documents, audio and GIF animations use cached media when Telegram accepts the original reference. Albums preserve source order. When upload fallback is needed, Telegram may transform an image; if the database bytes do not exactly match, the job fails rather than publishing an unverified link. Temporary downloads are private and cleaned after use or restart. Caption entities retain UTF-16 offsets; the link goes on the first caption or first item. Single posts retain HTTP(S) URL buttons only. Callbacks and album keyboards are omitted.

<!-- /coderabbit-ai-generated:v1 -->
- Processing resumes after restart. Interrupted Uploading or Publishing becomes Uncertain. Safe temporary errors retry up to three times with backoff or FloodWait. Ambiguous sends require inspection. SQLite events persist status changes and sanitized errors.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:29f3d6b650720df764b72e0123a9c27d3a533da24e38f92ebf040953e9a200a6 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:ccd988753c2be4890e6680aed41b94a25139815d0e460a1e3e2f0eaab738bb24 -->

## Troubleshooting replies

Run `sudo docker compose ps` and `sudo docker compose logs --tail=80 automation` from this directory. “Started” means the container started; “Telegram connected” shows that the bot authenticated and names the connected bot. If the service restarts or is unhealthy, check the startup error type. If it connects but does not reply, send `/start` to that bot in a private chat from the account whose numeric ID is configured as `OWNER_ID`. To check the configured ID locally:

```sh
sudo docker compose exec -T automation python -c 'import os; print("OWNER_ID:", os.getenv("OWNER_ID"))'
```

A reply error is logged by exception type only. Never share bot tokens, API hashes or credentials when asking for help.

## Validation

<!-- /coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:c56f0168eda82c832d731ec4232b8433b076c18767bebf6b69c1f5c24aa5946e -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:84a0ed45448183985ca24c0176ada8d1b61f2154e2fa916a9aaffd38429cd645 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:cc48cdb77dbc95b73f501a65426e5e34d3a33728993c5ef078ee7d589f169ce6 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:00546dc53e5b2eb3d679451a739150191aaf93479590157151b892ccc170610a -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:66527199d73d93a1b0eacb26f81c29a518a9dc5018b4a1432ad7da83532043fd -->

Run `python -m pip install -r requirements.txt` and `python -m unittest -v` in a Python 3.13+ virtual environment. Fifty-three tests passed with synthetic Telegram responses and a disposable Git repository, covering QR login, user-session login, forwarding-restricted sources, membership, protected databases, ordered albums, media mismatch blocking, queue and update recovery. A Docker Compose test previously replaced both the updater and a healthy synthetic service. Live Telegram authentication and media transfer remain unverified.

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 -->

Before production, test all media types on private staging channels. Open the preview link for every Corning bot, check the file, filename, caption and order, then compare the destination. Live Telegram, external Corning delivery, updating an actual VPS and VPS reboot have not been exercised.


<!-- /coderabbit-ai-generated:v1 -->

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
