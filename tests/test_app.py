import io
import json
import tempfile
import time
import unittest
import zipfile
from email.message import EmailMessage
from email.utils import formatdate
from unittest import mock

from PIL import Image

from shisha import _hits, auth, backup, billing, create_app, mail
from shisha import db as store

ADMIN = "armanhacker900@gmail.com"


def famapp_mail(amount, mid="<1@famapp.in>", dkim="pass", domain="famapp.in", utr="412345678901",
                sender="no-reply@famapp.in", forged_second_header=False, text=None):
    m = EmailMessage()
    m["Authentication-Results"] = f"mx.google.com; dkim={dkim} header.i=@{domain} header.s=x"
    if forged_second_header:
        m["Authentication-Results"] = "mx.google.com; dkim=pass header.i=@famapp.in"
    m["From"] = f"FamApp <{sender}>"
    m["Message-ID"] = mid
    m["Date"] = formatdate(time.time())
    m["Subject"] = "Payment received"
    m.set_content(text or f"You have received ₹{amount / 100:,.2f} in your FamX account. "
                          f"UTR: {utr}. Available balance ₹5,000.00")
    return bytes(m)


class AppTest(unittest.TestCase):
    def setUp(self):
        _hits.clear()
        self.dir = tempfile.mkdtemp()
        self.app = create_app(self.dir)
        self.app.config["TESTING"] = True
        self.con = store.connect(self.app.config["DB_PATH"])
        self.con.execute("UPDATE settings SET value='arman@fam' WHERE key='upi_id'")

    def tearDown(self):
        self.con.close()

    def login(self, email, ref=None, ip="1.1.1.1"):
        c = self.app.test_client()
        c.environ_base["HTTP_X_REAL_IP"] = ip
        if ref:
            c.get(f"/r/{ref}")
        c.get("/login")
        with c.session_transaction() as s:
            s["oauth_state"] = "st"
        with mock.patch.object(auth, "fetch_identity", return_value=("id-" + email, email, "Test User")):
            r = c.get("/auth/google/callback?state=st&code=x")
        self.assertEqual(r.status_code, 302)
        c.get("/dashboard")
        with c.session_transaction() as s:
            c.csrf = s["csrf"]
        return c

    def user(self, email):
        return self.con.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()

    def post(self, c, url, data=None, **kw):
        return c.post(url, data=dict(data or {}, csrf=c.csrf), **kw)

    def save(self, c, **data):
        return c.post("/dashboard/save", json=data, headers={"X-CSRF": c.csrf})

    def order(self, c, plan="pro"):
        r = self.post(c, f"/pay/{plan}")
        oid = int(r.location.rsplit("/", 1)[1])
        return self.con.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()

    def test_oauth_state_and_csrf(self):
        c = self.app.test_client()
        r = c.get("/auth/google/callback?state=bad&code=x")
        self.assertIn("/login", r.location)
        self.assertEqual(self.login("a@x.com").post("/dashboard/save", json={}).status_code, 400)

    def test_profile_is_escaped_and_free_limits_apply(self):
        c = self.login("a@x.com")
        r = self.save(c, handle="arman", display_name="<script>alert(1)</script>",
                      theme={"preset": "royal", "custom_css": "body{color:red}", "hide_branding": True,
                             "bg_image": 'https://a.com/x")}</style><script>'},
                      blocks=[{"id": "abcd1", "type": "link", "title": "bad", "url": "javascript:alert(1)"},
                              {"id": "abcd2", "type": "link", "title": "ok", "url": "github.com/x"}]
                      + [{"type": "divider"}] * 40)
        self.assertEqual(r.status_code, 200, r.get_json())
        out = r.get_json()
        self.assertEqual(len(out["blocks"]), 12)
        self.assertEqual(out["blocks"][0]["url"], "")
        self.assertEqual(out["theme"]["preset"], "aurora")
        self.assertEqual(out["theme"]["custom_css"], "")
        self.assertEqual(out["theme"]["bg_image"], "")
        html = self.app.test_client().get("/arman").get_data(as_text=True)
        self.assertNotIn("<script>alert", html)
        self.assertNotIn("javascript:", html)
        self.assertIn("Made with", html)
        go = self.app.test_client().get("/go/arman/abcd2")
        self.assertEqual(go.location, "https://github.com/x")
        for bad in ("admin", "a", "has space"):
            self.assertEqual(self.save(c, handle=bad).status_code, 400)
        self.assertEqual(self.save(self.login("b@x.com"), handle="arman").status_code, 400)

    def test_upload_reencodes_and_rejects_non_images(self):
        c = self.login("a@x.com")
        buf = io.BytesIO()
        Image.new("RGB", (900, 900), "red").save(buf, "PNG")
        buf.seek(0)
        r = self.post(c, "/dashboard/upload/avatar", {"file": (buf, "a.png")}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(c.get(r.get_json()["url"]).status_code, 200)
        r = self.post(c, "/dashboard/upload/avatar", {"file": (io.BytesIO(b"<svg/>"), "a.png")},
                      content_type="multipart/form-data")
        self.assertEqual(r.status_code, 400)

    def test_real_mail_activates_once(self):
        c = self.login("a@x.com")
        o = self.order(c)
        self.assertTrue(9901 <= o["amount_paise"] <= 9999)
        self.assertIn("<svg", c.get(f"/pay/order/{o['id']}").get_data(as_text=True))
        raw = famapp_mail(o["amount_paise"])
        self.assertEqual(mail.process(self.con, raw), "matched")
        first = self.user("a@x.com")["plan_expires"]
        self.assertEqual(billing.effective_plan(self.user("a@x.com")), "pro")
        self.assertEqual(mail.process(self.con, raw), "seen")
        self.assertEqual(mail.process(self.con, famapp_mail(o["amount_paise"], mid="<2@x>")), "duplicate")
        self.assertEqual(self.user("a@x.com")["plan_expires"], first)

    def test_fake_mails_do_not_activate(self):
        o = self.order(self.login("a@x.com"))
        amt = o["amount_paise"]
        self.assertEqual(mail.process(self.con, famapp_mail(amt, "<a>", sender="no-reply@famapp.in.evil.com")), "ignored")
        self.assertEqual(mail.process(self.con, famapp_mail(amt, "<b>", dkim="fail")), "fraud")
        self.assertEqual(mail.process(self.con, famapp_mail(amt, "<c>", domain="evil.com")), "fraud")
        self.assertEqual(mail.process(self.con, famapp_mail(amt, "<d>", domain="famapp.in.evil.com")), "fraud")
        self.assertEqual(mail.process(self.con, famapp_mail(amt, "<e>", dkim="fail", forged_second_header=True)), "fraud")
        self.assertEqual(mail.process(self.con, famapp_mail(amt, "<f>", text=f"You paid ₹{amt / 100} to Shop")), "ignored")
        self.assertEqual(mail.process(self.con, famapp_mail(amt + 500, "<g>", utr="999999999999")), "unmatched")
        self.assertEqual(billing.effective_plan(self.user("a@x.com")), "free")

    def test_utr_mismatch_and_reuse_go_to_review(self):
        a, b = self.login("a@x.com"), self.login("b@x.com", ip="2.2.2.2")
        oa, ob = self.order(a), self.order(b)
        self.assertNotEqual(oa["amount_paise"], ob["amount_paise"])
        self.post(a, f"/pay/order/{oa['id']}/utr", {"utr": "111111111111"})
        self.post(b, f"/pay/order/{ob['id']}/utr", {"utr": "111111111111"})
        self.assertIsNotNone(self.con.execute("SELECT 1 FROM flags WHERE kind='reused_utr'").fetchone())
        self.assertEqual(mail.process(self.con, famapp_mail(oa["amount_paise"])), "review")
        self.assertEqual(b.get(f"/pay/order/{oa['id']}").status_code, 404)

    def test_referral_commission_payout_and_self_referral(self):
        p = self.login("p@x.com", ip="9.9.9.9")
        admin = self.login(ADMIN)
        pid = self.user("p@x.com")["id"]
        self.post(admin, f"/admin/users/{pid}", {"action": "plan", "plan": "partner", "days": "30"})
        code = self.user("p@x.com")["ref_code"]
        buyer = self.login("buyer@x.com", ref=code, ip="3.3.3.3")
        o = self.order(buyer, "partner")
        self.assertTrue(22411 <= o["amount_paise"] <= 22509)  # 10% off 249
        billing.activate(self.con, o["id"])
        self.assertEqual(billing.balance(self.con, pid), o["amount_paise"] * 20 // 100)
        self.post(p, "/partner", {"action": "payout", "upi": "partner@okbank"})
        self.post(p, "/partner", {"action": "payout", "upi": "partner@okbank"})
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM payouts").fetchone()[0], 0)  # below ₹100
        self.con.execute("UPDATE settings SET value='1' WHERE key='min_payout'")
        self.post(p, "/partner", {"action": "payout", "upi": "partner@okbank"})
        self.post(p, "/partner", {"action": "payout", "upi": "partner@okbank"})
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM payouts").fetchone()[0], 1)
        fake = self.login("self@x.com", ref=code, ip="9.9.9.9")
        billing.activate(self.con, self.order(fake)["id"])
        self.assertEqual(self.con.execute("SELECT status FROM commissions ORDER BY id DESC").fetchone()[0], "held")

    def test_admin_is_private_and_every_page_renders(self):
        user = self.login("a@x.com")
        self.save(user, handle="someone", blocks=[{"type": t, "title": "t", "text": "x", "icon": "github",
                  "url": {"youtube": "https://youtu.be/dQw4w9WgXcQ", "countdown": "2027-01-01T00:00",
                          "spotify": "https://open.spotify.com/track/abc123"}.get(t, "https://example.com/a")}
                  for t in ("link", "heading", "text", "image", "youtube", "spotify", "social", "divider", "countdown")])
        self.assertEqual(user.get("/admin/").status_code, 404)
        self.assertEqual(self.post(user, "/admin/settings").status_code, 404)
        admin = self.login(ADMIN)
        o = self.order(user)
        self.post(user, "/report/someone", {"reason": "spam"})
        mail.process(self.con, famapp_mail(1, "<z>", dkim="fail"))
        uid = self.user("a@x.com")["id"]
        for url in ("/", "/pricing", "/about", "/explore", "/privacy", "/terms", "/someone", "/healthz",
                    "/dashboard", "/dashboard/edit", "/partner", "/admin/", "/admin/users", f"/admin/users/{uid}",
                    "/admin/orders", "/admin/emails", "/admin/flags", "/admin/reports", "/admin/partners",
                    "/admin/activity", "/admin/blocklist", "/admin/settings", f"/pay/order/{o['id']}"):
            r = (user if url.startswith("/pay") else admin).get(url)
            self.assertEqual(r.status_code, 200, url)
        r = self.post(admin, "/admin/emails", {"action": "test", "sample": "You received ₹12.50. UTR 123456789012"})
        self.assertIn("₹12.50", r.get_data(as_text=True))
        self.post(admin, f"/admin/users/{uid}", {"action": "ban", "reason": "spam"})
        self.assertEqual(admin.get("/someone").status_code, 404)
        self.assertEqual(user.get("/dashboard").status_code, 302)

    def test_new_blocks_schedule_and_templates(self):
        c = self.login("a@x.com")
        blocks = [{"type": "skills", "title": "S", "text": "Python: 90\nJS: 500"},
                  {"type": "gallery", "text": "https://a.com/1.png javascript:alert(1)"},
                  {"type": "faq", "title": "Q?", "text": "A"}, {"type": "quote", "text": "hi"},
                  {"type": "project", "title": "P", "url": "https://a.com", "image": "javascript:x"},
                  {"type": "contact"},
                  {"type": "link", "title": "LATER", "url": "https://a.com", "start": "2099-01-01T00:00"}]
        out = self.save(c, handle="maker", blocks=blocks, theme={"card": "holographic", "cursor": "sparkle"}).get_json()
        self.assertEqual((out["theme"]["card"], out["theme"]["cursor"]), ("liquid", "none"))
        self.assertEqual(out["blocks"][1]["text"], "https://a.com/1.png")
        self.assertEqual(out["blocks"][-1]["start"], "")  # scheduling is paid
        page = self.app.test_client().get("/maker").get_data(as_text=True)
        self.assertIn("width:100%", page)
        self.assertNotIn("javascript:", page)
        self.con.execute("UPDATE users SET plan='pro', plan_expires=?", (store.now() + 999,))
        self.save(c, handle="maker", blocks=blocks)
        self.assertNotIn("LATER", self.app.test_client().get("/maker").get_data(as_text=True))
        self.assertIn("<svg", c.get("/maker/qr").get_data(as_text=True))
        from shisha import profile as pf
        for theme, items in pf.TEMPLATES.values():
            self.assertIn(theme["preset"], pf.PRESETS)
            self.assertTrue(all(kind in pf.BLOCK_TYPES for kind, _, _ in items))

    def test_inbox_spam_and_scanner(self):
        owner = self.login("a@x.com")
        self.save(owner, handle="owner", bio="Free followers! Instagram support at bit.ly/x",
                  blocks=[{"type": "contact"}])
        visitor = self.login("v@x.com", ip="5.5.5.5")
        self.post(visitor, "/report/message/owner", {"body": "Love your work"})
        self.post(visitor, "/report/message/owner", {"body": "http://a.com http://b.com www.c.com"})
        self.post(visitor, "/report/message/owner", {"body": "bot", "website": "x"})
        rows = self.con.execute("SELECT spam FROM messages ORDER BY id").fetchall()
        self.assertEqual([r[0] for r in rows], [0, 1])
        self.assertIn("Love your work", owner.get("/inbox").get_data(as_text=True))
        admin = self.login(ADMIN)
        text = admin.get("/admin/scanner").get_data(as_text=True)
        for reason in ("free followers", "bit.ly", "poses as support staff"):
            self.assertIn(reason, text)
        self.post(admin, "/admin/scanner")
        self.post(admin, "/admin/scanner")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM flags WHERE kind='scanner'").fetchone()[0], 1)

    def test_coupon_support_news(self):
        admin = self.login(ADMIN)
        self.post(admin, "/admin/coupons", {"code": "half", "percent": "50", "max_uses": "1"})
        a, b = self.login("a@x.com"), self.login("b@x.com", ip="2.2.2.2")
        r = self.post(a, "/pay/pro", {"coupon": "HALF"})
        amount = self.con.execute("SELECT amount_paise FROM orders").fetchone()[0]
        self.assertTrue(4951 <= amount <= 5049, amount)
        r = self.post(b, "/pay/pro", {"coupon": "HALF"})  # only one use
        self.assertIn("/pricing", r.location)
        self.post(a, "/support", {"subject": "Hi", "body": "help me"})
        tid = self.con.execute("SELECT id FROM tickets").fetchone()[0]
        self.assertEqual(self.post(b, "/support", {"ticket": tid, "body": "intrude"}).status_code, 404)
        self.post(admin, "/admin/tickets", {"ticket": tid, "body": "done", "action": "reply"})
        self.assertIn("done", a.get("/support").get_data(as_text=True))
        self.post(admin, "/admin/broadcast", {"audience": "pro", "title": "ProOnly", "body": "x"})
        self.assertNotIn("ProOnly", a.get("/news").get_data(as_text=True))

    def test_admin_tools(self):
        user = self.login("a@x.com")
        self.save(user, handle="someone")
        self.app.test_client().get("/someone")
        admin = self.login(ADMIN)
        for url in ("/inbox", "/support", "/news", "/admin/live", "/admin/analytics", "/admin/tickets",
                    "/admin/coupons", "/admin/broadcast", "/admin/scanner"):
            self.assertEqual(admin.get(url).status_code, 200, url)
        self.assertEqual(user.get("/admin/live").status_code, 404)
        self.con.execute("UPDATE users SET handle='=1+1' WHERE email='a@x.com'")
        self.assertIn("'=1+1", self.post(admin, "/admin/export/users").get_data(as_text=True))
        uid = self.user("a@x.com")["id"]
        me = self.user(ADMIN)["id"]
        self.post(admin, "/admin/bulk", {"ids": [str(uid), str(me)], "action": "ban"})
        self.assertEqual((self.user("a@x.com")["banned"], self.user(ADMIN)["banned"]), (1, 0))

    def make_site(self):
        user = self.login("a@x.com")
        self.save(user, handle="keeper", bio="original bio")
        buf = io.BytesIO()
        Image.new("RGB", (50, 50), "blue").save(buf, "PNG")
        buf.seek(0)
        url = self.post(user, "/dashboard/upload/avatar", {"file": (buf, "a.png")},
                        content_type="multipart/form-data").get_json()["url"]
        return user, url

    def test_backup_restores_everything_on_a_new_server(self):
        _, photo = self.make_site()
        admin = self.login(ADMIN)
        self.post(admin, "/admin/backups/create")
        name = backup.listing(self.dir)[0]["name"]
        data = self.post(admin, f"/admin/backups/{name}", {"action": "download"}).data
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        for needed in ("app.db", photo.lstrip("/"), "code/wsgi.py", "code/shisha/backup.py",
                       "code/shisha/templates/base.html", "manifest.json"):
            self.assertIn(needed, names)
        self.assertFalse([n for n in names if "secret" in n or n.endswith(".env")])
        # a brand new server with an empty disk
        self.con.close()
        self.dir = tempfile.mkdtemp()
        self.app = create_app(self.dir)
        self.con = store.connect(self.app.config["DB_PATH"])
        fresh = self.login(ADMIN)
        big = data  # goes through the real upload route
        r = self.post(fresh, "/admin/backups/upload", {"file": (io.BytesIO(big), "b.zip"), "confirm": "RESTORE"},
                      content_type="multipart/form-data")
        self.assertIn("/login", r.location)
        self.assertEqual(self.user("a@x.com")["bio"], "original bio")
        self.assertEqual(self.app.test_client().get("/keeper").status_code, 200)
        self.assertEqual(self.app.test_client().get(photo).status_code, 200)
        self.assertEqual(fresh.get("/admin/").status_code, 404)  # old session signed out
        self.assertEqual(self.login(ADMIN).get("/admin/backups").status_code, 200)

    def test_restore_undoes_changes_and_keeps_a_safety_copy(self):
        user, photo = self.make_site()
        name = backup.create(self.dir)
        self.save(user, handle="keeper", bio="changed")
        self.login("late@x.com", ip="7.7.7.7")
        _, safety = backup.restore(self.dir, f"{backup.folder(self.dir)}/{name}")
        self.assertEqual(self.user("a@x.com")["bio"], "original bio")
        self.assertIsNone(self.user("late@x.com"))
        self.assertEqual(user.get("/dashboard").status_code, 302)
        backup.restore(self.dir, f"{backup.folder(self.dir)}/{safety}")  # undo the restore
        self.assertEqual(self.user("a@x.com")["bio"], "changed")
        self.assertIsNotNone(self.user("late@x.com"))

    def test_bad_backups_change_nothing(self):
        user, _ = self.make_site()
        good = f"{backup.folder(self.dir)}/{backup.create(self.dir)}"
        bad = self.dir + "/bad.zip"

        def rewrite(change):
            with zipfile.ZipFile(good) as src, zipfile.ZipFile(bad, "w") as dst:
                files = {n: src.read(n) for n in src.namelist()}
                change(files)
                for n, d in files.items():
                    dst.writestr(n, d)

        def traversal(files):
            m = json.loads(files["manifest.json"])
            m["sha256"]["../evil"] = "0"
            files["../evil"] = b"x"
            files["manifest.json"] = json.dumps(m)

        for change in (lambda f: f.update({"app.db": b"junk"}), traversal, lambda f: f.pop("manifest.json")):
            rewrite(change)
            with self.assertRaises(ValueError):
                backup.restore(self.dir, bad)
        self.assertEqual(self.user("a@x.com")["bio"], "original bio")
        self.assertEqual(user.get("/dashboard").status_code, 200)
        self.assertEqual(self.post(user, "/admin/backups/create").status_code, 404)

    def test_auto_backup_runs_once_per_interval_and_prunes(self):
        self.assertTrue(backup.run_auto(self.dir).startswith("auto-"))
        self.assertIsNone(backup.run_auto(self.dir))
        for _ in range(3):
            backup.create(self.dir, "auto")
        backup.prune(self.dir, 2)
        self.assertEqual(len(backup.listing(self.dir)), 2)

    def png(self, frames=1):
        buf = io.BytesIO()
        imgs = [Image.new("RGB", (60, 60), c) for c in ("red", "green", "blue")[:frames]]
        if frames > 1:
            imgs[0].save(buf, "GIF", save_all=True, append_images=imgs[1:], duration=80)
        else:
            imgs[0].save(buf, "PNG")
        buf.seek(0)
        return buf

    def media(self, c, frames=1):
        return self.post(c, "/dashboard/upload/media", {"file": (self.png(frames), "a.gif")},
                         content_type="multipart/form-data")

    def test_images_limits_animation_and_ownership(self):
        a, b = self.login("a@x.com"), self.login("b@x.com", ip="2.2.2.2")
        first = self.media(a, 3).get_json()
        with Image.open(io.BytesIO(a.get(first["url"]).data)) as im:
            self.assertFalse(getattr(im, "is_animated", False))  # free plan: still image
        out = self.save(a, handle="pics", blocks=[{"type": "image", "url": first["url"]},
                        {"type": "gallery", "text": first["url"] + " /etc/passwd /uploads/../app.db"}]).get_json()
        self.assertEqual(out["blocks"][0]["url"], first["url"])
        self.assertEqual(out["blocks"][1]["text"], first["url"])
        for _ in range(9):
            self.assertEqual(self.media(a).status_code, 200)
        self.assertEqual(self.media(a).status_code, 403)
        self.assertEqual(self.post(b, f"/dashboard/media/{first['id']}/delete").status_code, 404)
        self.assertEqual(self.post(a, f"/dashboard/media/{first['id']}/delete").status_code, 200)
        self.assertEqual(a.get(first["url"]).status_code, 404)
        self.con.execute("UPDATE users SET plan='pro', plan_expires=? WHERE email='a@x.com'", (store.now() + 999,))
        moving = self.media(a, 3).get_json()["url"]
        with Image.open(io.BytesIO(a.get(moving).data)) as im:
            self.assertTrue(im.is_animated)

    def test_saved_themes_seo_views_and_export(self):
        c = self.login("a@x.com")
        send = lambda: c.post("/dashboard/themes", json={"name": "Mine", "theme": {"preset": "gold", "seo_title": "X"}},
                              headers={"X-CSRF": c.csrf})
        first = send().get_json()
        self.assertEqual((first["theme"]["preset"], first["theme"]["seo_title"]), ("aurora", ""))
        self.assertEqual(send().status_code, 403)
        self.assertIn("Mine", c.get("/dashboard/edit").get_data(as_text=True))
        self.con.execute("UPDATE users SET plan='pro', plan_expires=?", (store.now() + 999,))
        self.save(c, handle="seo", discoverable=True, theme={"seo_title": "My <b>Title</b>", "show_views": True})
        page = self.app.test_client().get("/seo").get_data(as_text=True)
        self.assertIn("My &lt;b&gt;Title", page)
        self.assertIn("1 views", page)
        self.assertEqual(c.get("/dashboard/export").get_json()["themes"][0]["name"], "Mine")
        self.assertIn("Featured creators", self.app.test_client().get("/").get_data(as_text=True))

    def test_typography_settings(self):
        admin = self.login(ADMIN)
        html = self.app.test_client().get("/").get_data(as_text=True)
        self.assertIn('data-ui-font="holy-winter"', html)
        self.assertIn('data-caps="1"', html)
        self.assertIn("typography.css", html)
        data = dict(store.settings(self.con), ui_font="inter", headline_font="evil", small_caps="")
        data["maintenance"] = ""
        self.post(admin, "/admin/settings", data)
        s = store.settings(self.con)
        self.assertEqual((s["ui_font"], s["headline_font"], s["small_caps"]), ("inter", "urban-jungle", "0"))
        for name in ("holy-winter.ttf", "urban-jungle.otf", "inter-400.woff"):
            self.assertEqual(admin.get("/static/fonts/" + name).status_code, 200)
        self.assertEqual(admin.get("/admin/media").status_code, 200)

    def get_page(self, url="/maker", client=None):
        return (client or self.app.test_client()).get(url).get_data(as_text=True)

    def upgrade(self, email, plan="pro"):
        self.con.execute("UPDATE users SET plan=?, plan_expires=? WHERE email=?", (plan, store.now() + 999, email))

    def test_blue_tick_is_invite_only_and_cannot_be_faked(self):
        user = self.login("a@x.com")
        out = self.save(user, handle="maker", display_name="Real \u2714 Star \u2705").get_json()
        self.assertTrue(out["ok"])
        self.assertNotIn("\u2714", self.user("a@x.com")["display_name"])
        self.assertEqual(self.post(user, "/verification", {"answer": "accept"}).status_code, 404)
        self.assertEqual(self.post(user, "/admin/verification", {"who": "maker", "action": "grant"}).status_code, 404)
        self.assertNotIn("vbadge\" viewBox", self.get_page())
        admin = self.login(ADMIN)
        self.post(admin, "/admin/verification", {"who": "@maker", "action": "invite"})
        self.assertIn('<span class="raw">a@x.com</span>', self.get_page("/admin/verification", admin))
        from shisha import keep_raw
        self.assertNotIn("<script>", str(keep_raw("<script>@x.com")))
        self.assertIn("invited to get the blue tick", self.get_page("/dashboard", user))
        self.post(user, "/verification", {"answer": "accept"})
        self.assertEqual(self.user("a@x.com")["verified"], 1)
        self.assertIn('aria-label="Verified"', self.get_page())
        self.assertEqual(self.save(user, handle="impostor").status_code, 400)
        self.upgrade("a@x.com")
        css = self.save(user, handle="maker", theme={"custom_css": ".p-name:after{content:'x'}"}).get_json()
        self.assertEqual(css["theme"]["custom_css"], "")
        self.post(admin, "/admin/verification", {"id": self.user("a@x.com")["id"], "action": "revoke"})
        self.assertEqual(self.user("a@x.com")["verified"], 0)

    def test_follow_react_vote_subscribe(self):
        owner = self.login("a@x.com")
        blocks = [{"id": "poll1", "type": "poll", "title": "Best?", "text": "A\nB"},
                  {"id": "subs1", "type": "subscribe"}, {"id": "tip01", "type": "tip", "url": "me@okbank"},
                  {"type": "schedule", "text": "Mon: 8 PM"}, {"type": "stats", "text": "Subs: 10K"},
                  {"type": "timeline", "text": "2024: Start"}, {"type": "ticker", "text": "hello"}]
        free = self.save(owner, handle="maker", blocks=blocks).get_json()["blocks"]
        self.assertFalse([b for b in free if b["type"] in ("tip", "subscribe")])
        self.upgrade("a@x.com")
        self.save(owner, handle="maker", blocks=blocks)
        fan = self.login("fan@x.com", ip="4.4.4.4")
        self.post(fan, "/s/follow/maker")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM follows").fetchone()[0], 1)
        self.assertIn("maker", self.get_page("/following", fan))
        for _ in range(3):
            self.post(fan, "/s/react/maker/fire")
            self.post(fan, "/s/vote/maker/poll1", {"choice": "1"})
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM reactions").fetchone()[0], 1)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM votes").fetchone()[0], 1)
        self.assertEqual(self.post(fan, "/s/vote/maker/poll1", {"choice": "9"}).status_code, 400)
        self.assertEqual(self.post(fan, "/s/subscribe/maker/subs1", {"email": "f@x.com"}).status_code, 400)
        self.post(fan, "/s/subscribe/maker/subs1", {"email": "=cmd@x.com", "consent": "on"})
        self.con.execute("INSERT INTO subscribers(user_id,email,created_at) SELECT id,'=cmd@x.com',1 FROM users WHERE handle='maker'")
        csv_text = self.post(owner, "/subscribers").get_data(as_text=True)
        self.assertIn("'=cmd@x.com", csv_text)
        self.assertNotIn("cmd@", self.get_page("/subscribers", fan))
        page = self.get_page()
        for expected in ("100%", "upi://pay?pa=me%40okbank", "8 PM", "10K", "2024"):
            self.assertIn(expected, page)
        self.post(fan, "/s/follow/maker")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM follows").fetchone()[0], 0)
        card = self.app.test_client().get("/s/card/maker")
        self.assertIn("BEGIN:VCARD", card.get_data(as_text=True))

    def test_locked_links(self):
        c = self.login("a@x.com")
        self.upgrade("a@x.com")
        block = {"id": "lock1", "type": "link", "title": "Secret", "url": "https://example.com/vip", "password": "open123"}
        out = self.save(c, handle="maker", blocks=[block]).get_json()["blocks"][0]
        self.assertTrue(out["locked"])
        self.assertNotIn("lock", out)
        self.assertNotIn("scrypt", self.get_page("/dashboard/edit", c))
        self.assertNotIn("example.com/vip", self.get_page())
        self.save(c, handle="maker", blocks=[out])  # saving again keeps the lock
        visitor = self.login("v@x.com", ip="4.4.4.4")
        self.assertEqual(visitor.get("/go/maker/lock1").status_code, 200)
        self.assertEqual(self.post(visitor, "/go/maker/lock1", {"password": "no"}).status_code, 200)
        self.assertEqual(self.post(visitor, "/go/maker/lock1", {"password": "open123"}).location, "https://example.com/vip")

    def test_dashboard_history_partner_funnel_and_delete(self):
        c = self.login("a@x.com")
        self.assertIn("Last 14 days", self.get_page("/dashboard?days=365", c))
        self.upgrade("a@x.com", "partner")
        self.con.execute("UPDATE users SET ref_code='FUNNEL1'")
        self.assertIn("Last 365 days", self.get_page("/dashboard?days=999", c))
        self.app.test_client().get("/r/FUNNEL1")
        self.assertIn('data-count="1"', self.get_page("/partner", c))
        self.assertIn("<svg", self.get_page("/partner/qr", c))
        self.assertEqual(c.get("/dashboard/analytics.csv").status_code, 200)
        self.save(c, handle="maker", blocks=[])
        other = self.login("b@x.com", ip="2.2.2.2")
        self.post(other, "/s/follow/maker")
        self.post(c, "/dashboard/delete", {"confirm": "DELETE"})
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM follows").fetchone()[0], 0)

    def test_questions_guestbook_status(self):
        owner = self.login("a@x.com")
        self.save(owner, handle="maker", blocks=[{"id": "ask01", "type": "ask"}, {"id": "book1", "type": "guestbook"}])
        fan = self.login("f@x.com", ip="5.5.5.5")
        self.assertEqual(self.post(fan, "/s/sign/maker", {"body": "hi"}).status_code, 400)  # needs a username
        self.save(fan, handle="fanboy", blocks=[])
        self.post(fan, "/s/ask/maker", {"body": "Which camera?"})
        self.assertNotIn("Which camera?", self.get_page())  # unanswered stays private
        qid = self.con.execute("SELECT id FROM questions").fetchone()[0]
        self.post(fan, "/questions", {"id": qid, "answer": "hacked"})
        self.assertIsNone(self.con.execute("SELECT answer FROM questions").fetchone()[0])
        self.post(owner, "/questions", {"id": qid, "answer": "A phone"})
        self.assertIn("Which camera?", self.get_page())
        self.post(fan, "/s/sign/maker", {"body": "Great page <script>"})
        page = self.get_page()
        self.assertIn("Great page &lt;script&gt;", page)
        note = self.con.execute("SELECT id FROM guestbook").fetchone()[0]
        stranger = self.login("z@x.com", ip="6.6.6.6")
        self.post(stranger, f"/s/unsign/{note}")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM guestbook").fetchone()[0], 1)
        self.post(owner, f"/s/unsign/{note}")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM guestbook").fetchone()[0], 0)
        self.post(owner, "/status", {"status": "Live tonight \u2714", "days": "7"})
        self.assertIn("Live tonight", self.get_page())
        self.assertNotIn("\u2714", self.get_page())
        self.con.execute("UPDATE users SET status_until=1")
        self.assertNotIn("Live tonight", self.get_page())

    def test_short_links_top_hours_manifest(self):
        c = self.login("a@x.com")
        self.save(c, handle="maker", blocks=[], discoverable=True)
        for bad in ("https://grabify.link/a", "javascript:alert(1)", "https://bit.ly/x", "http://localhost/x"):
            self.post(c, "/links", {"url": bad})
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM links").fetchone()[0], 0)
        for i in range(5):
            self.post(c, "/links", {"url": f"https://example.com/{i}", "code": "mine"})
        codes = [r[0] for r in self.con.execute("SELECT code FROM links")]
        self.assertEqual(len(codes), 3)
        self.assertNotIn("mine", codes)
        visitor = self.app.test_client()
        r = visitor.get(f"/l/{codes[0]}")
        self.assertIn("You are leaving", r.get_data(as_text=True))
        self.upgrade("a@x.com")
        self.post(c, "/links", {"url": "https://example.com/vip", "code": "mine"})
        self.assertEqual(visitor.get("/l/mine").location, "https://example.com/vip")
        admin = self.login(ADMIN, ip="9.9.9.9")
        self.post(admin, "/admin/community", {"toggle": "mine"})
        self.assertEqual(visitor.get("/l/mine").status_code, 404)
        self.assertEqual(c.get("/admin/community").status_code, 404)
        visitor.get("/maker")
        self.assertIn("Best time to post", self.get_page("/dashboard", c))
        self.assertIn("maker", self.get_page("/top"))
        self.assertEqual(visitor.get("/manifest.webmanifest").get_json()["display"], "standalone")
        self.assertEqual(visitor.get("/static/icon-192.png").status_code, 200)
        self.post(c, "/dashboard/delete", {"confirm": "DELETE"})
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM links").fetchone()[0], 0)

    def test_actions_need_sign_in_and_return_you_there(self):
        owner = self.login("a@x.com")
        self.upgrade("a@x.com")
        self.save(owner, handle="maker", blocks=[
            {"id": "ask01", "type": "ask"}, {"id": "book1", "type": "guestbook"}, {"id": "cont1", "type": "contact"},
            {"id": "poll1", "type": "poll", "text": "A\nB"}, {"id": "subs1", "type": "subscribe"}])
        anon = self.app.test_client()
        page = anon.get("/maker").get_data(as_text=True)
        self.assertIn("Sign in to ask", page)
        self.assertNotIn('action="/s/ask/maker"', page)
        with anon.session_transaction() as s:
            anon.csrf = s["csrf"]
        for url in ("/s/ask/maker", "/s/react/maker/fire", "/s/vote/maker/poll1", "/s/subscribe/maker/subs1",
                    "/report/message/maker", "/report/maker", "/s/follow/maker", "/s/sign/maker"):
            r = self.post(anon, url, {"body": "x", "choice": "0", "consent": "on"},
                          headers={"Referer": "http://localhost/maker"})
            self.assertEqual((r.status_code, r.location), (302, "/login?next=/maker"), url)
        for table in ("questions", "messages", "reactions", "votes", "subscribers", "reports", "follows"):
            self.assertEqual(self.con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0, table)
        for target, expected in (("/maker", "/maker"), ("//evil.com", "/dashboard"), ("https://evil.com", "/dashboard"),
                                 ("/\\evil.com", "/dashboard")):
            c = self.app.test_client()
            c.get("/login", query_string={"next": target})
            with c.session_transaction() as s:
                s["oauth_state"] = "st"
            with mock.patch.object(auth, "fetch_identity", return_value=("id-n", "n@x.com", "N")):
                self.assertEqual(c.get("/auth/google/callback?state=st&code=x").location, expected, target)

    def test_replies_alerts_and_blocking(self):
        owner = self.login("a@x.com")
        self.save(owner, handle="maker", blocks=[{"id": "ask01", "type": "ask"}, {"id": "cont1", "type": "contact"}])
        fan = self.login("f@x.com", ip="5.5.5.5")
        self.post(fan, "/report/message/maker", {"body": "Hello there"})
        self.post(fan, "/s/ask/maker", {"body": "Why?"})
        inbox = self.get_page("/inbox", owner)
        self.assertNotIn("f@x.com", inbox)
        self.assertNotIn("f@x.com", self.get_page("/questions", owner))
        self.assertIn("new question", self.get_page("/alerts", owner))
        mid = self.con.execute("SELECT id FROM messages").fetchone()[0]
        qid = self.con.execute("SELECT id FROM questions").fetchone()[0]
        self.assertEqual(self.post(fan, "/inbox", {"id": mid, "action": "reply", "reply": "x"}).status_code, 404)
        self.post(owner, "/inbox", {"id": mid, "action": "reply", "reply": "Thanks fan"})
        self.post(owner, "/questions", {"id": qid, "answer": "Because"})
        self.assertIn("answered your question", self.get_page("/alerts", fan))
        sent = self.get_page("/sent", fan)
        self.assertIn("Thanks fan", sent)
        self.assertIn("Because", sent)
        self.post(owner, "/questions", {"id": qid, "action": "block"})
        self.post(fan, "/report/message/maker", {"body": "again"})
        self.post(fan, "/s/ask/maker", {"body": "again"})
        self.post(fan, "/s/follow/maker")
        for table, n in (("messages", 1), ("questions", 1), ("follows", 0)):
            self.assertEqual(self.con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], n, table)
        blocked = self.get_page("/blocked", owner)
        self.assertNotIn("Test User</td>", blocked)
        row = self.con.execute("SELECT rowid FROM blocked").fetchone()[0]
        self.post(owner, "/blocked", {"unblock": row})
        self.post(fan, "/s/follow/maker")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM follows").fetchone()[0], 1)

    def test_username_lookalikes_and_verified_names(self):
        a = self.login("a@x.com")
        b = self.login("b@x.com", ip="2.2.2.2")
        self.assertEqual(self.save(a, handle="arman", display_name="Arman Khan", blocks=[]).status_code, 200)
        for name in ("arman", "ARMAN", "ar.man", "arman_", "a_r_m_a_n", "ad.min"):
            self.assertEqual(self.save(b, handle=name, blocks=[]).status_code, 400, name)
        self.assertFalse(b.get("/dashboard/check-name?handle=ar_man").get_json()["ok"])
        self.assertTrue(b.get("/dashboard/check-name?handle=bilal").get_json()["ok"])
        self.assertEqual(self.save(b, handle="bilal", display_name="Arman Khan", blocks=[]).status_code, 200)
        self.save(b, handle="bilal", display_name="Bilal", blocks=[])
        self.con.execute("UPDATE users SET verified=1 WHERE handle='arman'")
        b.get("/dashboard")
        self.assertEqual(self.save(b, handle="bilal", display_name="arman  khan", blocks=[]).status_code, 400)

    def test_dashboard_counts_views_and_presses(self):
        owner = self.login("a@x.com")
        self.save(owner, handle="maker", blocks=[{"id": "link1", "type": "link", "title": "My shop", "url": "https://example.com"}])
        owner.get("/maker")
        owner.get("/go/maker/link1")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM stats").fetchone()[0], 0)
        visitor = self.app.test_client()
        visitor.get("/maker")
        for url in ("/go/maker/link1", "/go/maker/link1", "/maker/qr", "/s/card/maker"):
            visitor.get(url)
        with visitor.session_transaction() as s:
            token = s["csrf"]
        self.assertEqual(visitor.post("/s/tap/maker/share", headers={"X-CSRF": token}).status_code, 204)
        got = dict(self.con.execute("SELECT ref,n FROM stats WHERE kind IN('click','tap')").fetchall())
        self.assertEqual(got, {"link1": 1, "qr": 1, "contact": 1, "share": 1})
        page = self.get_page("/dashboard", owner)
        for expected in ("My shop", "QR code", "Save contact", "Share"):
            self.assertIn(expected, page)


if __name__ == "__main__":
    unittest.main()
