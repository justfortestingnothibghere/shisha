"""Admin panel. Only accounts listed in ADMIN_EMAILS can reach it."""
from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from . import billing, client_ip, mail
from . import db as store
from .site import delete_upload, remove_user, today

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.before_request
def guard():
    if not g.get("admin"):
        abort(404)


def audit(action, detail="", user_id=None):
    store.log(store.db(), user_id or g.user["id"], "admin:" + action, f"by {g.user['email']} {detail}", client_ip())


def table(sql, args=()):
    return store.db().execute(sql, args).fetchall()


def one(sql, args=()):
    return store.db().execute(sql, args).fetchone()[0]


@bp.get("/")
def overview():
    t = store.now()
    cards = [
        ("Users", one("SELECT COUNT(*) FROM users")),
        ("New today", one("SELECT COUNT(*) FROM users WHERE created_at>?", (t - 86400,))),
        ("Paying now", one("SELECT COUNT(*) FROM users WHERE plan!='free' AND plan_expires>?", (t,))),
        ("Revenue 30 days", f"₹{one('SELECT COALESCE(SUM(amount_paise),0) FROM orders WHERE status=? AND paid_at>?', ('paid', t - 2592000)) / 100:,.2f}"),
        ("Revenue total", f"₹{one('SELECT COALESCE(SUM(amount_paise),0) FROM orders WHERE status=?', ('paid',)) / 100:,.2f}"),
        ("Orders to review", one("SELECT COUNT(*) FROM orders WHERE status='review'")),
        ("Open fraud flags", one("SELECT COUNT(*) FROM flags WHERE resolved=0")),
        ("Open reports", one("SELECT COUNT(*) FROM reports WHERE resolved=0")),
        ("Payout requests", one("SELECT COUNT(*) FROM payouts WHERE status='requested'")),
        ("Views today", one("SELECT COALESCE(SUM(n),0) FROM stats WHERE day=? AND kind='view'", (today(),))),
    ]
    signups = []
    for i in range(13, -1, -1):
        start = t - (i + 1) * 86400
        signups.append((today(i)[5:], one("SELECT COUNT(*) FROM users WHERE created_at>? AND created_at<=?",
                                          (start, start + 86400))))
    return render_template("admin/overview.html", cards=cards, signups=signups,
                           peak=max([n for _, n in signups] + [1]), mail=mail.STATE,
                           events=table("SELECT e.*, u.email FROM events e LEFT JOIN users u ON u.id=e.user_id ORDER BY e.id DESC LIMIT 15"))


@bp.get("/users")
def users():
    q = request.args.get("q", "").strip()
    like = f"%{q}%"
    rows = table("SELECT * FROM users WHERE email LIKE ? OR IFNULL(handle,'') LIKE ? OR IFNULL(signup_ip,'') LIKE ? "
                 "ORDER BY id DESC LIMIT 200", (like, like, like))
    return render_template("admin/users.html", rows=rows, q=q, plan_of=billing.effective_plan)


@bp.get("/users/<int:uid>")
def user(uid):
    u = store.db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() or abort(404)
    return render_template(
        "admin/user.html", u=u, plan=billing.effective_plan(u), balance=billing.balance(store.db(), uid),
        orders=table("SELECT * FROM orders WHERE user_id=? ORDER BY id DESC", (uid,)),
        flags=table("SELECT * FROM flags WHERE user_id=? ORDER BY id DESC", (uid,)),
        events=table("SELECT * FROM events WHERE user_id=? ORDER BY id DESC LIMIT 60", (uid,)),
        related=table("SELECT id,email FROM users WHERE signup_ip=? AND id!=? LIMIT 20", (u["signup_ip"], uid)),
        blocks=store.loads(u["blocks"], []))


