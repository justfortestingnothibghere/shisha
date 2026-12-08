# Shisha — liquid glass profile website

Features: Google/GitHub login; profile builder (15 themes, 15 block types, effects, templates, drag reorder, live preview);
Free / Pro / Partner plans with coupons; UPI QR + FamApp email verification; referral levels, leaderboard and payouts;
visitor inbox, support tickets, announcements; admin panel (live monitor, analytics, scanner, bulk actions, exports);
full backup and restore.

## v6 mein naya

- Profile dekhna aur links kholna sabke liye; **har action ke liye login** (follow, reaction, vote, message, sawal, guestbook, subscribe, report). Login ke baad usi page par wapas
- **Replies:** creator Inbox se message ka jawab deta hai; bhejne wale ko **Alerts** aur `/sent` mein dikhta hai
- Sawal creator se hidden rehta hai ki kisne pucha; Admin → Community mein dikhta hai (abuse ke liye)
- **Block sender** aur `/blocked`
- Dashboard: page views aur har button ke presses (Today / 7 din / All time). Apne khud ke count nahi hote
- Username: `arman`, `ar.man`, `arman_` ek hi maane jaate hain; verified account ka display name koi aur nahi le sakta

## v5 mein naya

- **Ask me anything** block: sawal (bhejne wale ka naam hidden); sirf jawab diye hue page par dikhte hain (`/questions`)
- **Guestbook** block: username wale signed-in log note likh sakte hain
- **Short links** `/links`: Free 3, Premium 50, Partner 300. Free link pehle destination dikhata hai
- **Status line**, **Top creators** page (`/top`), phone par "Add to Home Screen"
- Premium/Partner: **Best time to post** chart
- Admin → **Community**: sawal, guestbook aur short links delete/disable

## Railway par deploy

1. GitHub par ek **private** repo banao aur is folder ki saari files upload karo.
2. railway.com → New Project → Deploy from GitHub repo → apna repo.
3. Service par **Volume** add karo, mount path `/data`. (Ye zaroori hai, warna har deploy par users ka data ud jayega.)
4. Settings → Networking → **Generate Domain**.
5. Variables tab mein `.env.example` wali values daalo. `BASE_URL` = wahi domain.
6. Redeploy.

Replicas 1 hi rakho (SQLite aur mail checker ek hi process ke liye bane hain).

## Google login
console.cloud.google.com → APIs & Services → OAuth consent screen set karo, phir Credentials →
OAuth client ID (Web application). Redirect URI: `https://YOUR-DOMAIN/auth/google/callback`.
Sabke liye kholne ke liye consent screen ko **Publish** karo.

## GitHub login
GitHub → Settings → Developer settings → OAuth Apps → New.
Callback URL: `https://YOUR-DOMAIN/auth/github/callback`.

## FamApp payment automation
1. FamApp mein wahi Gmail lagao jise server padhega.
2. Us Google account par 2-Step Verification on karo, phir App Password banao → `IMAP_PASSWORD`.
3. Site par `armanhacker900@gmail.com` se login karo → Admin → Settings → `upi id` aur `upi name` bharo.
4. **Live karne se pehle test:** kisi se ₹1 mangwao. FamApp ka jo mail aaye uska text
   Admin → Payment mails → "Test the parser" mein paste karo. Amount, Reference aur Direction = credit aana chahiye.
   Phir ek asli test order pay karke dekho ki plan khud activate hua.

Sender `no-reply@famapp.in` internet par mile third-party projects se liya hai, FamApp ki official docs se nahi.
Apne asli mail se match karo; alag ho to Settings → `famapp sender` badlo.

### Payment kab approve hota hai
- Sender exact match ho aur Gmail DKIM pass bataye
- Mail "money received" wala ho
- Amount (paise tak) kisi ek open order se mile, time window ke andar
- Baaki cases (UTR mismatch, late payment, parse fail) → Admin review / unmatched

## Backup aur restore

Admin → **Backup**.

- **Back up now:** ek zip banta hai: database (users, profiles, payments, settings, messages sab), saari uploaded photos
  aur website ka code.
- **Restore:** list se kisi backup ke saamne `RESTORE` likh ke button dabao, ya apni zip upload karo.
  Restore se pehle current data ki safety copy (`before-restore-...`) apne aap banti hai, to wapas bhi ja sakte ho.
- **Auto backup:** har 24 ghante, last 7 rakhta hai (Settings se badlo).
- **Telegram copy (recommended):** @BotFather se bot banao → token `TELEGRAM_BOT_TOKEN` mein. Bot ko ek message bhejo,
  phir apni chat id `TELEGRAM_CHAT_ID` mein daalo. Isme users ka private data hota hai, to chat sirf tumhari ho.
  50 MB se badi file bot nahi bhej sakta.

### Naya server (poori website wapas lana)
1. Backup zip kholo, `code/` folder ko GitHub repo mein daalo aur Railway par deploy karo.
2. Volume `/data` lagao aur Variables dobara set karo (list `variables-needed.txt` mein hai;
   keys/passwords backup mein **jaan-boojh kar nahi** hote).
3. Admin email se login → Admin → Backup → zip upload → `RESTORE`.

Restore ke baad sabko dobara login karna padta hai.

## Blue tick (invite only)
Admin → **Blue tick**: email ya username likho → "Send invite" (user dashboard se Accept karega) ya "Grant now".
Koi user apply nahi kar sakta. Verified account apna username nahi badal sakta; naam badle to fraud flag banta hai.

## Background aur animation
Admin → Settings: `type background` on/off, `bg words` (comma se alag shabd).

## Fonts aur small caps

- Files: `shisha/static/fonts/`, rules: `shisha/static/typography.css`.
- Small caps browser banata hai (CSS). Asli text normal rehta hai, isliye screen reader, search, copy theek chalte hain.
- User ka likha content (naam, bio, links, messages), inputs, emails, code kabhi convert nahi hote.
  Naye template mein aisi cheez par `class="raw"` lagao.
- Admin → Settings: `ui font`, `headline font`, `small caps`.
- **Holy Winter aur Urban Jungle personal-use fonts hain.** Paid website live karne se pehle commercial licence lo,
  ya dono settings mein `inter` chuno.

## Local chalana
    pip install -r requirements.txt
    python wsgi.py            # http://localhost:8000
    python -m unittest discover -s tests -t .

## Dhyan rakho
- Personal wallet se business payments lena FamApp ke terms ke khilaaf ho sakta hai aur account limit ho sakta hai.
  Launch se pehle terms check karo; bada hone par payment gateway lo.
- Server par rakhe backups usi disk par hote hain: download karte raho ya Telegram copy on rakho.
- Privacy/Terms pages basic draft hain, apne hisaab se update karo.

Liquid glass: THIRD_PARTY.md dekho.
