"""Google and GitHub sign-in (OAuth 2.0 authorization code flow)."""
import os
import re
import secrets
from urllib.parse import urlencode

import requests
from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for

from . import billing, client_ip, limited
from . import db as store
from .profile import no_ticks


def local_path(value):
    """Only paths on this site, so sign-in cannot be used to send people elsewhere."""
    return value if value and re.fullmatch(r"/[A-Za-z0-9_.\-/]{0,100}", value) and "//" not in value else ""

bp = Blueprint("auth", __name__)

PROVIDERS = {
    "google": {"authorize": "https://accounts.google.com/o/oauth2/v2/auth",
               "token": "https://oauth2.googleapis.com/token", "scope": "openid email profile"},
    "github": {"authorize": "https://github.com/login/oauth/authorize",
               "token": "https://github.com/login/oauth/access_token", "scope": "read:user user:email"},
}


def credentials(provider):
    key = provider.upper()
    return os.environ.get(f"{key}_CLIENT_ID"), os.environ.get(f"{key}_CLIENT_SECRET")


def redirect_uri(provider):
    base = current_app.config["BASE_URL"]
    if base:
        return f"{base}/auth/{provider}/callback"
    return url_for("auth.callback", provider=provider, _external=True)


@bp.get("/login")
def login():
    after = local_path(request.args.get("next", ""))
    if g.user:
        return redirect(after or url_for("site.dashboard"))
    if after:
        session["next"] = after
    return render_template("login.html", ready={p: all(credentials(p)) for p in PROVIDERS})


@bp.get("/auth/<provider>")
def start(provider):
    cfg = PROVIDERS.get(provider) or abort(404)
    client_id, secret = credentials(provider)
    if not (client_id and secret):
        flash(f"{provider.title()} sign-in is not configured yet.")
        return redirect(url_for("auth.login"))
    session["oauth_state"] = secrets.token_urlsafe(24)
    return redirect(cfg["authorize"] + "?" + urlencode({
        "client_id": client_id, "redirect_uri": redirect_uri(provider), "response_type": "code",
        "scope": cfg["scope"], "state": session["oauth_state"]}))


def fetch_identity(provider, code):
    """Return (provider user id, verified email, name)."""
    client_id, secret = credentials(provider)
    token = requests.post(PROVIDERS[provider]["token"], timeout=15, headers={"Accept": "application/json"}, data={
        "client_id": client_id, "client_secret": secret, "code": code,
        "grant_type": "authorization_code", "redirect_uri": redirect_uri(provider)}).json()
    headers = {"Authorization": f"Bearer {token['access_token']}", "Accept": "application/json"}
    if provider == "google":
        info = requests.get("https://openidconnect.googleapis.com/v1/userinfo", headers=headers, timeout=15).json()
        if not info.get("email_verified"):
            raise ValueError("unverified email")
        return str(info["sub"]), info["email"].lower(), info.get("name", "")
    info = requests.get("https://api.github.com/user", headers=headers, timeout=15).json()
    emails = requests.get("https://api.github.com/user/emails", headers=headers, timeout=15).json()
    primary = next(e["email"] for e in emails if e["primary"] and e["verified"])
    return str(info["id"]), primary.lower(), info.get("name") or info.get("login", "")


def sign_in(provider, pid, email, name):
    """Find, link or create the account, then start a fresh session."""
    con = store.db()
    column = {"google": "google_id", "github": "github_id"}[provider]
    ip = client_ip()
    user = (con.execute(f"SELECT * FROM users WHERE {column}=?", (pid,)).fetchone()
            or con.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone())
    if user:
        if user["banned"]:
            flash("This account is suspended. Contact support.")
            return redirect(url_for("auth.login"))
        uid = user["id"]
        con.execute(f"UPDATE users SET {column}=COALESCE({column},?), last_login=?, last_ip=? WHERE id=?",
                    (pid, store.now(), ip, uid))
    else:
        if g.s["signups_open"] != "1":
            flash("New sign-ups are closed right now.")
            return redirect(url_for("auth.login"))
        ref = session.get("ref")
        partner = con.execute("SELECT * FROM users WHERE ref_code=?", (ref,)).fetchone() if ref else None
        if partner and billing.effective_plan(partner) != "partner":
            partner = None
        uid = con.execute(
            f"INSERT INTO users(email,name,display_name,{column},referred_by,signup_ip,last_ip,created_at,last_login) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (email, name[:80], no_ticks(name)[:60], pid, partner["id"] if partner else None, ip, ip,
             store.now(), store.now())).lastrowid
        same = con.execute("SELECT COUNT(*) FROM users WHERE signup_ip=? AND created_at>?",
                           (ip, store.now() - 86400)).fetchone()[0]
        if same >= 4:
            store.flag(con, "multi_account", "medium", uid, f"{same} sign-ups from {ip} in 24 hours")
    store.log(con, uid, "login", provider, ip, request.headers.get("User-Agent", ""))
    after = local_path(session.get("next", ""))
    session.clear()
    session["uid"] = uid
    session["epoch"] = g.s.get("epoch", "")
    session.permanent = True
    return redirect(after or url_for("site.dashboard"))


@bp.get("/auth/<provider>/callback")
def callback(provider):
    if provider not in PROVIDERS:
        abort(404)
    if limited(("oauth", client_ip()), 20, 300):
        abort(429)
    expected = session.pop("oauth_state", None)
    if not expected or request.args.get("state") != expected or not request.args.get("code"):
        flash("Sign-in was cancelled or expired. Try again.")
        return redirect(url_for("auth.login"))
    try:
        pid, email, name = fetch_identity(provider, request.args["code"])
    except Exception:
        current_app.logger.exception("oauth failed")
        flash("Could not sign you in. Make sure your email is verified with the provider.")
        return redirect(url_for("auth.login"))
    return sign_in(provider, pid, email, name)


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("site.home"))
