"""SQLite storage. One file on a Railway volume is enough for this app."""
import json
import os
import sqlite3
import time

from flask import g, current_app

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT, handle TEXT UNIQUE,
  google_id TEXT UNIQUE, github_id TEXT UNIQUE,
  plan TEXT NOT NULL DEFAULT 'free', plan_expires INTEGER NOT NULL DEFAULT 0,
  banned INTEGER NOT NULL DEFAULT 0, ban_reason TEXT, verified INTEGER NOT NULL DEFAULT 0,
  hidden INTEGER NOT NULL DEFAULT 0,
  display_name TEXT, bio TEXT, category TEXT, avatar TEXT,
  theme TEXT NOT NULL DEFAULT '{}', blocks TEXT NOT NULL DEFAULT '[]',
  discoverable INTEGER NOT NULL DEFAULT 1,
  ref_code TEXT UNIQUE, referred_by INTEGER, partner_title TEXT, partner_message TEXT,
  signup_ip TEXT, last_ip TEXT, created_at INTEGER NOT NULL, last_login INTEGER);
CREATE TABLE IF NOT EXISTS orders(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, plan TEXT NOT NULL,
  amount_paise INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
  utr TEXT, email_id INTEGER, note TEXT, ip TEXT,
  created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, paid_at INTEGER);
CREATE UNIQUE INDEX IF NOT EXISTS paid_utr ON orders(utr) WHERE status='paid' AND utr IS NOT NULL;
CREATE TABLE IF NOT EXISTS emails(
  id INTEGER PRIMARY KEY, message_id TEXT UNIQUE NOT NULL, sender TEXT, subject TEXT,
  received_at INTEGER, amount_paise INTEGER, utr TEXT, verdict TEXT, reason TEXT,
  order_id INTEGER, snippet TEXT, created_at INTEGER);
CREATE TABLE IF NOT EXISTS commissions(
  id INTEGER PRIMARY KEY, partner_id INTEGER, user_id INTEGER, order_id INTEGER UNIQUE,
  amount_paise INTEGER, status TEXT NOT NULL DEFAULT 'available', created_at INTEGER);
CREATE TABLE IF NOT EXISTS payouts(
  id INTEGER PRIMARY KEY, partner_id INTEGER, amount_paise INTEGER, upi TEXT,
  status TEXT NOT NULL DEFAULT 'requested', note TEXT, created_at INTEGER);
CREATE TABLE IF NOT EXISTS flags(
  id INTEGER PRIMARY KEY, kind TEXT, severity TEXT, user_id INTEGER, detail TEXT,
  resolved INTEGER NOT NULL DEFAULT 0, created_at INTEGER);
CREATE TABLE IF NOT EXISTS reports(
  id INTEGER PRIMARY KEY, user_id INTEGER, reason TEXT, ip TEXT,
  resolved INTEGER NOT NULL DEFAULT 0, created_at INTEGER);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, user_id INTEGER, action TEXT, detail TEXT, ip TEXT, ua TEXT, created_at INTEGER);
CREATE TABLE IF NOT EXISTS stats(
  user_id INTEGER, day TEXT, kind TEXT, ref TEXT NOT NULL DEFAULT '', n INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(user_id, day, kind, ref));
CREATE TABLE IF NOT EXISTS blocklist(
  id INTEGER PRIMARY KEY, kind TEXT, value TEXT, created_at INTEGER, UNIQUE(kind, value));
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, user_id INTEGER, name TEXT, contact TEXT, body TEXT, ip TEXT,
  spam INTEGER NOT NULL DEFAULT 0, seen INTEGER NOT NULL DEFAULT 0, created_at INTEGER);
CREATE TABLE IF NOT EXISTS tickets(
  id INTEGER PRIMARY KEY, user_id INTEGER, subject TEXT, status TEXT NOT NULL DEFAULT 'open',
  created_at INTEGER, updated_at INTEGER);
CREATE TABLE IF NOT EXISTS replies(
  id INTEGER PRIMARY KEY, ticket_id INTEGER, from_admin INTEGER, body TEXT, created_at INTEGER);
CREATE TABLE IF NOT EXISTS coupons(
  code TEXT PRIMARY KEY, percent INTEGER, max_uses INTEGER, expires_at INTEGER,
  active INTEGER NOT NULL DEFAULT 1, created_at INTEGER);
CREATE TABLE IF NOT EXISTS follows(
  follower_id INTEGER, user_id INTEGER, created_at INTEGER, PRIMARY KEY(follower_id, user_id));
CREATE TABLE IF NOT EXISTS reactions(
  user_id INTEGER, kind TEXT, voter TEXT, day TEXT, PRIMARY KEY(user_id, kind, voter, day));
CREATE TABLE IF NOT EXISTS votes(
  user_id INTEGER, block_id TEXT, voter TEXT, choice INTEGER, PRIMARY KEY(user_id, block_id, voter));
