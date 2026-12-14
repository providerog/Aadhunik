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

## Update the bot

Send `/update` in a private chat with the bot. It checks for local tracked changes, performs `git pull --ff-only` on the currently tracked branch, installs dependencies if `requirements.txt` changed, and restarts using the same Python interpreter when code changes. The `.env`, sessions and other local files are not reset. Finish active copies, downloads, logins and settings conversations first. If Git has no upstream, the checkout is dirty, credentials are missing or history diverged, fix that on the server before retrying. Existing installations need one manual pull and restart to receive `/update` itself.
