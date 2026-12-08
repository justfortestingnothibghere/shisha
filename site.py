"""Public pages, dashboard editor, billing and partner area."""
import csv
import io
import json
import os
import re
import secrets
import sqlite3
from datetime import datetime, timedelta
from functools import wraps
from urllib.parse import urlencode, urlparse

from flask import (Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request,
                   send_from_directory, session, url_for)
from PIL import Image, ImageOps
from werkzeug.security import check_password_hash, generate_password_hash

from . import IST, billing, client_ip, limited
from . import db as store
from . import profile as pf
from .activity import name_key, plain_name, press

bp = Blueprint("site", __name__)
Image.MAX_IMAGE_PIXELS = 30_000_000


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.user:
            if request.method == "GET":
                back = request.path
            else:
                came = urlparse(request.referrer or "")
                back = came.path if came.netloc == request.host else ""
            return redirect(url_for("auth.login", next=back or None))
        return view(*args, **kwargs)
    return wrapped


def today(offset=0):
    return (datetime.now(IST) - timedelta(days=offset)).strftime("%Y-%m-%d")


def block_limit(plan):
    return 500 if plan != "free" else int(g.s["free_block_limit"])


def bump(uid, kind, ref=""):
    store.db().execute("INSERT INTO stats(user_id,day,kind,ref,n) VALUES(?,?,?,?,1) "
                       "ON CONFLICT(user_id,day,kind,ref) DO UPDATE SET n=n+1", (uid, today(), kind, ref))


@bp.get("/healthz")
def healthz():
    return "ok"


@bp.get("/uploads/<name>", endpoint="upload_file")
def upload_file(name):
    if not re.fullmatch(r"[a-f0-9]{32}\.webp", name):
        abort(404)
    return send_from_directory(os.path.join(current_app.config["DATA_DIR"], "uploads"), name, max_age=86400)


@bp.get("/")
def home():
    con = store.db()
    count = con.execute("SELECT COUNT(*) FROM users WHERE handle IS NOT NULL").fetchone()[0]
    featured = con.execute(
        "SELECT handle,display_name,category,avatar,verified FROM users WHERE handle IS NOT NULL AND banned=0 AND hidden=0 "
        "AND discoverable=1 AND plan!='free' AND plan_expires>? ORDER BY verified DESC, RANDOM() LIMIT 6",
        (store.now(),)).fetchall()
    spotlight = [p for p in con.execute(
        "SELECT handle,display_name,partner_title,avatar,verified FROM users WHERE plan='partner' AND plan_expires>? "
        "AND handle IS NOT NULL AND banned=0 AND hidden=0 AND discoverable=1 ORDER BY RANDOM() LIMIT 3", (store.now(),))]
    return render_template("home.html", spotlight=spotlight, featured=featured, count=count, presets=pf.PRESETS, categories=pf.CATEGORIES[:-1])


@bp.get("/pricing")
def pricing():
    return render_template("pricing.html")


@bp.get("/about")
def about():
    return render_template("about.html")


@bp.get("/<any(privacy, terms):page>")
def legal(page):
    return render_template("legal.html", page=page)


@bp.get("/explore")
def explore():
    q = request.args.get("q", "").strip()[:40]
    cat = request.args.get("cat", "")
    sql = ("SELECT handle,display_name,bio,category,avatar,verified FROM users "
           "WHERE handle IS NOT NULL AND banned=0 AND hidden=0 AND discoverable=1")
    args = []
    if q:
        sql += " AND (handle LIKE ? OR display_name LIKE ?)"
        args += [f"%{q}%"] * 2
    if cat in pf.CATEGORIES:
        sql += " AND category=?"
        args.append(cat)
    order = " ORDER BY (plan!='free' AND plan_expires>?) DESC, verified DESC, created_at DESC LIMIT 60"
    people = store.db().execute(sql + order, args + [store.now()]).fetchall()
    return render_template("explore.html", people=people, q=q, cat=cat, categories=pf.CATEGORIES)


# ---------- dashboard ----------

BUTTONS = {"follow": "Follow", "react": "Reactions", "vote": "Poll votes", "subscribe": "Subscribe",
           "message": "Send message", "ask": "Ask a question", "sign": "Guestbook", "contact": "Save contact",
           "share": "Share", "qr": "QR code", "tip": "Open UPI app"}


