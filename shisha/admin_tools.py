"""Extra admin screens: live monitor, analytics, tickets, coupons, broadcast, scanner, exports."""
import csv
import io
import os
import re
import shutil
import time

from flask import (Response, abort, current_app, flash, g, redirect, render_template, request, send_file, session,
                   url_for)

from . import REQUESTS, STARTED, backup, mail
from . import db as store
from .admin import audit, bp, one, table
from .community import spam_score
from .site import today


@bp.get("/live")
def live():
    t = store.now()
    return render_template(
        "admin/live.html", requests=list(REQUESTS)[:100],
        online=table("SELECT id,email,handle,last_seen,last_ip FROM users WHERE last_seen>? ORDER BY last_seen DESC", (t - 300,)),
        health={
            "Uptime": f"{int(time.time() - STARTED) // 3600} h {int(time.time() - STARTED) % 3600 // 60} min",
            "Database": f"{os.path.getsize(current_app.config['DB_PATH']) / 1048576:.2f} MB",
            "Disk free": f"{shutil.disk_usage(current_app.config['DATA_DIR']).free / 1073741824:.2f} GB",
            "Mail checker": mail.STATE["last_error"] or ("OK" if mail.STATE["last_run"] else "not started"),
            "Errors in last 300 requests": sum(1 for r in REQUESTS if r[3] >= 500),
        })


@bp.get("/analytics")
def analytics():
    t = store.now()
    days = []
    for i in range(29, -1, -1):
        end = t - i * 86400
        days.append((today(i)[5:], one("SELECT COALESCE(SUM(amount_paise),0) FROM orders WHERE status='paid' "
                                       "AND paid_at>? AND paid_at<=?", (end - 86400, end))))
    groups = {
        "Plans": table("SELECT CASE WHEN plan_expires>? THEN plan ELSE 'free' END k, COUNT(*) n FROM users GROUP BY k ORDER BY n DESC", (t,)),
        "Categories": table("SELECT COALESCE(category,'not set') k, COUNT(*) n FROM users GROUP BY k ORDER BY n DESC"),
        "Visitor devices": table("SELECT ref k, SUM(n) n FROM stats WHERE kind='device' GROUP BY ref ORDER BY n DESC"),
        "Traffic sources": table("SELECT ref k, SUM(n) n FROM stats WHERE kind='source' GROUP BY ref ORDER BY n DESC LIMIT 15"),
        "Top profiles": table("SELECT COALESCE(u.handle,u.email) k, SUM(s.n) n FROM stats s JOIN users u ON u.id=s.user_id "
                              "WHERE s.kind='view' GROUP BY u.id ORDER BY n DESC LIMIT 15"),
        "Order results": table("SELECT status k, COUNT(*) n FROM orders GROUP BY status ORDER BY n DESC"),
    }
    return render_template("admin/analytics.html", days=days, peak=max([n for _, n in days] + [1]), groups=groups)


@bp.route("/tickets", methods=["GET", "POST"])
def tickets():
    con = store.db()
    if request.method == "POST":
        tid = request.form.get("ticket", type=int)
        body = request.form.get("body", "").strip()[:2000]
        status = "closed" if request.form.get("action") == "close" else "answered"
        if body:
            con.execute("INSERT INTO replies(ticket_id,from_admin,body,created_at) VALUES(?,1,?,?)", (tid, body, store.now()))
        if body or status == "closed":
            con.execute("UPDATE tickets SET status=?, updated_at=? WHERE id=?", (status, store.now(), tid))
            audit("ticket_" + status, f"#{tid}")
        return redirect(url_for("admin.tickets"))
    rows = table("SELECT t.*, u.email FROM tickets t LEFT JOIN users u ON u.id=t.user_id "
                 "ORDER BY t.status!='open', t.updated_at DESC LIMIT 100")
    threads = {r["id"]: table("SELECT * FROM replies WHERE ticket_id=? ORDER BY id", (r["id"],)) for r in rows}
    return render_template("admin/tickets.html", rows=rows, threads=threads)


@bp.route("/coupons", methods=["GET", "POST"])
def coupons():
    con = store.db()
    if request.method == "POST":
        if request.form.get("toggle"):
            con.execute("UPDATE coupons SET active=1-active WHERE code=?", (request.form["toggle"],))
            audit("coupon_toggle", request.form["toggle"])
        else:
            code = request.form.get("code", "").strip().upper()
            percent = request.form.get("percent", 0, type=int)
            uses = request.form.get("max_uses", 0, type=int)
            days = request.form.get("days", 0, type=int)
            if not re.fullmatch(r"[A-Z0-9]{3,20}", code) or not 1 <= percent <= 90 or uses < 1:
                flash("Code 3-20 letters/numbers, discount 1-90%, at least 1 use.")
            else:
                con.execute("INSERT OR REPLACE INTO coupons(code,percent,max_uses,expires_at,created_at) VALUES(?,?,?,?,?)",
                            (code, percent, uses, store.now() + days * 86400 if days > 0 else 0, store.now()))
                audit("coupon_create", f"{code} {percent}%")
        return redirect(url_for("admin.coupons"))
    return render_template("admin/coupons.html", rows=table(
        "SELECT c.*, (SELECT COUNT(*) FROM orders o WHERE o.coupon=c.code AND o.status='paid') used "
        "FROM coupons c ORDER BY created_at DESC"))