@bp.post("/users/<int:uid>")
def user_action(uid):
    con = store.db()
    u = con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() or abort(404)
    action = request.form.get("action")
    if action == "ban":
        con.execute("UPDATE users SET banned=1, ban_reason=? WHERE id=?", (request.form.get("reason", "")[:200], uid))
    elif action == "unban":
        con.execute("UPDATE users SET banned=0, ban_reason=NULL WHERE id=?", (uid,))
    elif action in ("verify", "unverify"):
        con.execute("UPDATE users SET verified=?, verify_invite=0 WHERE id=?", (int(action == "verify"), uid))
    elif action in ("hide", "unhide"):
        con.execute("UPDATE users SET hidden=? WHERE id=?", (int(action == "hide"), uid))
    elif action == "plan":
        plan = request.form.get("plan")
        days = max(1, min(3650, request.form.get("days", 30, type=int)))
        if plan not in billing.PLAN_RANK:
            abort(400)
        code = u["ref_code"] or (billing.ref_code() if plan == "partner" else None)
        con.execute("UPDATE users SET plan=?, plan_expires=?, ref_code=? WHERE id=?",
                    (plan, 0 if plan == "free" else store.now() + days * 86400, code, uid))
    elif action == "reset_profile":
        con.execute("UPDATE users SET bio='', blocks='[]', theme='{}', avatar=NULL WHERE id=?", (uid,))
    elif action == "block_ip" and u["last_ip"]:
        if u["last_ip"] == client_ip():
            flash("That is your own IP; not blocked.")
        else:
            con.execute("INSERT OR IGNORE INTO blocklist(kind,value,created_at) VALUES('ip',?,?)",
                        (u["last_ip"], store.now()))
    elif action == "delete":
        remove_user(uid)
        audit("delete_user", f"#{uid} {u['email']}")
        return redirect(url_for("admin.users"))
    else:
        abort(400)
    audit(action, f"user #{uid} {request.form.get('plan', '')}", uid)
    flash("Done.")
    return redirect(url_for("admin.user", uid=uid))


@bp.get("/orders")
def orders():
    status = request.args.get("status", "")
    sql = "SELECT o.*, u.email FROM orders o LEFT JOIN users u ON u.id=o.user_id"
    rows = table(sql + (" WHERE o.status=?" if status else "") + " ORDER BY o.id DESC LIMIT 200",
                 (status,) if status else ())
    return render_template("admin/orders.html", rows=rows, status=status)


@bp.post("/orders/<int:oid>")
def order_action(oid):
    con = store.db()
    action = request.form.get("action")
    if action == "approve":
        try:
            ok = billing.activate(con, oid, note=f"manual: {g.user['email']}")
            flash("Plan activated." if ok else "Order already paid or user missing.")
        except Exception:
            current_app.logger.exception("approve failed")
            flash("Could not approve: this UTR may already be used on a paid order.")
    elif action == "reject":
        con.execute("UPDATE orders SET status='rejected', note=? WHERE id=? AND status!='paid'",
                    (f"by {g.user['email']}", oid))
    else:
        abort(400)
    audit(action + "_order", f"#{oid}")
    return redirect(url_for("admin.orders"))


@bp.route("/emails", methods=["GET", "POST"])
def emails():
    result = None
    sample = ""
    if request.method == "POST":
        if request.form.get("action") == "poll":
            n = mail.poll(current_app.config["DB_PATH"])
            flash(mail.STATE["last_error"] or f"Checked inbox, {n} new mail(s).")
            return redirect(url_for("admin.emails"))
        sample = request.form.get("sample", "")[:5000]
        result = mail.parse("", sample, g.s)  # dry run: nothing is stored or activated
    return render_template("admin/emails.html", rows=table("SELECT * FROM emails ORDER BY id DESC LIMIT 200"),
                           mail=mail.STATE, result=result, sample=sample)


QUEUES = {
    "flags": "SELECT f.*, u.email FROM flags f LEFT JOIN users u ON u.id=f.user_id ORDER BY f.resolved, f.id DESC LIMIT 200",
    "reports": "SELECT r.*, u.email, u.handle FROM reports r LEFT JOIN users u ON u.id=r.user_id ORDER BY r.resolved, r.id DESC LIMIT 200",
}


@bp.route("/<any(flags, reports):kind>", methods=["GET", "POST"])
def queue(kind):
    if request.method == "POST":
        store.db().execute(f"UPDATE {kind} SET resolved=1 WHERE id=?", (request.form.get("id", type=int),))
        audit("resolve_" + kind, request.form.get("id", ""))
        return redirect(url_for("admin.queue", kind=kind))
    return render_template("admin/queue.html", kind=kind, rows=table(QUEUES[kind]))