def button_presses(uid, blocks):
    """(button name, today, last 7 days, all time), busiest first."""
    names = dict(BUTTONS)
    for b in blocks:
        if b["type"] in ("link", "social", "project"):
            names[b["id"]] = b.get("title") or (b.get("icon") if b["type"] == "social" else "") or b.get("url") or b["type"]
    rows = store.db().execute(
        "SELECT ref, SUM(CASE WHEN day=? THEN n ELSE 0 END), SUM(CASE WHEN day>=? THEN n ELSE 0 END), SUM(n) "
        "FROM stats WHERE user_id=? AND kind IN('click','tap') GROUP BY ref", (today(), today(6), uid)).fetchall()
    return sorted(((names.get(r[0], "Removed button"), r[1], r[2], r[3]) for r in rows), key=lambda r: -r[3])[:30]


@bp.get("/dashboard")
@login_required
def dashboard():
    con = store.db()
    uid = g.user["id"]
    longest = billing.PERKS[g.plan]["history"]
    span = max(7, min(longest, request.args.get("days", 14, type=int)))
    days = [today(i) for i in range(span - 1, -1, -1)]
    rows = con.execute("SELECT day,kind,SUM(n) n FROM stats WHERE user_id=? AND day>=? GROUP BY day,kind",
                       (uid, days[0])).fetchall()
    series = {k: [next((r["n"] for r in rows if r["day"] == d and r["kind"] == k), 0) for d in days]
              for k in ("view", "click")}
    blocks = store.loads(g.user["blocks"], [])
    clicks = {r["ref"]: r["n"] for r in con.execute(
        "SELECT ref,SUM(n) n FROM stats WHERE user_id=? AND kind='click' GROUP BY ref", (uid,))}
    top = sorted(((b["title"] or b.get("icon") or b["url"], clicks.get(b["id"], 0)) for b in blocks
                  if b["type"] in ("link", "social")), key=lambda x: -x[1])[:8]
    orders = con.execute("SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 8", (uid,)).fetchall()
    breakdown = {kind: con.execute("SELECT ref,SUM(n) n FROM stats WHERE user_id=? AND kind=? GROUP BY ref "
                                   "ORDER BY n DESC LIMIT 6", (uid, kind)).fetchall() for kind in ("source", "device")}
    views = con.execute("SELECT COALESCE(SUM(n),0) FROM stats WHERE user_id=? AND kind='view'", (uid,)).fetchone()[0]
    followers = con.execute("SELECT COUNT(*) FROM follows WHERE user_id=?", (uid,)).fetchone()[0]
    presses = button_presses(uid, blocks)
    totals = {}
    for label, since in (("Today", today()), ("7 days", today(6)), ("All time", "")):
        got = dict(con.execute("SELECT CASE WHEN kind='view' THEN 'view' ELSE 'press' END k, SUM(n) FROM stats "
                               "WHERE user_id=? AND kind IN('view','click','tap') AND day>=? GROUP BY k",
                               (uid, since)).fetchall())
        totals[label] = (got.get("view", 0), got.get("press", 0))
    hours = None
    if g.plan != "free":
        found = dict(con.execute("SELECT ref,SUM(n) FROM stats WHERE user_id=? AND kind='hour' AND day>=? GROUP BY ref",
                                 (uid, days[0])).fetchall())
        hours = [found.get(f"{h:02d}", 0) for h in range(24)]
    waiting = con.execute("SELECT COUNT(*) FROM questions WHERE user_id=? AND spam=0 AND answer IS NULL", (uid,)).fetchone()[0]
    status = g.user["status"] if (g.user["status_until"] or 0) > store.now() else ""
    theme = store.loads(g.user["theme"], {})
    live = [b for b in blocks if b.get("on")]
    strength = [("Pick a username", bool(g.user["handle"])), ("Add a profile photo", bool(g.user["avatar"])),
                ("Write a bio", bool(g.user["bio"])), ("Publish 3 blocks", len(live) >= 3),
                ("Add a social link", any(b["type"] == "social" for b in live)), ("Style your page", bool(theme))]
    badges = [("First publish", "Claim a username", bool(g.user["handle"])), ("Builder", "Publish 5 blocks", len(live) >= 5),
              ("Spotted", "10 profile views", views >= 10), ("Rising", "100 profile views", views >= 100),
              ("Star", "1,000 profile views", views >= 1000), ("Friendly", "First follower", followers >= 1),
              ("Crowd", "50 followers", followers >= 50), ("Supporter", "Get Premium or Partner", g.plan != "free")]
    return render_template("dashboard.html", presses=presses, totals=totals, hours=hours, waiting=waiting, status=status, span=span, longest=longest, strength=strength, badges=badges,
                           followers=followers, total_views=views, days=days, series=series, top=top, orders=orders, breakdown=breakdown,
                           peak=max(series["view"] + series["click"] + [1]))


