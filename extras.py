"""Ask-me-anything, guestbook, short links, status line, top creators and the installable-app file."""
import re
import secrets
from urllib.parse import urlparse

from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for

from . import billing, client_ip, limited
from . import db as store
from . import profile as pf
from .activity import block, is_blocked, notify, press
from .community import spam_score
from .site import login_required, today
from .social import person_or_404

bp = Blueprint("extras", __name__)
SHORTENERS = ("bit.ly", "tinyurl.com", "cutt.ly", "t.co", "is.gd", "shorturl.at", "rb.gy", "goo.gl",
              "grabify.link", "iplogger.org", "iplogger.com")
CODE = re.compile(r"[a-z0-9-]{3,30}")


def has_block(person, kind):
    if not any(b["type"] == kind and b.get("on") for b in store.loads(person["blocks"], [])):
        abort(404)


def done(title, text):
    return render_template("message.html", title=title, text=text)


# ---------- ask me anything ----------

@bp.post("/s/ask/<handle>")
@login_required
def ask(handle):
    person = person_or_404(handle)
    has_block(person, "ask")
    if limited(("ask", client_ip()), 5, 3600):
        abort(429)
    body = request.form.get("body", "").strip()[:300]
    if not body:
        abort(400, "Write a question first.")
    if not request.form.get("website") and not is_blocked(person["id"], g.user["id"]):
        con = store.db()
        spam = int(spam_score(body, con) >= 2)
        con.execute("INSERT INTO questions(user_id,asker_id,body,spam,ip,created_at) VALUES(?,?,?,?,?,?)",
                    (person["id"], g.user["id"], body, spam, client_ip(), store.now()))
        press(person["id"], "ask")
        if not spam:
            notify(person["id"], "You have a new question.", "/questions")
    return done("Question sent", "Your name stays hidden from the creator. If they answer, you will see it under Alerts.")


@bp.route("/questions", methods=["GET", "POST"])
@login_required
def questions():
    con = store.db()
    uid = g.user["id"]
    if request.method == "POST":
        qid = request.form.get("id", type=int)
        row = con.execute("SELECT * FROM questions WHERE id=? AND user_id=?", (qid, uid)).fetchone() or abort(404)
        if request.form.get("action") == "block":
            block(uid, row["asker_id"], "Hidden question sender")
            flash("Sender blocked.")
        elif request.form.get("action") == "delete":
            con.execute("DELETE FROM questions WHERE id=? AND user_id=?", (qid, uid))
        else:
            answer = request.form.get("answer", "").strip()[:600]
            con.execute("UPDATE questions SET answer=?, answered_at=? WHERE id=? AND user_id=?",
                        (answer or None, store.now() if answer else None, qid, uid))
            if answer and not row["answer"] and row["asker_id"] and not is_blocked(row["asker_id"], uid):
                notify(row["asker_id"], f"@{g.user['handle']} answered your question.", "/sent")
            flash("Answer published." if answer else "Answer removed from your page.")
        return redirect(url_for("extras.questions", spam=request.args.get("spam")))
    spam = 1 if request.args.get("spam") else 0
    return render_template("questions.html", spam=spam, rows=con.execute(
        "SELECT * FROM questions WHERE user_id=? AND spam=? ORDER BY answer IS NOT NULL, id DESC LIMIT 100",
        (uid, spam)).fetchall())


# ---------- guestbook ----------

@bp.post("/s/sign/<handle>")
@login_required
def sign(handle):
    person = person_or_404(handle)
    has_block(person, "guestbook")
    if not g.user["handle"]:
        abort(400, "Claim your own username first, so people can see who signed.")
    if limited(("sign", g.user["id"]), 5, 3600):
        abort(429)
    body = request.form.get("body", "").strip()[:200]
    if not body:
        abort(400, "Write something first.")
    con = store.db()
    if is_blocked(person["id"], g.user["id"]):
        return done("Not delivered", "This creator is not accepting notes from you.")
    spam = int(spam_score(body, con) >= 2)
    press(person["id"], "sign")
    if not spam:
        notify(person["id"], "Someone signed your guestbook.", f"/{person['handle']}")
    con.execute("INSERT INTO guestbook(user_id,author_id,body,spam,created_at) VALUES(?,?,?,?,?)",
                (person["id"], g.user["id"], body, spam, store.now()))
    if spam:
        return done("Held for review", "Your note looks like spam, so it is not shown.")
    return redirect(url_for("site.public_profile", handle=handle))


@bp.post("/s/unsign/<int:entry>")
@login_required
def unsign(entry):
    """The page owner or the writer can remove a note."""
    store.db().execute("DELETE FROM guestbook WHERE id=? AND (user_id=? OR author_id=?)",
                       (entry, g.user["id"], g.user["id"]))
    return redirect(url_for("site.public_profile", handle=g.user["handle"]) if g.user["handle"]
                    else url_for("site.dashboard"))


# ---------- short links ----------

