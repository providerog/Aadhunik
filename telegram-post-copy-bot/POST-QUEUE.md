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

<!-- /coderabbit-ai-generated:v1 --> <!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:23f15c0843397ff06cde778179a4e43fd6407bb047ce6b94c4aad206376ef070 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:fb132e8c5909b152d17559839394d1bcfa22a5e472e073c7a9e26dc4c2bd3146 -->

Sirf current request se judi files automatic process hoti hain. Agar source bot files ko request se link nahi karta, queue rukti hai aur koi post publish nahi hoti. Aage badhne ke liye /queue skip use karein. Agar pichli posting ka result unknown tha, retry se pehle destination check karein.

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 -->

`/stop` queue cancel karta hai aur waiting posts hata deta hai. Bot restart hone par memory mein rakhi queue clear ho jati hai. Queue band hone tak `/update`, login aur copy settings badalna rukta hai. Agar forwarded album ka original channel `/login` account ko accessible na ho, us album ka original post link bhejna hoga.

Telegram test account aur channels ke bina ye flow sirf local synthetic tests se check hua hai.