@bp.get("/dashboard/edit")
@login_required
def editor():
    state = {
        "handle": g.user["handle"] or "", "display_name": g.user["display_name"] or "",
        "bio": g.user["bio"] or "", "category": g.user["category"] or "Creator",
        "discoverable": bool(g.user["discoverable"]), "avatar": g.user["avatar"] or "",
        "theme": pf.clean_theme(store.loads(g.user["theme"], {}), g.plan),
        "blocks": public_blocks(store.loads(g.user["blocks"], [])),
    }
    con = store.db()
    library = {
        "media": [{"id": r["id"], "url": "/uploads/" + r["name"]} for r in
                  con.execute("SELECT * FROM media WHERE user_id=? ORDER BY id DESC", (g.user["id"],))],
        "themes": [{"id": r["id"], "name": r["name"], "theme": store.loads(r["theme"], {})} for r in
                   con.execute("SELECT * FROM themes WHERE user_id=? ORDER BY id DESC", (g.user["id"],))],
    }
    meta = {"library": library, "perks": billing.PERKS[g.plan],"presets": pf.PRESETS, "fonts": pf.FONTS, "choices": pf.CHOICES, "numbers": pf.NUMBERS,
            "blockTypes": pf.BLOCK_TYPES, "socials": pf.SOCIALS, "categories": pf.CATEGORIES,
            "plan": g.plan, "limit": block_limit(g.plan), "highlights": pf.HIGHLIGHTS, "templates": pf.TEMPLATES}
    return render_template("editor.html", boot=json.dumps({"state": state, "meta": meta}))


def apply_locks(sent, blocks):
    """Link passwords are stored only as hashes, and the hash never goes to the browser."""
    old = {b["id"]: b.get("lock", "") for b in store.loads(g.user["blocks"], [])}
    raw = {str(b.get("id")): b for b in sent if isinstance(b, dict)} if isinstance(sent, list) else {}
    for b in blocks:
        r = raw.get(b["id"], {})
        password = str(r.get("password", ""))[:100]
        if b["type"] != "link":
            continue
        if password and g.plan != "free":
            b["lock"] = generate_password_hash(password)
        elif r.get("locked"):
            b["lock"] = old.get(b["id"], "")
    return blocks


def public_blocks(blocks):
    return [dict({k: v for k, v in b.items() if k != "lock"}, locked=bool(b.get("lock"))) for b in blocks]


def draft_from(data):
    return {
        "handle": str(data.get("handle", "")).strip().lower(),
        "display_name": pf.no_ticks(str(data.get("display_name", "")))[:60],
        "bio": str(data.get("bio", "")).strip()[:300],
        "category": data.get("category") if data.get("category") in pf.CATEGORIES else "Other",
        "discoverable": 1 if data.get("discoverable") else 0,
        "theme": pf.clean_theme(data.get("theme"), g.plan),
        "blocks": apply_locks(data.get("blocks"), pf.clean_blocks(data.get("blocks"), block_limit(g.plan), g.plan)),
    }


@bp.post("/dashboard/preview")
@login_required
def preview():
    d = draft_from(request.get_json(silent=True) or {})
    person = dict(g.user)
    person.update(display_name=d["display_name"], bio=d["bio"], category=d["category"], handle=d["handle"] or "you")
    return render_profile(person, d["theme"], d["blocks"], preview=True)


def handle_problem(handle):
    if (not pf.HANDLE.match(handle) or handle.startswith(".") or len(name_key(handle)) < 3
            or handle in pf.RESERVED or name_key(handle) in {name_key(r) for r in pf.RESERVED}):
        return "Username: 3-24 characters, a-z 0-9 _ . only, and not a reserved word."
    if store.db().execute("SELECT 1 FROM users WHERE replace(replace(handle,'.',''),'_','')=? AND id!=?",
                          (name_key(handle), g.user["id"])).fetchone():
        return "That username is taken or too close to an existing one."
    return ""


@bp.get("/dashboard/check-name")
@login_required
def check_name():
    handle = request.args.get("handle", "").strip().lower()[:30]
    if limited(("checkname", g.user["id"]), 120, 60):
        abort(429)
    problem = "" if handle == g.user["handle"] else handle_problem(handle)
    return jsonify(ok=not problem, message=problem or "Username is available.")