@bp.route("/broadcast", methods=["GET", "POST"])
def broadcast():
    con = store.db()
    if request.method == "POST":
        if request.form.get("delete"):
            con.execute("DELETE FROM news WHERE id=?", (request.form.get("delete", type=int),))
        else:
            audience = request.form.get("audience")
            title = request.form.get("title", "").strip()[:100]
            body = request.form.get("body", "").strip()[:2000]
            if audience in ("all", "free", "pro", "partner") and title:
                con.execute("INSERT INTO news(audience,title,body,created_at) VALUES(?,?,?,?)",
                            (audience, title, body, store.now()))
        audit("broadcast", request.form.get("title", ""))
        return redirect(url_for("admin.broadcast"))
    return render_template("admin/broadcast.html", rows=table("SELECT * FROM news ORDER BY id DESC LIMIT 50"))


PHISHING = ("login", "verify your account", "free followers", "free diamonds", "free uc", "otp", "hack tool",
            "double your money", "guaranteed profit", "betting", "casino")
SHORTENERS = ("bit.ly/", "tinyurl.com/", "cutt.ly/", "is.gd/", "grabify", "iplogger")


@bp.route("/community", methods=["GET", "POST"])
def community():
    con = store.db()
    if request.method == "POST":
        if request.form.get("toggle"):
            con.execute("UPDATE links SET disabled=1-disabled WHERE code=?", (request.form["toggle"],))
            audit("link_toggle", request.form["toggle"])
        for field, name in (("question", "questions"), ("note", "guestbook")):
            if request.form.get(field):
                con.execute(f"DELETE FROM {name} WHERE id=?", (request.form.get(field, type=int),))
                audit("delete_" + field, request.form[field])
        return redirect(url_for("admin.community"))
    joined = "SELECT x.*, u.email FROM {} x JOIN users u ON u.id=x.user_id ORDER BY x.{} DESC LIMIT 100"
    return render_template("admin/community.html", links=table(joined.format("links", "created_at")),
                           questions=table("SELECT x.*, u.email, a.email sender FROM questions x JOIN users u ON u.id=x.user_id "
                                           "LEFT JOIN users a ON a.id=x.asker_id ORDER BY x.id DESC LIMIT 100"), notes=table(joined.format("guestbook", "id")))


@bp.route("/scanner", methods=["GET", "POST"])
def scanner():
    """Scores published profiles; it only flags, a person decides."""
    con = store.db()
    results = []
    for u in table("SELECT * FROM users WHERE handle IS NOT NULL AND banned=0"):
        text = " ".join([u["handle"], u["display_name"] or "", u["bio"] or ""] +
                        [f"{b.get('title', '')} {b.get('text', '')} {b.get('url', '')}"
                         for b in store.loads(u["blocks"], [])] +
                        [r["url"] for r in con.execute("SELECT url FROM links WHERE user_id=?", (u["id"],))]).lower()
        reasons = [w for w in PHISHING if re.search(rf"\b{re.escape(w)}\b", text)]
        reasons += [s.rstrip("/") for s in SHORTENERS if s in text]
        if re.search(r"\b(famapp|google|instagram|paytm|official) ?(support|team|help)", text):
            reasons.append("poses as support staff")
        score = len(reasons) + spam_score(text, con) // 3
        if reasons:
            results.append((score, u, ", ".join(reasons)))
    results.sort(key=lambda r: -r[0])
    if request.method == "POST":
        added = 0
        for _, u, why in results:
            if not con.execute("SELECT 1 FROM flags WHERE kind='scanner' AND user_id=? AND resolved=0", (u["id"],)).fetchone():
                store.flag(con, "scanner", "medium", u["id"], why)
                added += 1
        audit("scanner", f"{added} flags")
        flash(f"{added} new flag(s) added.")
        return redirect(url_for("admin.scanner"))
    return render_template("admin/scanner.html", results=results[:200])