CREATE TABLE IF NOT EXISTS subscribers(
  id INTEGER PRIMARY KEY, user_id INTEGER, email TEXT, created_at INTEGER, UNIQUE(user_id, email));
CREATE TABLE IF NOT EXISTS questions(
  id INTEGER PRIMARY KEY, user_id INTEGER, body TEXT, answer TEXT, spam INTEGER NOT NULL DEFAULT 0,
  ip TEXT, created_at INTEGER, answered_at INTEGER);
CREATE TABLE IF NOT EXISTS guestbook(
  id INTEGER PRIMARY KEY, user_id INTEGER, author_id INTEGER, body TEXT, spam INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER);
CREATE TABLE IF NOT EXISTS links(
  code TEXT PRIMARY KEY, user_id INTEGER, url TEXT, title TEXT, clicks INTEGER NOT NULL DEFAULT 0,
  disabled INTEGER NOT NULL DEFAULT 0, created_at INTEGER);
CREATE TABLE IF NOT EXISTS notices(
  id INTEGER PRIMARY KEY, user_id INTEGER, text TEXT, url TEXT, seen INTEGER NOT NULL DEFAULT 0, created_at INTEGER);
CREATE TABLE IF NOT EXISTS blocked(
  user_id INTEGER, blocked_id INTEGER, label TEXT, created_at INTEGER, PRIMARY KEY(user_id, blocked_id));
CREATE TABLE IF NOT EXISTS media(
  id INTEGER PRIMARY KEY, user_id INTEGER, name TEXT UNIQUE, size INTEGER, created_at INTEGER);
CREATE TABLE IF NOT EXISTS themes(
  id INTEGER PRIMARY KEY, user_id INTEGER, name TEXT, theme TEXT, created_at INTEGER);
CREATE TABLE IF NOT EXISTS news(
  id INTEGER PRIMARY KEY, audience TEXT, title TEXT, body TEXT, created_at INTEGER);
"""

DEFAULTS = {
    "site_name": "Shisha",
    "announcement": "",
    "maintenance": "0",
    "signups_open": "1",
    "price_pro": "99",
    "price_partner": "249",
    "commission_pct": "20",
    "referral_discount_pct": "10",
    "min_payout": "100",
    "free_block_limit": "12",
    "upi_id": "",
    "upi_name": "",
    "order_minutes": "30",
    "auto_approve": "1",
    "famapp_sender": "no-reply@famapp.in",
    "require_dkim": "1",
    "amount_regex": "",
    "credit_words": "received,credited",
    "debit_words": "you paid,paid to,sent to,debited,you sent",
    "ui_font": "holy-winter",
    "headline_font": "urban-jungle",
    "small_caps": "1",
    "type_background": "1",
    "bg_words": "Create,Share,Glow,Connect,Shine,Shisha",
    "auto_backup": "1",
    "backup_hours": "24",
    "backup_keep": "7",
    "owner_email": "armanhacker900@gmail.com",
    "owner_instagram": "its_iarmxn_khxn",
    "owner_telegram": "MR_ARMAN_08",
}


def now():
    return int(time.time())


def connect(path):
    con = sqlite3.connect(path, timeout=15, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


def init(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = connect(path)
    con.executescript(SCHEMA)
    # columns added after the first release
    for table, column, kind in (("orders", "coupon", "TEXT"), ("users", "last_seen", "INTEGER"),
                                ("users", "news_seen", "INTEGER NOT NULL DEFAULT 0"),
                                ("users", "verify_invite", "INTEGER NOT NULL DEFAULT 0"),
                                ("users", "status", "TEXT"), ("messages", "sender_id", "INTEGER"),
                                ("messages", "reply", "TEXT"), ("questions", "asker_id", "INTEGER"), ("users", "status_until", "INTEGER NOT NULL DEFAULT 0")):
        if column not in [r[1] for r in con.execute(f"PRAGMA table_info({table})")]:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    for k, v in DEFAULTS.items():
        con.execute("INSERT OR IGNORE INTO settings VALUES(?,?)", (k, v))
    con.close()


def db():
    if "db" not in g:
        g.db = connect(current_app.config["DB_PATH"])
    return g.db


def close(_exc=None):
    con = g.pop("db", None)
    if con:
        con.close()


def settings(con):
    return {r["key"]: r["value"] for r in con.execute("SELECT * FROM settings")}


def flag(con, kind, severity, user_id, detail):
    con.execute("INSERT INTO flags(kind,severity,user_id,detail,created_at) VALUES(?,?,?,?,?)",
                (kind, severity, user_id, detail[:500], now()))


def log(con, user_id, action, detail="", ip="", ua=""):
    con.execute("INSERT INTO events(user_id,action,detail,ip,ua,created_at) VALUES(?,?,?,?,?,?)",
                (user_id, action, str(detail)[:500], ip, ua[:200], now()))


def loads(text, fallback):
    try:
        value = json.loads(text)
        return value if isinstance(value, type(fallback)) else fallback
    except (TypeError, ValueError):
        return fallback