@bp.post("/dashboard/save")
@login_required
def save():
    data = request.get_json(silent=True) or {}
    d = draft_from(data)
    con = store.db()
    handle = d["handle"]
    if handle != g.user["handle"]:
        problem = handle_problem(handle)
        if problem:
            return jsonify(error=problem), 400
    shown = plain_name(d["display_name"])
    if not g.user["verified"] and shown and shown != plain_name(g.user["display_name"]) and any(
            plain_name(r[0]) == shown for r in con.execute(
                "SELECT display_name FROM users WHERE verified=1 AND id!=?", (g.user["id"],))):
        return jsonify(error="A verified account uses that display name. Choose a different one."), 400
    if g.user["verified"] and g.user["handle"] and handle != g.user["handle"]:
        return jsonify(error="Verified accounts cannot change username. Ask support."), 400
    if g.user["verified"] and d["display_name"] != (g.user["display_name"] or ""):
        store.flag(con, "verified_rename", "medium", g.user["id"],
                   f"Verified account renamed: {g.user['display_name']} -> {d['display_name']}")
    banned = [r["value"] for r in con.execute("SELECT value FROM blocklist WHERE kind='word'")]
    text = json.dumps([handle, d["display_name"], d["bio"], d["blocks"]]).lower()
    hit = next((w for w in banned if w in text), None)
    if hit:
        store.flag(con, "blocked_content", "medium", g.user["id"], f"Tried to publish blocked term: {hit}")
        return jsonify(error="Your profile contains a blocked link or word."), 400
    try:
        con.execute("UPDATE users SET handle=?,display_name=?,bio=?,category=?,discoverable=?,theme=?,blocks=? WHERE id=?",
                    (handle, d["display_name"], d["bio"], d["category"], d["discoverable"],
                     json.dumps(d["theme"]), json.dumps(d["blocks"]), g.user["id"]))
    except sqlite3.IntegrityError:  # someone claimed it a moment ago
        return jsonify(error="That username is taken."), 400
    store.log(con, g.user["id"], "profile_saved", handle, client_ip())
    return jsonify(ok=True, url=f"/{handle}", blocks=public_blocks(d["blocks"]), theme=d["theme"])


@bp.post("/dashboard/upload/<kind>")
@login_required
def upload(kind):
    if kind not in ("avatar", "background", "media"):
        abort(404)
    if kind == "background" and g.plan == "free":
        return jsonify(error="Background upload is a Premium feature."), 403
    if limited(("upload", g.user["id"]), 20, 3600):
        return jsonify(error="Upload limit reached. Try later."), 429
    con = store.db()
    if kind == "media":
        used = con.execute("SELECT COUNT(*) FROM media WHERE user_id=?", (g.user["id"],)).fetchone()[0]
        if used >= billing.PERKS[g.plan]["images"]:
            return jsonify(error=f"Image limit reached ({billing.PERKS[g.plan]['images']}). Delete one or upgrade."), 403
    file = request.files.get("file")
    try:
        img = Image.open(file.stream)
        if img.format not in ("PNG", "JPEG", "WEBP", "GIF"):
            raise ValueError
        frames = []
        if g.plan != "free" and kind == "media" and getattr(img, "is_animated", False):
            if img.n_frames > 120 or img.width * img.height * img.n_frames > 40_000_000:
                return jsonify(error="That animation is too long or too large."), 400
            for i in range(img.n_frames):
                img.seek(i)
                frame = img.convert("RGBA")
                frame.thumbnail((720, 720))
                frames.append((frame, img.info.get("duration", 100)))
            img.seek(0)
        img = ImageOps.exif_transpose(img).convert("RGBA")
    except Exception:
        return jsonify(error="Upload a PNG, JPG, WEBP or GIF image."), 400
    img.thumbnail((512, 512) if kind == "avatar" else (1920, 1920))
    name = secrets.token_hex(16) + ".webp"
    folder = os.path.join(current_app.config["DATA_DIR"], "uploads")
    if frames:
        frames[0][0].save(os.path.join(folder, name), "WEBP", save_all=True, loop=0, quality=80,
                          append_images=[f for f, _ in frames[1:]], duration=[d for _, d in frames])
    else:
        img.save(os.path.join(folder, name), "WEBP", quality=84)
    url = f"/uploads/{name}"
    if kind == "media":
        mid = con.execute("INSERT INTO media(user_id,name,size,created_at) VALUES(?,?,?,?)",
                          (g.user["id"], name, os.path.getsize(os.path.join(folder, name)), store.now())).lastrowid
        return jsonify(url=url, id=mid)
    if kind == "avatar":
        old = g.user["avatar"]
        con.execute("UPDATE users SET avatar=? WHERE id=?", (url, g.user["id"]))
    else:
        theme = store.loads(g.user["theme"], {})
        old = theme.get("bg_image", "")
        theme.update(bg_image=url, background="image")
        con.execute("UPDATE users SET theme=? WHERE id=?", (json.dumps(theme), g.user["id"]))
    if old and old.startswith("/uploads/"):
        try:
            os.remove(os.path.join(folder, os.path.basename(old)))
        except OSError:
            pass
    return jsonify(url=url)


def delete_upload(name):
    try:
        os.remove(os.path.join(current_app.config["DATA_DIR"], "uploads", os.path.basename(name)))
    except OSError:
        pass


