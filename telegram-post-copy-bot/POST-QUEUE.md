<!-- coderabbit-ai-generated:v1 -->

# Post queue

Queue owner ke liye hai. Pehle `/login`, `/setbot`, `/settings` ka destination aur zaroorat ho to `/filebot add @example_bot -1001234567890` set karein.

1. Bot ki private chat mein `/queue` bhejein.
<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:ea9bad6adfc10b63a65c5d60e8138bd3ee82a56fa9ae0beb079129386338631c -->

2. Ek message mein kai Telegram post links alag lines par bhejein, ya posts forward karein. Har input ka **Added** confirmation aane dein.
3. Saare confirmations aane par `/queue done` bhejein. Bot posts ko bhejne ke order mein ek-ek karke process karega. Processing start hone ke baad naye posts ke liye agli queue banayein. `/queue status` se progress dekhein.

<!-- /coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:ea16e5cbd183db1e7f88640d2a89e2ffa30856c8a175dc01c7d82d85dc0942ab -->

Queue mein kisi file ko manually select nahi karna padta. Har post ka pehla bot link process hota hai; media ke saath sirf “Here is your link🖇️:” aur selected bot ka link quote mein rehta hai. Bina bot link wali post skip hoti hai.

<!-- /coderabbit-ai-generated:v1 --> Agar source bot kisi media reply ko current request se clearly link nahi karta, queue galat media bhejne se bachne ke liye pause hoti hai. Kuch Corning jaise source bots aise replies bhejte hain, isliye un par queue pause ho sakti hai; sirf serial processing se unki matching prove nahi hoti. Source aur destination check karke `/queue retry` ya `/queue skip` bhejein. Retry se pehle destination check karein: agar pichli posting ka result unknown raha ho to duplicate ho sakta hai. Existing `/single` aur `/batch` mein ambiguous files ki owner selection available hai.

`/stop` queue cancel karta hai aur waiting posts hata deta hai. Bot restart hone par memory mein rakhi queue clear ho jati hai. Queue band hone tak `/update`, login aur copy settings badalna rukta hai. Agar forwarded album ka original channel `/login` account ko accessible na ho, us album ka original post link bhejna hoga.

Telegram test account aur channels ke bina ye flow sirf local synthetic tests se check hua hai.
