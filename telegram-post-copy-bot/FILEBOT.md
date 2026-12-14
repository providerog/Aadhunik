<!-- coderabbit-ai-generated:v1 -->

# File-sharing bot link conversion

Ye feature owner ke liye hai. `/single` aur `/batch` ke normal destination ko `/settings` mein set karein aur `/setbot` se posting bot configure karein.

## Setup

1. `/login` se us Telegram account mein login karein jo source channel aur source bots access kar sakta hai.
2. Is account ko target file-sharing bot ke DB channel mein post karne wala admin banayein. Target bot bhi us channel ka admin ho. Target bot ko Corning ke `get-...` deep links support karne chahiye.
3. Control bot ki private chat mein `/filebot add @example_bot -1001234567890` bhejein. Ye pehla bot select bhi kar dega. `/filebot list` saved bots dikhata hai; `/filebot use @example_bot`, `/filebot remove @example_bot` aur `/filebot off` se selection badlein ya band karein. `/filebot` bina arguments ke help dikhata hai. Ye usernames aur DB channel IDs hain; bot token share karne ki zaroorat nahi hai.
4. `/single` ya `/batch` se source post link bhejein. Agar post mein supported Telegram bot deep link mila to uske media ko target DB channel mein store karke naya link post mein lagaya jayega.

## Media selection

Source bot ka join, verification aur premium aap khud apne `/login` account par poora karein. Agar file turant na aaye, source bot check karke retry karein. <!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:6a7bd8e43901ab56c0bf39a5dc60b5347d56260529bfeccce613214dee0f1fa5 -->

Bot sirf us request se clearly linked replies automatic select karta hai. Automatic selection kuch seconds tak naye replies na aane par shuru hoti hai; uske baad bahut late aane wali files miss ho sakti hain.

<!-- /coderabbit-ai-generated:v1 --> Baaki candidates ke liye owner ko preview ya filename, size aur message number dikhte hain. Sahi files select karke **Confirm** dabayein; late files ke liye **Refresh** use karein. Zaroorat ho to original source-bot chat mein files check karein. `/stop` ya **Cancel** se selection rukti hai. Batch selection ke dauran wait karegi. Ek request mein maximum 30 candidates dikhaye jaate hain.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:09f8193037ae52f8fa24d30e3e205d9125d78c3a50ce2336a04e10a71949d4a8 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:480f4b95e53098aa3a29e938539ffc830094c91d913ae120161c290fb5b78511 -->

/single, /batch aur /queue mein media rakha jata hai. Caption mein sirf “Here is your link🖇️:” aur pehla bot link quote mein aata hai; extra text aur buttons hatte hain. Bina bot link wali post skip hoti hai.

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 --> File-sharing bot apne retrieval settings ke mutabik files dikha sakta hai aur Corning files ko album ki jagah alag messages mein bhej sakta hai. Agar stored file IDs ke beech koi aur DB message aa jaye, link nahi banega. Upload ya post fail hone par kuch uploaded files DB channel mein reh sakti hain.

Ye integration Telegram credentials ke bina local tests se verify ki gayi hai; pehle apne test channels aur bots par check karein.