@bp.post("/dashboard/media/<int:mid>/delete")
@login_required
def media_delete(mid):
    con = store.db()
    row = con.execute("SELECT * FROM media WHERE id=? AND user_id=?", (mid, g.user["id"])).fetchone() or abort(404)
    con.execute("DELETE FROM media WHERE id=?", (mid,))
    delete_upload(row["name"])
    return jsonify(ok=True)


@bp.post("/dashboard/themes")
@login_required
def theme_save():
    data = request.get_json(silent=True) or {}
    con = store.db()
    name = str(data.get("name", "")).strip()[:30] or "My theme"
    limit = billing.PERKS[g.plan]["themes"]
    if con.execute("SELECT COUNT(*) FROM themes WHERE user_id=?", (g.user["id"],)).fetchone()[0] >= limit:
        return jsonify(error=f"You can save {limit} theme(s) on your plan."), 403
    theme = pf.clean_theme(data.get("theme"), g.plan)
    tid = con.execute("INSERT INTO themes(user_id,name,theme,created_at) VALUES(?,?,?,?)",
                      (g.user["id"], name, json.dumps(theme), store.now())).lastrowid
    return jsonify(id=tid, name=name, theme=theme)


@bp.post("/dashboard/themes/<int:tid>/delete")
@login_required
def theme_delete(tid):
    store.db().execute("DELETE FROM themes WHERE id=? AND user_id=?", (tid, g.user["id"]))
    return jsonify(ok=True)


@bp.get("/dashboard/analytics.csv")
@login_required
def analytics_csv():
    since = today(billing.PERKS[g.plan]["history"] - 1)
    rows = store.db().execute("SELECT day,kind,ref,n FROM stats WHERE user_id=? AND day>=? ORDER BY day",
                              (g.user["id"], since)).fetchall()
    return csv_file("my-analytics", ["day", "kind", "detail", "count"], rows)


def csv_file(name, header, rows):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    # a cell starting with = + - @ would run as a formula in a spreadsheet
    writer.writerows([["'" + v if isinstance(v, str) and v[:1] in "=+-@\t\r" and v else v for v in row] for row in rows])
    return out.getvalue(), {"Content-Type": "text/csv; charset=utf-8",
                            "Content-Disposition": f"attachment; filename={name}.csv"}


@bp.get("/dashboard/export")
@login_required
def export_me():
    con = store.db()
    uid = g.user["id"]
    keys = ("email", "name", "handle", "display_name", "bio", "category", "plan", "plan_expires", "created_at")
    data = {k: g.user[k] for k in keys}
    data["theme"] = store.loads(g.user["theme"], {})
    data["blocks"] = public_blocks(store.loads(g.user["blocks"], []))
    for table, columns in (("orders", "id,plan,amount_paise,status,utr,created_at"),
                           ("messages", "name,contact,body,created_at"), ("themes", "name,theme"),
                           ("questions", "body,answer,created_at"), ("links", "code,url,title,clicks")):
        data[table] = [dict(r) for r in con.execute(f"SELECT {columns} FROM {table} WHERE user_id=?", (uid,))]
    return jsonify(data), {"Content-Disposition": "attachment; filename=my-data.json"}


@bp.post("/dashboard/delete")
@login_required
def delete_account():
    if request.form.get("confirm") != "DELETE":
        flash("Type DELETE to confirm.")
        return redirect(url_for("site.dashboard"))
    remove_user(g.user["id"])
    session.clear()
    return redirect(url_for("site.home"))


def remove_user(uid):
    """Payment records are kept; the person and their profile are removed."""
    con = store.db()
    user = con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not user:
        return
    for row in con.execute("SELECT name FROM media WHERE user_id=?", (uid,)).fetchall():
        delete_upload(row["name"])
    for url in (user["avatar"], store.loads(user["theme"], {}).get("bg_image")):
        if url and url.startswith("/uploads/"):
            try:
                os.remove(os.path.join(current_app.config["DATA_DIR"], "uploads", os.path.basename(url)))
            except OSError:
                pass
    con.execute("DELETE FROM replies WHERE ticket_id IN(SELECT id FROM tickets WHERE user_id=?)", (uid,))
    con.execute("DELETE FROM follows WHERE follower_id=?", (uid,))
    con.execute("DELETE FROM guestbook WHERE author_id=?", (uid,))
    con.execute("DELETE FROM blocked WHERE blocked_id=?", (uid,))
    con.execute("UPDATE messages SET sender_id=NULL WHERE sender_id=?", (uid,))
    con.execute("UPDATE questions SET asker_id=NULL WHERE asker_id=?", (uid,))
    for table in ("stats", "messages", "tickets", "media", "themes", "follows", "reactions", "votes", "subscribers",
                  "questions", "guestbook", "links", "notices", "blocked"):
        con.execute(f"DELETE FROM {table} WHERE user_id=?", (uid,))
    con.execute("DELETE FROM users WHERE id=?", (uid,))
    store.log(con, uid, "account_deleted")