@bp.post("/bulk")
def bulk():
    con = store.db()
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()][:200]
    action = request.form.get("action")
    sql = {"ban": "UPDATE users SET banned=1, ban_reason='bulk action' WHERE id=?",
           "unban": "UPDATE users SET banned=0, ban_reason=NULL WHERE id=?",
           "hide": "UPDATE users SET hidden=1 WHERE id=?", "unhide": "UPDATE users SET hidden=0 WHERE id=?",
           "verify": "UPDATE users SET verified=1, verify_invite=0 WHERE id=?"}.get(action) or abort(400)
    ids = [i for i in ids if i != g.user["id"]]
    con.executemany(sql, [(i,) for i in ids])
    audit("bulk_" + action, ",".join(map(str, ids)))
    flash(f"{action}: {len(ids)} user(s).")
    return redirect(url_for("admin.users"))


EXPORTS = {
    "users": "SELECT id,email,handle,plan,plan_expires,banned,verified,signup_ip,created_at,last_login FROM users",
    "orders": "SELECT id,user_id,plan,amount_paise,status,utr,coupon,note,created_at,paid_at FROM orders",
    "activity": "SELECT * FROM events ORDER BY id DESC LIMIT 20000",
}


def safe_cell(value):
    """Stops a spreadsheet from running a cell that a user typed as a formula."""
    return "'" + value if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


@bp.post("/export/<name>")
def export(name):
    sql = EXPORTS.get(name) or abort(404)
    cur = store.db().execute(sql)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([c[0] for c in cur.description])
    writer.writerows([safe_cell(v) for v in row] for row in cur)
    audit("export", name)
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={name}.csv"})


@bp.get("/backups")
def backups():
    return render_template("admin/backups.html", rows=backup.listing(data_dir()), state=backup.STATE,
                           telegram=bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID")))


def data_dir():
    return current_app.config["DATA_DIR"]


def run_restore(path):
    try:
        manifest, safety = backup.restore(data_dir(), path)
    except ValueError as exc:
        flash(str(exc))
        return redirect(url_for("admin.backups"))
    session.clear()
    flash(f"Restored {manifest['counts']['users']} users and {manifest['counts']['orders']} orders. "
          f"The data from before is saved as {safety}. Please sign in again.")
    return redirect(url_for("auth.login"))


@bp.post("/backups/create")
def backup_create():
    name = backup.create(data_dir())
    audit("backup", name)
    if backup.send_to_telegram(data_dir(), name):
        flash("Backup made and sent to Telegram.")
    else:
        flash("Backup made. Download it to keep a copy off the server.")
    return redirect(url_for("admin.backups"))


@bp.post("/backups/upload")
def backup_upload():
    file = request.files.get("file")
    if request.form.get("confirm") != "RESTORE" or not file:
        flash("Choose a file and type RESTORE to confirm.")
        return redirect(url_for("admin.backups"))
    path = os.path.join(backup.folder(data_dir()), backup.new_name("uploaded"))
    file.save(path)
    response = run_restore(path)
    os.remove(path)
    return response


@bp.post("/backups/<name>")
def backup_action(name):
    path = os.path.join(backup.folder(data_dir()), name)
    if not backup.NAME.match(name) or not os.path.isfile(path):
        abort(404)
    action = request.form.get("action")
    audit("backup_" + str(action), name)
    if action == "download":
        return send_file(path, as_attachment=True, download_name=name)
    if action == "delete":
        os.remove(path)
    elif action == "telegram":
        backup.send_to_telegram(data_dir(), name)
        flash(backup.STATE["telegram"])
    elif action == "restore":
        if request.form.get("confirm") != "RESTORE":
            flash("Type RESTORE in the box next to the button to confirm.")
        else:
            return run_restore(path)
    else:
        abort(400)
    return redirect(url_for("admin.backups"))


@bp.route("/verification", methods=["GET", "POST"])
def verification():
    con = store.db()
    if request.method == "POST":
        who = request.form.get("who", "").strip().lower().lstrip("@")
        action = request.form.get("action")
        user = con.execute("SELECT * FROM users WHERE email=? OR handle=? OR id=?",
                           (who, who, request.form.get("id", -1, type=int))).fetchone()
        sql = {"invite": "UPDATE users SET verify_invite=1 WHERE id=? AND verified=0",
               "grant": "UPDATE users SET verified=1, verify_invite=0 WHERE id=?",
               "revoke": "UPDATE users SET verified=0, verify_invite=0 WHERE id=?"}.get(action) or abort(400)
        if not user:
            flash("No user with that email or username.")
        else:
            con.execute(sql, (user["id"],))
            audit("verify_" + action, user["email"], user["id"])
            flash(f"{action.title()} done for {user['email']}.")
        return redirect(url_for("admin.verification"))
    return render_template("admin/verification.html",
                           verified=table("SELECT * FROM users WHERE verified=1 ORDER BY id DESC"),
                           invited=table("SELECT * FROM users WHERE verify_invite=1 ORDER BY id DESC"))
