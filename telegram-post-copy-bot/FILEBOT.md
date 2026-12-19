<!-- coderabbit-ai-generated:v1 -->

# File-sharing bot link conversion

Ye feature owner ke liye hai. `/single` aur `/batch` ke normal destination ko `/settings` mein set karein aur `/setbot` se posting bot configure karein.

## Setup

1. `/login` se us Telegram account mein login karein jo source channel aur source bots access kar sakta hai.
2. Is account ko target file-sharing bot ke DB channel mein post karne wala admin banayein. Target bot bhi us channel ka admin ho. Target bot ko Corning ke `get-...` deep links support karne chahiye.
3. Control bot ki private chat mein `/filebot add @example_bot -1001234567890` bhejein. Ye pehla bot select bhi kar dega. `/filebot list` saved bots dikhata hai; `/filebot use @example_bot`, `/filebot remove @example_bot` aur `/filebot off` se selection badlein ya band karein. `/filebot` bina arguments ke help dikhata hai. Ye usernames aur DB channel IDs hain; bot token share karne ki zaroorat nahi hai.
<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:1a75dd191785a47e29f6600fccdf42ca750f9b22564559e07ecbd3eeb33ffc3e -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:d5022de410fb4692f4e98eedacf89a15720b8e8fedac088618b73d27c5c87a6a -->

4. `/single` ya `/batch` se source post link bhejein. Agar post mein supported Telegram bot deep link mila to uske media ko target DB channel mein store karke naya link post mein lagaya jayega. Publish karne se pehle `/login` account naya link target bot mein kholta hai aur check karta hai ki wahi files mil rahi hain. Is account ko target bot se files milni chahiye. Agar galat files milti hain, target bot ki DB channel setting ko `/filebot` wali media DB se match karein.

Agar source bot media ko request se link nahi karta, exact file control bot ko forward karein. `/single` bhejein, phir us forwarded file ko **Reply** karke original channel post ka link bhejein. Is mode mein ek file use hoti hai; target FileBot ka link publish karne se pehle verify hota hai.

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 -->

## Media selection

Source bot ka join, verification aur premium aap khud apne `/login` account par poora karein. Agar file turant na aaye, source bot check karke retry karein. <!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:6a7bd8e43901ab56c0bf39a5dc60b5347d56260529bfeccce613214dee0f1fa5 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:d5902a6493e900e1490b0580615c88d5ad7e31611ecce705cfd05386a0e2ff4d -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:2bbb2d7d348ee593efc76ad7d5bd5aa057d8f799f8b525230dd7ae5f2e7b22ab -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:a3926e8869f2e17a7c81eb19cdd33a1a27a6ee6cdff17aed3e15913d8b9be6a5 -->

Bot current request ke reply wali files automatic select karta hai. Usi source album ke baaki items bhi select hote hain agar us album ka koi item current request se linked ho. Bina match wali file par post publish nahi hoti; error mein sirf diagnostic counts aate hain. Bot late replies ke liye wait karta hai aur upload ke baad source dobara check karta hai.

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 --> <!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:abc03aa9c67af4b55041206c9fdc797343cf09f434c2385ba47fd6f40dfb4a77 -->

`/single`, `/batch` aur `/queue` mein file selection ke liye owner confirmation nahi chahiye. Agar source conversation mein doosri request ya pehle request se judi file mile, bot rukkar error batata hai. `/stop` se processing rokein.

<!-- /coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:09f8193037ae52f8fa24d30e3e205d9125d78c3a50ce2336a04e10a71949d4a8 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:480f4b95e53098aa3a29e938539ffc830094c91d913ae120161c290fb5b78511 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:663bcf87bf287f9c01027b9c37ca2f4d60ee60ebcdf2af5f791e4bb792645c4c -->

Copy mein media aur quoted FileBot link rakhe jaate hain; extra text aur buttons hatte hain. /single aur /queue bina bot link wali post skip karte hain. /batch original post ki media aur current request se verified source-bot files ko ek link mein rakhta hai. Agar post mein media hai aur bot link nahi hai, /batch usi media ka link banata hai.

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 --> File-sharing bot apne retrieval settings ke mutabik files dikha sakta hai aur Corning files ko album ki jagah alag messages mein bhej sakta hai. Agar stored file IDs ke beech koi aur DB message aa jaye, link nahi banega. Upload ya post fail hone par kuch uploaded files DB channel mein reh sakti hain.

Ye integration Telegram credentials ke bina local tests se verify ki gayi hai; pehle apne test channels aur bots par check karein.