# ---------- billing ----------

@bp.post("/pay/<plan>")
@login_required
def pay(plan):
    if plan not in ("pro", "partner"):
        abort(404)
    if not g.s["upi_id"]:
        flash("Payments are not switched on yet. Please contact support.")
        return redirect(url_for("site.pricing"))
    if billing.PLAN_RANK[g.plan] > billing.PLAN_RANK[plan]:
        flash("You already have a higher plan. Buy this one after it ends.")
        return redirect(url_for("site.pricing"))
    try:
        oid = billing.create_order(store.db(), g.user, plan, client_ip(), request.form.get("coupon", ""))
    except ValueError as exc:
        flash(str(exc))
        return redirect(url_for("site.pricing"))
    return redirect(url_for("site.order", oid=oid))


def own_order(oid):
    return store.db().execute("SELECT * FROM orders WHERE id=? AND user_id=?", (oid, g.user["id"])).fetchone() or abort(404)


def expire(order):
    if order["status"] == "pending" and order["expires_at"] < store.now() and not order["utr"]:
        return "expired"
    return order["status"]


@bp.get("/pay/order/<int:oid>")
@login_required
def order(oid):
    o = own_order(oid)
    link = billing.upi_link(g.s, o)
    return render_template("order.html", o=o, status=expire(o), link=link, qr=billing.qr_svg(link),
                           left=max(0, o["expires_at"] - store.now()))


@bp.get("/pay/order/<int:oid>/status")
@login_required
def order_status(oid):
    return jsonify(status=expire(own_order(oid)))


@bp.post("/pay/order/<int:oid>/utr")
@login_required
def order_utr(oid):
    o = own_order(oid)
    utr = re.sub(r"\s", "", request.form.get("utr", "")).upper()
    con = store.db()
    if o["status"] not in ("pending", "review"):
        flash("This order is closed.")
    elif not re.fullmatch(r"[A-Z0-9]{10,30}", utr):
        flash("Enter the UTR / transaction ID shown in your UPI app.")
    elif limited(("utr", g.user["id"]), 5, 3600):
        flash("Too many attempts. Contact support.")
    elif con.execute("SELECT 1 FROM orders WHERE utr=? AND user_id!=?", (utr, g.user["id"])).fetchone():
        store.flag(con, "reused_utr", "high", g.user["id"], f"Order #{oid} submitted another user's UTR {utr}")
        flash("That transaction ID cannot be used.")
    else:
        con.execute("UPDATE orders SET utr=? WHERE id=?", (utr, oid))
        mail_row = con.execute("SELECT * FROM emails WHERE utr=? AND verdict='unmatched' AND amount_paise=?",
                               (utr, o["amount_paise"])).fetchone()
        if mail_row:
            # a late payment still goes to a human, never auto-approved from a typed UTR
            con.execute("UPDATE orders SET status='review', note='Late payment found by UTR' WHERE id=?", (oid,))
        flash("Saved. We will verify it shortly.")
    return redirect(url_for("site.order", oid=oid))


# ---------- partner ----------

