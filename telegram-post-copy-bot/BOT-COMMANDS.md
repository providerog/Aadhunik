<!-- coderabbit-ai-generated:v1 -->

# Batch ranges and updates

Only users listed in `OWNER_ID` can use these commands.

## Copy a range

Send `/batch`, then send the first and last post links from the same channel or group in one message, for example:

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:cf2f10bad6fcb6858fb2036c956cdc20a8d9e68946f4e37dd1448611ded748a1 -->

```text
https://t.me/c/1234567890/7 https://t.me/c/1234567890/9
```

<!-- /coderabbit-ai-generated:v1 -->

Both endpoints are included. You can also send the links in separate messages. The previous start-link and count workflow remains accepted. The configured batch limit still applies, and a linked album is copied as a whole.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:f99efcd91b11dbf4c19237962e8a8b29452fd798be1f333252bce81fd17c091c -->

## Batch trial, status and retry

Set the existing destination in `/settings` and select a FileBot with its own media DB. Send `/batch trial` and enter a range of 3–5 posts, counting an album as one post. The trial publishes only posts whose media and new FileBot link can be verified. Its report lists source and destination message IDs or a reason for failure.

Compare every destination post and open each new FileBot link. Check that the original media appear first, followed by the verified files from the original bot link if present. Send `/batch verify` only after all posts match. This unlocks regular `/batch` for the same source, accounts, FileBot, DB and destination. If the third-party bot sends a video without a reply or an album tied to the current request, the post reports a matching failure.

`/batch status` shows the last batch report. `/batch retry` resumes that saved range, leaving successful posts alone. A send with an unknown outcome stops automatic retry: check the destination before taking further action. Posts made before this update have no saved receipts.

## Update the bot

<!-- /coderabbit-ai-generated:v1 -->

Send `/update` in a private chat with the bot. It checks for local tracked changes, performs `git pull --ff-only` on the currently tracked branch, installs dependencies if `requirements.txt` changed, and restarts using the same Python interpreter when code changes. The `.env`, sessions and other local files are not reset. Finish active copies, downloads, logins and settings conversations first. If Git has no upstream, the checkout is dirty, credentials are missing or history diverged, fix that on the server before retrying. Existing installations need one manual pull and restart to receive `/update` itself.
