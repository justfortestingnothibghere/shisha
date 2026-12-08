"""Follow, reactions, polls, subscribers, contact card and verification invites."""
import hashlib
import re

from flask import Blueprint, Response, abort, current_app, flash, g, redirect, render_template, request, url_for

from . import client_ip, limited
from . import db as store
from .activity import is_blocked, notify, press
from .site import csv_file, login_required

bp = Blueprint("social", __name__)
REACTIONS = {"love": "\u2764\ufe0f", "fire": "\U0001F525", "clap": "\U0001F44F", "wow": "\U0001F929"}


def person_or_404(handle):
    return store.db().execute("SELECT * FROM users WHERE handle=? AND banned=0 AND hidden=0",
                              (handle,)).fetchone() or abort(404)


def voter():
    """A one-way id for a visitor, so votes can be limited without storing the IP next to them."""
    who = str(g.user["id"]) if g.user else client_ip()
    return hashlib.sha256(f"{current_app.config['SECRET_KEY']}|{who}".encode()).hexdigest()[:24]


def block_of(person, bid, kind):
    return next((b for b in store.loads(person["blocks"], [])
                 if b["id"] == bid and b["type"] == kind and b.get("on")), None) or abort(404)


def back(handle):
    return redirect(url_for("site.public_profile", handle=handle))


@bp.post("/s/follow/<handle>")
@login_required
def follow(handle):
    person = person_or_404(handle)
    con = store.db()
    if person["id"] != g.user["id"] and not limited(("follow", g.user["id"]), 60, 3600):
        if con.execute("DELETE FROM follows WHERE follower_id=? AND user_id=?", (g.user["id"], person["id"])).rowcount == 0:
            if not is_blocked(person["id"], g.user["id"]):
                con.execute("INSERT INTO follows VALUES(?,?,?)", (g.user["id"], person["id"], store.now()))
                press(person["id"], "follow")
                notify(person["id"], "You have a new follower.", "/following")
    return back(handle)


@bp.get("/following")
@login_required
def following():
    con = store.db()
    columns = "u.handle,u.display_name,u.category,u.avatar,u.verified"
    where = "u.handle IS NOT NULL AND u.banned=0 AND u.hidden=0"
    return render_template(
        "following.html",
        following=con.execute(f"SELECT {columns} FROM follows f JOIN users u ON u.id=f.user_id WHERE f.follower_id=? "
                              f"AND {where} ORDER BY f.created_at DESC LIMIT 200", (g.user["id"],)).fetchall(),
        followers=con.execute(f"SELECT {columns} FROM follows f JOIN users u ON u.id=f.follower_id WHERE f.user_id=? "
                              f"AND {where} ORDER BY f.created_at DESC LIMIT 200", (g.user["id"],)).fetchall())


@bp.post("/s/react/<handle>/<kind>")
@login_required
def react(handle, kind):
    person = person_or_404(handle)
    if kind not in REACTIONS:
        abort(404)
    if not limited(("react", client_ip()), 40, 3600):
        store.db().execute("INSERT OR IGNORE INTO reactions VALUES(?,?,?,date('now'))", (person["id"], kind, voter()))
        press(person["id"], "react")
    return back(handle)


@bp.post("/s/vote/<handle>/<bid>")
@login_required
def vote(handle, bid):
    person = person_or_404(handle)
    block = block_of(person, bid, "poll")
    options = [line for line in block["text"].splitlines() if line.strip()][:6]
    choice = request.form.get("choice", type=int)
    if choice is None or not 0 <= choice < len(options):
        abort(400, "Pick one option.")
    if not limited(("vote", client_ip()), 30, 3600):
        store.db().execute("INSERT OR IGNORE INTO votes VALUES(?,?,?,?)", (person["id"], bid, voter(), choice))
        press(person["id"], "vote")
    return back(handle)


@bp.post("/s/subscribe/<handle>/<bid>")
@login_required
def subscribe(handle, bid):
    person = person_or_404(handle)
    block_of(person, bid, "subscribe")
    if limited(("subscribe", client_ip()), 5, 3600):
        abort(429)
    if not request.form.get("consent"):
        abort(400, "Tick the box to join the list.")
    email = g.user["email"]  # the signed-in, verified address, so nobody can add someone else
    press(person["id"], "subscribe")
    store.db().execute("INSERT OR IGNORE INTO subscribers(user_id,email,created_at) VALUES(?,?,?)",
                       (person["id"], email, store.now()))
    return render_template("message.html", title="Subscribed", text="Your email was added to this creator's list.")


@bp.route("/subscribers", methods=["GET", "POST"])
@login_required
def subscribers():
    con = store.db()
    uid = g.user["id"]
    if request.method == "POST":
        if request.form.get("delete"):
            con.execute("DELETE FROM subscribers WHERE id=? AND user_id=?", (request.form.get("delete", type=int), uid))
            return redirect(url_for("social.subscribers"))
        rows = con.execute("SELECT email, datetime(created_at,'unixepoch') FROM subscribers WHERE user_id=?", (uid,))
        return csv_file("subscribers", ["email", "joined_utc"], rows.fetchall())
    return render_template("subscribers.html", rows=con.execute(
        "SELECT * FROM subscribers WHERE user_id=? ORDER BY id DESC LIMIT 500", (uid,)).fetchall())


@bp.get("/s/card/<handle>")
def contact_card(handle):
    person = person_or_404(handle)
    press(person["id"], "contact")
    clean = lambda v: re.sub(r"[\r\n]+", " ", v or "").replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;")
    base = current_app.config["BASE_URL"] or request.url_root.rstrip("/")
    card = "\r\n".join(["BEGIN:VCARD", "VERSION:3.0", f"FN:{clean(person['display_name'] or handle)}",
                        f"TITLE:{clean(person['category'])}", f"URL:{base}/{person['handle']}",
                        f"NOTE:{clean(person['bio'])}", "END:VCARD", ""])
    return Response(card, mimetype="text/vcard",
                    headers={"Content-Disposition": f"attachment; filename={person['handle']}.vcf"})


@bp.post("/verification")
@login_required
def verification():
    """Only people an admin invited can accept; there is no way to apply."""
    con = store.db()
    if not g.user["verify_invite"]:
        abort(404)
    if request.form.get("answer") == "accept":
        if not g.user["handle"]:
            flash("Claim your username first, then accept the invitation.")
            return redirect(url_for("site.dashboard"))
        con.execute("UPDATE users SET verified=1, verify_invite=0 WHERE id=?", (g.user["id"],))
        flash("You now have the blue tick.")
    else:
        con.execute("UPDATE users SET verify_invite=0 WHERE id=?", (g.user["id"],))
    store.log(con, g.user["id"], "verification_" + ("accepted" if request.form.get("answer") == "accept" else "declined"))
    return redirect(url_for("site.dashboard"))


@bp.post("/s/tap/<handle>/<any(share, tip):name>")
def tap(handle, name):
    """Counts buttons that never reach the server by themselves."""
    press(person_or_404(handle)["id"], name)
    return "", 204