@bp.route("/partner", methods=["GET", "POST"])
@login_required
def partner():
    con = store.db()
    uid = g.user["id"]
    if g.plan != "partner":
        return render_template("partner.html", active=False)
    if request.method == "POST":
        action = request.form.get("action")
        if action == "brand":
            code = request.form.get("code", "").strip().upper()
            if not re.fullmatch(r"[A-Z0-9]{4,16}", code):
                flash("Code: 4-16 letters or numbers.")
            elif con.execute("SELECT 1 FROM users WHERE ref_code=? AND id!=?", (code, uid)).fetchone():
                flash("That code is taken.")
            else:
                con.execute("UPDATE users SET ref_code=?, partner_title=?, partner_message=? WHERE id=?",
                            (code, pf.no_ticks(request.form.get("title", ""))[:30], request.form.get("message", "")[:300], uid))
                flash("Partner branding saved.")
        elif action == "payout":
            upi = request.form.get("upi", "").strip()[:60]
            amount = billing.balance(con, uid)
            if not re.fullmatch(r"[\w.\-]{2,}@[a-zA-Z]{2,}", upi):
                flash("Enter a valid UPI ID.")
            else:
                con.execute("BEGIN IMMEDIATE")
                amount = billing.balance(con, uid)
                if amount < int(g.s["min_payout"]) * 100:
                    flash(f"Minimum payout is ₹{g.s['min_payout']}.")
                else:
                    con.execute("INSERT INTO payouts(partner_id,amount_paise,upi,created_at) VALUES(?,?,?,?)",
                                (uid, amount, upi, store.now()))
                    flash("Payout requested.")
                con.execute("COMMIT")
        return redirect(url_for("site.partner"))
    stats = {
        "clicks": con.execute("SELECT COALESCE(SUM(n),0) FROM stats WHERE user_id=? AND kind='refclick'", (uid,)).fetchone()[0],
        "signups": con.execute("SELECT COUNT(*) FROM users WHERE referred_by=?", (uid,)).fetchone()[0],
        "paid": con.execute("SELECT COUNT(DISTINCT user_id) FROM commissions WHERE partner_id=?", (uid,)).fetchone()[0],
        "balance": billing.balance(con, uid),
    }
    base = current_app.config["BASE_URL"] or request.url_root.rstrip("/")
    leaders = con.execute(
        "SELECT COALESCE(u.handle,'partner') handle, COUNT(DISTINCT c.user_id) n FROM commissions c "
        "JOIN users u ON u.id=c.partner_id WHERE c.status='available' AND u.banned=0 "
        "GROUP BY u.id ORDER BY n DESC LIMIT 10").fetchall()
    return render_template(
        "partner.html", level=billing.partner_level(con, uid), leaders=leaders, active=True, stats=stats, link=f"{base}/r/{g.user['ref_code']}",
        commissions=con.execute("SELECT * FROM commissions WHERE partner_id=? ORDER BY id DESC LIMIT 30", (uid,)).fetchall(),
        payouts=con.execute("SELECT * FROM payouts WHERE partner_id=? ORDER BY id DESC LIMIT 20", (uid,)).fetchall())


@bp.get("/partner/qr")
@login_required
def partner_qr():
    if g.plan != "partner":
        abort(404)
    base = current_app.config["BASE_URL"] or request.url_root.rstrip("/")
    return billing.qr_svg(f"{base}/r/{g.user['ref_code']}"), {"Content-Type": "image/svg+xml"}


@bp.get("/r/<code>")
def referral(code):
    p = store.db().execute("SELECT * FROM users WHERE ref_code=? AND banned=0", (code.upper(),)).fetchone()
    if not p or billing.effective_plan(p) != "partner":
        return redirect(url_for("site.home"))
    session["ref"] = p["ref_code"]
    if not limited(("ref", client_ip(), p["id"]), 1, 3600):
        bump(p["id"], "refclick")
    return render_template("referral.html", p=p)


# ---------- public profile ----------

def render_profile(person, theme, blocks, preview=False):
    plan = billing.effective_plan(person)
    shown = []
    clock = datetime.now(IST).strftime("%Y-%m-%dT%H:%M")
    for b in blocks:
        if not b.get("on"):
            continue
        if not preview and ((b.get("start") and clock < b["start"]) or (b.get("end") and clock > b["end"])):
            continue
        b = dict(b)
        if b["type"] in pf.PREMIUM_BLOCKS and plan == "free":
            continue
        if b["type"] in ("schedule", "stats", "timeline"):
            b["pairs"] = [(k.strip()[:40], v.strip()[:80]) for k, v in
                          (line.split(":", 1) for line in b["text"].splitlines() if ":" in line)][:20]
        if b["type"] == "poll":
            options = [line.strip()[:60] for line in b["text"].splitlines() if line.strip()][:6]
            counts = dict(store.db().execute("SELECT choice,COUNT(*) FROM votes WHERE user_id=? AND block_id=? "
                                             "GROUP BY choice", (person["id"], b["id"])).fetchall())
            total = sum(counts.values())
            b["total"] = total
            b["options"] = [(i, o, round(100 * counts.get(i, 0) / total) if total else 0) for i, o in enumerate(options)]
        if b["type"] == "tip" and b["url"]:
            link = "upi://pay?" + urlencode({"pa": b["url"], "pn": person["display_name"] or person["handle"], "cu": "INR"})
            b["pay"], b["qr"] = link, billing.qr_svg(link)
        if b["type"] == "ask":
            b["answers"] = store.db().execute("SELECT body,answer FROM questions WHERE user_id=? AND answer IS NOT NULL "
                                              "ORDER BY answered_at DESC, id DESC LIMIT 5", (person["id"],)).fetchall()
        if b["type"] == "guestbook":
            b["notes"] = store.db().execute(
                "SELECT x.id,x.body,x.author_id,u.handle,u.verified FROM guestbook x JOIN users u ON u.id=x.author_id "
                "WHERE x.user_id=? AND x.spam=0 AND u.banned=0 AND u.hidden=0 ORDER BY x.id DESC LIMIT 8",
                (person["id"],)).fetchall()
        if b["type"] == "skills":
            b["bars"] = [(name.strip()[:30], min(100, int(value))) for name, value in
                         re.findall(r"^([^:\n]+):\s*(\d{1,3})", b["text"], re.M)][:20]
        if b["type"] == "youtube":
            b["embed"] = pf.youtube_id(b["url"])
        if b["type"] == "spotify":
            b["embed"] = pf.spotify_path(b["url"])
        shown.append(b)
    socials = [b for b in shown if b["type"] == "social" and b["url"]]
    views = 0
    if theme.get("show_views"):
        views = store.db().execute("SELECT COALESCE(SUM(n),0) FROM stats WHERE user_id=? AND kind='view'",
                                   (person["id"],)).fetchone()[0]
    con = store.db()
    uid = person["id"]
    social = {
        "followers": con.execute("SELECT COUNT(*) FROM follows WHERE user_id=?", (uid,)).fetchone()[0],
        "following": bool(g.user and con.execute("SELECT 1 FROM follows WHERE follower_id=? AND user_id=?",
                                                 (g.user["id"], uid)).fetchone()),
        "reactions": dict(con.execute("SELECT kind,COUNT(*) FROM reactions WHERE user_id=? GROUP BY kind", (uid,)).fetchall()),
    }
    status = person["status"] if (person["status_until"] or 0) > store.now() else ""
    return render_template("profile.html", status=status, social=social, views=views, p=person, t=theme, plan=plan, preview=preview, socials=socials,
                           blocks=[b for b in shown if b["type"] != "social"])


