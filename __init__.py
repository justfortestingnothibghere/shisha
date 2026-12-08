import os
import re
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from flask import Flask, abort, g, render_template, request, session
from markupsafe import Markup, escape
from werkzeug.middleware.proxy_fix import ProxyFix

from . import billing
from . import db as store

IST = timezone(timedelta(hours=5, minutes=30))
_hits = defaultdict(deque)
REQUESTS = deque(maxlen=300)  # live monitor, kept in memory only
STARTED = time.time()


def client_ip():
    # Railway's edge sets X-Real-IP; ProxyFix covers other single-proxy hosts.
    return request.headers.get("X-Real-IP") or request.remote_addr or ""


def limited(key, count, seconds):
    t = time.time()
    q = _hits[key]
    while q and q[0] < t - seconds:
        q.popleft()
    if len(q) >= count:
        return True
    q.append(t)
    if len(_hits) > 20000:
        _hits.clear()
    return False


def is_admin(user):
    admins = {e.strip().lower() for e in
              os.environ.get("ADMIN_EMAILS", "armanhacker900@gmail.com").split(",") if e.strip()}
    return bool(user) and user["email"].lower() in admins


def secret_key(data_dir):
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    path = os.path.join(data_dir, "secret.key")
    if not os.path.exists(path):
        with open(path, "w") as fh:
            fh.write(secrets.token_hex(32))
    with open(path) as fh:
        return fh.read().strip()


TECHNICAL = re.compile(r"(\S*(?:@|://|\.zip|/)\S*?)(?=[.,]?(?:\s|$))")


def keep_raw(message):
    """Marks emails, links and file names inside a notification so small caps leaves them alone."""
    parts = TECHNICAL.split(str(message))
    return Markup("").join(Markup('<span class="raw">%s</span>') % p if i % 2 else escape(p)
                           for i, p in enumerate(parts))


def create_app(data_dir=None):
    data_dir = os.path.abspath(
        data_dir or os.environ.get("DATA_DIR") or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or "data")
    os.makedirs(os.path.join(data_dir, "uploads"), exist_ok=True)
    app = Flask(__name__)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    domain = os.environ.get("RAILWAY_PUBLIC_DOMAIN")
    base = os.environ.get("BASE_URL") or (f"https://{domain}" if domain else "")
    app.config.update(
        DATA_DIR=data_dir, DB_PATH=os.path.join(data_dir, "app.db"), BASE_URL=base.rstrip("/"),
        SECRET_KEY=secret_key(data_dir), MAX_CONTENT_LENGTH=6 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=base.startswith("https://"), PERMANENT_SESSION_LIFETIME=timedelta(days=30))
    store.init(app.config["DB_PATH"])
    app.teardown_appcontext(store.close)

    @app.before_request
    def load_request():
        if request.endpoint in ("static", "site.healthz"):
            return
        from .backup import RESTORING
        if RESTORING.is_set():
            return "Restoring data. Reload in a minute.", 503
        con = store.db()
        g.s = store.settings(con)
        ip = client_ip()
        if con.execute("SELECT 1 FROM blocklist WHERE kind='ip' AND value=?", (ip,)).fetchone():
            abort(403)
        g.user = None
        if session.get("uid"):
            g.user = con.execute("SELECT * FROM users WHERE id=?", (session["uid"],)).fetchone()
            if not g.user or g.user["banned"] or session.get("epoch", "") != g.s.get("epoch", ""):
                session.clear()
                g.user = None
        g.plan = billing.effective_plan(g.user) if g.user else "free"
        g.admin = is_admin(g.user)
        g.unread = {}
        if g.user:
            t = store.now()
            if (g.user["last_seen"] or 0) < t - 60:
                con.execute("UPDATE users SET last_seen=? WHERE id=?", (t, g.user["id"]))
            g.unread = {
                "alerts": con.execute("SELECT COUNT(*) FROM notices WHERE user_id=? AND seen=0",
                                      (g.user["id"],)).fetchone()[0],
                "inbox": con.execute("SELECT COUNT(*) FROM messages WHERE user_id=? AND seen=0 AND spam=0",
                                     (g.user["id"],)).fetchone()[0],
                "news": con.execute("SELECT COUNT(*) FROM news WHERE id>? AND audience IN('all',?)",
                                    (g.user["news_seen"], g.plan)).fetchone()[0]}
        if g.admin and request.endpoint == "admin.backup_upload":
            request.max_content_length = 1024 * 1024 * 1024  # backups are bigger than photos
        if request.method == "POST":
            sent = request.headers.get("X-CSRF") or request.form.get("csrf", "")
            if not secrets.compare_digest(sent.encode(), session.get("csrf", "-").encode()):
                abort(400, "Session expired. Reload the page and try again.")
            if limited(("post", ip), 120, 60):
                abort(429)
        if (g.s["maintenance"] == "1" and not g.admin
                and request.endpoint not in ("auth.login", "auth.start", "auth.callback", "site.upload_file")):
            return render_template("message.html", title="Back soon",
                                   text="We are doing maintenance. Please check again shortly."), 503

    def csrf_token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(24)
        return session["csrf"]

    app.jinja_env.globals["csrf_token"] = csrf_token
    app.jinja_env.filters["keep_raw"] = keep_raw
    app.jinja_env.globals["perks"] = billing.PERKS
    app.jinja_env.filters["plan_name"] = lambda p: billing.PLAN_NAMES.get(p, p)
    app.jinja_env.filters["rupees"] = lambda p: f"₹{(p or 0) / 100:,.2f}"
    app.jinja_env.filters["when"] = lambda t: datetime.fromtimestamp(t, IST).strftime("%d %b %Y, %I:%M %p") if t else "—"
    app.jinja_env.filters["day"] = lambda t: datetime.fromtimestamp(t, IST).strftime("%d %b %Y") if t else "—"

    @app.after_request
    def headers(resp):
        if request.endpoint not in ("static", "site.healthz", "admin.live"):
            REQUESTS.appendleft((int(time.time()), request.method, request.path[:120], resp.status_code,
                                 client_ip(), session.get("uid")))
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Content-Security-Policy", (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; img-src 'self' data: https:; "
            "frame-src 'self' https://www.youtube-nocookie.com https://open.spotify.com; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'self'"))
        if app.config["SESSION_COOKIE_SECURE"]:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return resp

    for code, text in ((400, "That request could not be accepted."), (403, "You do not have access to this."),
                       (404, "There is nothing at this address."), (413, "That file is too large (max 6 MB)."),
                       (429, "Too many requests. Wait a minute and retry.")):
        app.register_error_handler(code, lambda e, c=code, t=text: (
            render_template("message.html", title=str(c), text=getattr(e, "description", t) if c == 400 else t), c))

    from . import admin, admin_tools, auth, community, extras, site, social  # admin_tools adds routes to admin.bp
    app.register_blueprint(social.bp)
    app.jinja_env.globals["REACTIONS"] = social.REACTIONS
    app.register_blueprint(community.bp)
    app.register_blueprint(extras.bp)
    app.register_blueprint(auth.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(site.bp)
    return app