def bad_destination(url, con):
    if not url:
        return "Enter a full web address that starts with https://"
    host = urlparse(url).netloc.lower().split(":")[0].removeprefix("www.")
    if host in SHORTENERS or host == request.host.split(":")[0]:
        return "Links to other shorteners or back to this site are not allowed."
    low = url.lower()
    if any(r["value"] in low for r in con.execute("SELECT value FROM blocklist WHERE kind='word'")):
        return "That address is not allowed."
    return ""


@bp.route("/links", methods=["GET", "POST"])
@login_required
def links():
    con = store.db()
    uid = g.user["id"]
    limit = billing.PERKS[g.plan]["links"]
    if request.method == "POST":
        if request.form.get("delete"):
            con.execute("DELETE FROM links WHERE code=? AND user_id=?", (request.form["delete"], uid))
            return redirect(url_for("extras.links"))
        url = pf.safe_url(request.form.get("url", ""), ("http", "https"))
        custom = request.form.get("code", "").strip().lower()
        code = custom if custom and g.plan != "free" else secrets.token_hex(3)
        problem = bad_destination(url, con)
        if con.execute("SELECT COUNT(*) FROM links WHERE user_id=?", (uid,)).fetchone()[0] >= limit:
            problem = f"Your plan allows {limit} short links."
        elif not CODE.fullmatch(code):
            problem = "Custom name: 3-30 letters, numbers or dashes."
        elif con.execute("SELECT 1 FROM links WHERE code=?", (code,)).fetchone():
            problem = "That name is taken."
        elif limited(("shorten", uid), 30, 3600):
            problem = "Too many new links. Try again later."
        if problem:
            flash(problem)
        else:
            con.execute("INSERT INTO links(code,user_id,url,title,created_at) VALUES(?,?,?,?,?)",
                        (code, uid, url, request.form.get("title", "").strip()[:60], store.now()))
            flash("Short link created.")
        return redirect(url_for("extras.links"))
    base = current_app.config["BASE_URL"] or request.url_root.rstrip("/")
    return render_template("links.html", limit=limit, base=base, rows=con.execute(
        "SELECT * FROM links WHERE user_id=? ORDER BY created_at DESC", (uid,)).fetchall())


@bp.get("/l/<code>")
def follow_link(code):
    """Free links show where they lead first, which makes disguised scam links harder."""
    con = store.db()
    row = con.execute("SELECT l.*, u.plan, u.plan_expires, u.handle FROM links l JOIN users u ON u.id=l.user_id "
                      "WHERE l.code=? AND l.disabled=0 AND u.banned=0 AND u.hidden=0", (code.lower(),)).fetchone() or abort(404)
    if not limited(("short", client_ip(), code), 1, 60):
        con.execute("UPDATE links SET clicks=clicks+1 WHERE code=?", (row["code"],))
    if billing.effective_plan(row) == "free":
        return render_template("leaving.html", row=row)
    return redirect(row["url"])


# ---------- status ----------

@bp.post("/status")
@login_required
def status():
    text = pf.no_ticks(request.form.get("status", ""))[:60]
    days = request.form.get("days", 1, type=int)
    days = days if days in (1, 7, 30) else 1
    store.db().execute("UPDATE users SET status=?, status_until=? WHERE id=?",
                       (text or None, store.now() + days * 86400 if text else 0, g.user["id"]))
    flash("Status updated." if text else "Status cleared.")
    return redirect(url_for("site.dashboard"))


# ---------- top creators ----------

@bp.get("/top")
def top():
    con = store.db()
    columns = "u.handle,u.display_name,u.category,u.avatar,u.verified"
    where = "u.handle IS NOT NULL AND u.banned=0 AND u.hidden=0 AND u.discoverable=1"
    followed = con.execute(f"SELECT {columns}, COUNT(*) n FROM follows f JOIN users u ON u.id=f.user_id "
                           f"WHERE {where} GROUP BY u.id ORDER BY n DESC LIMIT 10").fetchall()
    viewed = con.execute(f"SELECT {columns}, SUM(s.n) n FROM stats s JOIN users u ON u.id=s.user_id "
                         f"WHERE s.kind='view' AND s.day>=? AND {where} GROUP BY u.id ORDER BY n DESC LIMIT 10",
                         (today(6),)).fetchall()
    return render_template("top.html", boards=[("Most viewed this week", "views", viewed),
                                               ("Most followed", "followers", followed)])


@bp.get("/manifest.webmanifest")
def manifest():
    name = g.s["site_name"]
    response = jsonify(name=name, short_name=name[:12], start_url="/dashboard", display="standalone",
                       background_color="#0b0a14", theme_color="#0b0a14", icons=[
                           {"src": url_for("static", filename=f"icon-{s}.png"), "sizes": f"{s}x{s}",
                            "type": "image/png", "purpose": "any"} for s in (192, 512)])
    response.mimetype = "application/manifest+json"
    return response