@bp.route("/partners", methods=["GET", "POST"])
def partners():
    con = store.db()
    if request.method == "POST":
        rid = request.form.get("id", type=int)
        action = request.form.get("action")
        if action in ("paid", "rejected"):
            con.execute("UPDATE payouts SET status=? WHERE id=? AND status='requested'", (action, rid))
        elif action in ("release", "void"):
            con.execute("UPDATE commissions SET status=? WHERE id=? AND status='held'",
                        ("available" if action == "release" else "void", rid))
        audit("partner_" + str(action), f"#{rid}")
        return redirect(url_for("admin.partners"))
    return render_template(
        "admin/partners.html",
        payouts=table("SELECT p.*, u.email FROM payouts p LEFT JOIN users u ON u.id=p.partner_id ORDER BY p.id DESC LIMIT 100"),
        held=table("SELECT c.*, u.email FROM commissions c LEFT JOIN users u ON u.id=c.partner_id WHERE c.status='held'"),
        partners=table("SELECT u.id,u.email,u.ref_code,(SELECT COUNT(*) FROM users r WHERE r.referred_by=u.id) signups,"
                       "(SELECT COALESCE(SUM(amount_paise),0) FROM commissions c WHERE c.partner_id=u.id AND c.status='available') earned "
                       "FROM users u WHERE u.ref_code IS NOT NULL ORDER BY earned DESC LIMIT 100"))


NUMERIC = {"price_pro": (1, 100000), "price_partner": (1, 100000), "commission_pct": (0, 90),
           "referral_discount_pct": (0, 90), "min_payout": (1, 100000), "free_block_limit": (1, 200),
           "order_minutes": (5, 1440), "backup_hours": (1, 720), "backup_keep": (1, 60)}
TOGGLES = ("maintenance", "signups_open", "auto_approve", "require_dkim", "auto_backup", "small_caps", "type_background")
SELECTS = {"ui_font": ("holy-winter", "inter"), "headline_font": ("urban-jungle", "holy-winter", "inter")}


@bp.route("/settings", methods=["GET", "POST"])
def settings():
    con = store.db()
    if request.method == "POST":
        changed = []
        for key in store.DEFAULTS:
            value = ("1" if request.form.get(key) else "0") if key in TOGGLES else request.form.get(key, "").strip()[:300]
            if key in SELECTS and value not in SELECTS[key]:
                continue
            if key in NUMERIC:
                low, high = NUMERIC[key]
                if not value.isdigit() or not low <= int(value) <= high:
                    flash(f"{key}: enter a whole number from {low} to {high}.")
                    continue
            if value != g.s[key]:
                con.execute("UPDATE settings SET value=? WHERE key=?", (value, key))
                changed.append(f"{key}={value}")
        audit("settings", "; ".join(changed))
        flash("Settings saved.")
        return redirect(url_for("admin.settings"))
    return render_template("admin/settings.html", toggles=TOGGLES, selects=SELECTS, keys=list(store.DEFAULTS))


@bp.route("/blocklist", methods=["GET", "POST"])
def blocklist():
    con = store.db()
    if request.method == "POST":
        if request.form.get("remove"):
            con.execute("DELETE FROM blocklist WHERE id=?", (request.form.get("remove", type=int),))
        else:
            kind, value = request.form.get("kind"), request.form.get("value", "").strip().lower()
            if kind in ("ip", "word") and len(value) >= 3 and value != client_ip():
                con.execute("INSERT OR IGNORE INTO blocklist(kind,value,created_at) VALUES(?,?,?)",
                            (kind, value, store.now()))
        audit("blocklist", request.form.get("value", ""))
        return redirect(url_for("admin.blocklist"))
    return render_template("admin/blocklist.html", rows=table("SELECT * FROM blocklist ORDER BY id DESC"))


@bp.route("/media", methods=["GET", "POST"])
def media():
    con = store.db()
    if request.method == "POST":
        row = con.execute("SELECT * FROM media WHERE id=?", (request.form.get("delete", type=int),)).fetchone() or abort(404)
        con.execute("DELETE FROM media WHERE id=?", (row["id"],))
        delete_upload(row["name"])
        audit("delete_image", row["name"], row["user_id"])
        return redirect(url_for("admin.media"))
    return render_template("admin/media.html", rows=table(
        "SELECT m.*, u.email FROM media m LEFT JOIN users u ON u.id=m.user_id ORDER BY m.id DESC LIMIT 120"))


@bp.get("/activity")
def activity():
    q = f"%{request.args.get('q', '')}%"
    return render_template("admin/activity.html", q=request.args.get("q", ""), rows=table(
        "SELECT e.*, u.email FROM events e LEFT JOIN users u ON u.id=e.user_id "
        "WHERE e.action LIKE ? OR e.ip LIKE ? OR IFNULL(u.email,'') LIKE ? OR e.detail LIKE ? "
        "ORDER BY e.id DESC LIMIT 300", (q, q, q, q)))