@bp.get("/<handle>")
def public_profile(handle):
    con = store.db()
    person = con.execute("SELECT * FROM users WHERE handle=?", (handle.lower(),)).fetchone()
    if not person or person["banned"] or (person["hidden"] and not g.admin):
        abort(404)
    plan = billing.effective_plan(person)
    theme = pf.clean_theme(store.loads(person["theme"], {}), plan)
    blocks = store.loads(person["blocks"], [])[:block_limit(plan)]
    mine = g.user and g.user["id"] == person["id"]
    if not mine and not limited(("view", client_ip(), person["id"]), 1, 600):
        bump(person["id"], "view")
        bump(person["id"], "hour", datetime.now(IST).strftime("%H"))
        agent = request.headers.get("User-Agent", "").lower()
        bump(person["id"], "device", "mobile" if any(x in agent for x in ("android", "iphone", "mobile")) else "desktop")
        source = urlparse(request.referrer or "").netloc.lower().removeprefix("www.")
        bump(person["id"], "source", source[:60] if source and source != request.host else "direct")
    return render_profile(person, theme, blocks)


@bp.get("/<handle>/qr")
def profile_qr(handle):
    person = store.db().execute("SELECT id,handle FROM users WHERE handle=? AND banned=0 AND hidden=0",
                                (handle.lower(),)).fetchone() or abort(404)
    press(person["id"], "qr")
    base = current_app.config["BASE_URL"] or request.url_root.rstrip("/")
    return billing.qr_svg(f"{base}/{person['handle']}"), {"Content-Type": "image/svg+xml"}


@bp.route("/go/<handle>/<bid>", methods=["GET", "POST"])
def go(handle, bid):
    person = store.db().execute("SELECT * FROM users WHERE handle=? AND banned=0 AND hidden=0", (handle,)).fetchone()
    if not person:
        abort(404)
    block = next((b for b in store.loads(person["blocks"], []) if b["id"] == bid and b.get("on")), None)
    if not block or not block["url"]:
        abort(404)
    if block.get("lock"):
        wrong = False
        if request.method == "POST":
            if limited(("unlock", client_ip(), person["id"], bid), 8, 600):
                abort(429)
            wrong = not check_password_hash(block["lock"], request.form.get("password", ""))
        if request.method == "GET" or wrong:
            return render_template("unlock.html", title=block["title"], wrong=wrong)
    press(person["id"], bid, "click")
    return redirect(block["url"])


@bp.post("/report/<handle>")
@login_required
def report(handle):
    con = store.db()
    person = con.execute("SELECT id FROM users WHERE handle=?", (handle,)).fetchone() or abort(404)
    if limited(("report", client_ip()), 4, 3600):
        abort(429)
    con.execute("INSERT INTO reports(user_id,reason,ip,created_at) VALUES(?,?,?,?)",
                (person["id"], request.form.get("reason", "")[:300], client_ip(), store.now()))
    return render_template("message.html", title="Report sent", text="Thank you. Our team will review this profile.")
