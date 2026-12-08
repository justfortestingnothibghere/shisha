"""Visitor messages to creators, support tickets and announcements."""
import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from . import client_ip, limited
from . import db as store
from .activity import block, is_blocked, notify, press
from .site import login_required

bp = Blueprint("community", __name__)


def spam_score(text, con):
    low = text.lower()
    score = 2 * max(0, len(re.findall(r"https?://|www\.|t\.me/", low)) - 1)
    score += 3 * any(r["value"] in low for r in con.execute("SELECT value FROM blocklist WHERE kind='word'"))
    score += 2 * any(w in low for w in ("free money", "crypto giveaway", "double your", "guaranteed profit",
                                        "send otp", "lottery winner", "click here to claim"))
    score += 1 if re.search(r"(.)\1{9,}", low) else 0
    return score


@bp.post("/report/message/<handle>")
@login_required
def send_message(handle):
    con = store.db()
    person = con.execute("SELECT * FROM users WHERE handle=? AND banned=0 AND hidden=0", (handle,)).fetchone() or abort(404)
    if not any(b["type"] == "contact" and b.get("on") for b in store.loads(person["blocks"], [])):
        abort(404)
    if limited(("message", client_ip()), 5, 3600):
        abort(429)
    contact = request.form.get("contact", "").strip()[:100]
    body = request.form.get("body", "").strip()[:1000]
    if not body:
        abort(400, "Write a message first.")
    name = (g.user["display_name"] or g.user["name"] or "Someone")[:60]
    # a blocked sender sees the same page, but nothing is delivered
    if not request.form.get("website") and not is_blocked(person["id"], g.user["id"]):
        spam = int(spam_score(body, con) >= 2)
        con.execute("INSERT INTO messages(user_id,sender_id,name,contact,body,ip,spam,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (person["id"], g.user["id"], name, contact, body, client_ip(), spam, store.now()))
        press(person["id"], "message")
        if not spam:
            notify(person["id"], "You have a new message.", "/inbox")
    return render_template("message.html", title="Message sent",
                           text="If the creator replies, you will see it under Alerts.")


@bp.route("/inbox", methods=["GET", "POST"])
@login_required
def inbox():
    con = store.db()
    uid = g.user["id"]
    if request.method == "POST":
        row = con.execute("SELECT * FROM messages WHERE id=? AND user_id=?",
                          (request.form.get("id", type=int), uid)).fetchone() or abort(404)
        action = request.form.get("action")
        reply = request.form.get("reply", "").strip()[:1000]
        if action == "delete":
            con.execute("DELETE FROM messages WHERE id=?", (row["id"],))
        elif action == "block" and row["sender_id"]:
            block(uid, row["sender_id"], row["name"])
            flash("Sender blocked.")
        elif action == "reply" and row["sender_id"] and reply:
            if limited(("reply", uid), 60, 3600):
                abort(429)
            con.execute("UPDATE messages SET reply=? WHERE id=?", (reply, row["id"]))
            if not is_blocked(row["sender_id"], uid):
                notify(row["sender_id"], f"@{g.user['handle']} replied to your message.", "/sent")
            flash("Reply sent.")
        return redirect(url_for("community.inbox", spam=request.args.get("spam")))
    spam = 1 if request.args.get("spam") else 0
    rows = con.execute("SELECT m.*, u.handle sender_handle FROM messages m LEFT JOIN users u ON u.id=m.sender_id "
                       "WHERE m.user_id=? AND m.spam=? ORDER BY m.id DESC LIMIT 100", (uid, spam)).fetchall()
    con.execute("UPDATE messages SET seen=1 WHERE user_id=? AND spam=?", (uid, spam))
    return render_template("inbox.html", rows=rows, spam=spam)


@bp.get("/alerts")
@login_required
def alerts():
    con = store.db()
    rows = con.execute("SELECT * FROM notices WHERE user_id=? ORDER BY id DESC LIMIT 60", (g.user["id"],)).fetchall()
    con.execute("UPDATE notices SET seen=1 WHERE user_id=?", (g.user["id"],))
    return render_template("alerts.html", rows=rows)


@bp.get("/sent")
@login_required
def sent():
    con = store.db()
    uid = g.user["id"]
    return render_template(
        "sent.html",
        messages=con.execute("SELECT m.body,m.reply,m.created_at,u.handle FROM messages m JOIN users u ON u.id=m.user_id "
                             "WHERE m.sender_id=? ORDER BY m.id DESC LIMIT 100", (uid,)).fetchall(),
        questions=con.execute("SELECT q.body,q.answer,q.created_at,u.handle FROM questions q JOIN users u ON u.id=q.user_id "
                              "WHERE q.asker_id=? ORDER BY q.id DESC LIMIT 100", (uid,)).fetchall())


@bp.route("/blocked", methods=["GET", "POST"])
@login_required
def blocked():
    con = store.db()
    uid = g.user["id"]
    if request.method == "POST":
        con.execute("DELETE FROM blocked WHERE user_id=? AND rowid=?", (uid, request.form.get("unblock", type=int)))
        return redirect(url_for("community.blocked"))
    return render_template("blocked.html", rows=con.execute(
        "SELECT rowid AS row, label, created_at FROM blocked WHERE user_id=? ORDER BY created_at DESC", (uid,)).fetchall())


@bp.route("/support", methods=["GET", "POST"])
@login_required
def support():
    con = store.db()
    uid = g.user["id"]
    if request.method == "POST":
        body = request.form.get("body", "").strip()[:2000]
        tid = request.form.get("ticket", type=int)
        if not body:
            flash("Write your message first.")
        elif limited(("ticket", uid), 10, 3600):
            flash("Too many messages. Try again later.")
        else:
            t = store.now()
            if tid:
                if not con.execute("SELECT 1 FROM tickets WHERE id=? AND user_id=?", (tid, uid)).fetchone():
                    abort(404)
                con.execute("UPDATE tickets SET status='open', updated_at=? WHERE id=?", (t, tid))
            else:
                subject = request.form.get("subject", "").strip()[:100] or "Help needed"
                tid = con.execute("INSERT INTO tickets(user_id,subject,created_at,updated_at) VALUES(?,?,?,?)",
                                  (uid, subject, t, t)).lastrowid
            con.execute("INSERT INTO replies(ticket_id,from_admin,body,created_at) VALUES(?,0,?,?)", (tid, body, t))
            flash("Sent to support.")
        return redirect(url_for("community.support"))
    tickets = con.execute("SELECT * FROM tickets WHERE user_id=? ORDER BY updated_at DESC LIMIT 30", (uid,)).fetchall()
    threads = {t["id"]: con.execute("SELECT * FROM replies WHERE ticket_id=? ORDER BY id", (t["id"],)).fetchall()
               for t in tickets}
    return render_template("support.html", tickets=tickets, threads=threads)


@bp.get("/news")
@login_required
def news():
    con = store.db()
    rows = con.execute("SELECT * FROM news WHERE audience IN('all',?) ORDER BY id DESC LIMIT 50", (g.plan,)).fetchall()
    if rows:
        con.execute("UPDATE users SET news_seen=? WHERE id=?", (rows[0]["id"], g.user["id"]))
    return render_template("news.html", rows=rows)
