"""Reads FamApp payment emails from Gmail over IMAP and matches them to orders.

Trust rule: an email counts only if it comes from the configured sender AND Gmail
itself reports a passing DKIM signature for that sender's domain.
"""
import email
import html
import imaplib
import logging
import os
import re
import threading
import time
from datetime import timezone
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime

from . import billing
from . import db as store

STATE = {"last_run": 0, "last_error": "", "processed": 0}
_lock = threading.Lock()
log = logging.getLogger("shisha.mail")

MONEY = r"(?:₹|Rs\.?|INR)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)"


def body_text(msg):
    plain, rich = [], []
    for part in msg.walk():
        if part.get_content_maintype() != "text" or part.get_filename():
            continue
        raw = part.get_payload(decode=True) or b""
        text = raw.decode(part.get_content_charset() or "utf-8", "replace")
        (plain if part.get_content_subtype() == "plain" else rich).append(text)
    text = " ".join(plain)
    if not re.search(MONEY, text, re.I):
        stripped = re.sub(r"(?is)<(style|script).*?</\1>", " ", " ".join(rich))
        text += " " + html.unescape(re.sub(r"<[^>]+>", " ", stripped))
    return re.sub(r"\s+", " ", text).strip()


def dkim_ok(msg, sender):
    """Only the first Authentication-Results header is Gmail's; later ones can be forged."""
    headers = msg.get_all("Authentication-Results") or []
    if not headers:
        return False
    first = re.sub(r"\s+", " ", str(headers[0])).lower()
    if first.split(";")[0].strip() != "mx.google.com":
        return False
    domain = re.escape(sender.split("@")[-1].lower())
    return any(part.strip().startswith("dkim=pass") and
               re.search(rf"header\.(?:i=@|d=)(?:[a-z0-9-]+\.)*{domain}(?:\s|$)", part.strip())
               for part in first.split(";")[1:])


def parse(subject, text, s):
    """Return (amount_paise or None, reference or None, direction)."""
    blob = f"{subject} . {text}"
    low = blob.lower()
    words = lambda key: [w.strip().lower() for w in s[key].split(",") if w.strip()]
    if any(w in low for w in words("debit_words")):
        direction = "debit"
    elif any(w in low for w in words("credit_words")):
        direction = "credit"
    else:
        direction = "unknown"
    found = []
    if s["amount_regex"]:
        try:
            found = re.findall(s["amount_regex"], blob, re.I)
        except re.error:
            found = []
    if not found:
        credit = "|".join(re.escape(w) for w in words("credit_words")) or "received"
        found = (re.findall(rf"(?:{credit})\D{{0,40}}?{MONEY}", blob, re.I)
                 or re.findall(rf"{MONEY}\D{{0,40}}?(?:{credit})", blob, re.I))
    if not found:
        found = re.findall(MONEY, blob, re.I)
    amounts = set()
    for value in found:
        try:
            amounts.add(int(round(float(str(value).replace(",", "")) * 100)))
        except ValueError:
            pass
    amount = amounts.pop() if len(amounts) == 1 else None
    ref = (re.search(r"(?:UTR|UPI\s*Ref(?:erence)?|RRN)\D{0,25}?(\d{12})(?!\d)", blob, re.I)
           or re.search(r"(?:transaction|txn)\s*(?:id|ref(?:erence)?)\s*(?:no\.?|number)?\s*[:#-]?\s*([A-Z0-9]{10,30})",
                        blob, re.I))
    return amount, (ref.group(1).upper() if ref else None), direction


def process(con, raw):
    """Handle one RFC822 message. Returns the verdict string."""
    msg = email.message_from_bytes(raw)
    s = store.settings(con)
    message_id = (msg.get("Message-ID") or "").strip()
    sender = parseaddr(str(msg.get("From", "")))[1].lower()
    if not message_id or sender != s["famapp_sender"].lower():
        return "ignored"
    if con.execute("SELECT 1 FROM emails WHERE message_id=?", (message_id,)).fetchone():
        return "seen"
    subject = str(make_header(decode_header(msg.get("Subject", ""))))
    text = body_text(msg)
    try:
        sent = parsedate_to_datetime(msg["Date"])
        if sent.tzinfo is None:  # "-0000" means UTC, not the server's local time
            sent = sent.replace(tzinfo=timezone.utc)
        received = int(sent.timestamp())
    except (TypeError, ValueError):
        received = store.now()
    received = min(received, store.now())
    amount, ref, direction = parse(subject, text, s)
    cur = con.execute(
        "INSERT INTO emails(message_id,sender,subject,received_at,amount_paise,utr,verdict,reason,snippet,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        (message_id, sender, subject[:200], received, amount, ref, "new", "", text[:600], store.now()))
    email_id = cur.lastrowid

    def done(verdict, reason, order_id=None):
        con.execute("UPDATE emails SET verdict=?, reason=?, order_id=? WHERE id=?",
                    (verdict, reason, order_id, email_id))
        return verdict

    if s["require_dkim"] == "1" and not dkim_ok(msg, sender):
        store.flag(con, "spoofed_email", "high", None, f"DKIM check failed for mail #{email_id}: {subject}")
        return done("fraud", "DKIM signature missing or not from the sender domain")
    if direction != "credit":
        return done("ignored", f"Not a money-received mail ({direction})")
    if amount is None:
        return done("review", "Could not read one clear amount; adjust the amount regex")
    if ref and con.execute("SELECT 1 FROM emails WHERE utr=? AND id!=? AND verdict IN('matched','review','unmatched')",
                           (ref, email_id)).fetchone():
        return done("duplicate", "This transaction reference was already processed")
    if ref and con.execute("SELECT 1 FROM orders WHERE utr=? AND status='paid'", (ref,)).fetchone():
        return done("duplicate", "This transaction reference already paid an order")

    rows = con.execute(
        "SELECT * FROM orders WHERE amount_paise=? AND status IN('pending','review') "
        "AND created_at<=? AND expires_at>=?", (amount, received + 120, received - 1800)).fetchall()
    if not rows:
        return done("unmatched", "No open order has this exact amount in this time window")
    if len(rows) > 1:
        return done("review", "More than one order has this amount")
    order = rows[0]
    if order["utr"] and ref and order["utr"] != ref:
        con.execute("UPDATE orders SET status='review', note='UTR mismatch' WHERE id=?", (order["id"],))
        store.flag(con, "utr_mismatch", "medium", order["user_id"],
                   f"Order #{order['id']}: user gave {order['utr']}, mail says {ref}")
        return done("review", "UTR entered by the user differs from the mail", order["id"])
    if s["auto_approve"] != "1":
        con.execute("UPDATE orders SET status='review', note='Mail found, waiting for admin' WHERE id=?", (order["id"],))
        return done("review", "Auto approve is off", order["id"])
    billing.activate(con, order["id"], email_id, ref, "auto: FamApp mail")
    return done("matched", "Amount matched; plan activated", order["id"])


def poll(db_path):
    user, password = os.environ.get("IMAP_USER"), os.environ.get("IMAP_PASSWORD")
    if not (user and password):
        STATE["last_error"] = "IMAP_USER / IMAP_PASSWORD not set"
        return 0
    if not _lock.acquire(blocking=False):
        return 0
    con = store.connect(db_path)
    count = 0
    try:
        sender = re.sub(r'[^a-zA-Z0-9@._+-]', "", store.settings(con)["famapp_sender"])
        box = imaplib.IMAP4_SSL(os.environ.get("IMAP_HOST", "imap.gmail.com"), 993, timeout=30)
        try:
            box.login(user, password)
            box.select("INBOX", readonly=True)
            since = time.strftime("%d-%b-%Y", time.gmtime(time.time() - 2 * 86400))
            _, data = box.search(None, "FROM", f'"{sender}"', "SINCE", since)
            for num in data[0].split()[-200:]:
                # cheap header fetch first, so known mails are not downloaded again
                _, head = box.fetch(num, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
                mid = (email.message_from_bytes(head[0][1]).get("Message-ID") or "").strip()
                if con.execute("SELECT 1 FROM emails WHERE message_id=?", (mid,)).fetchone():
                    continue
                _, full = box.fetch(num, "(BODY.PEEK[])")
                process(con, full[0][1])
                count += 1
        finally:
            box.logout()
        STATE["last_error"] = ""
    except Exception as exc:  # the poller must survive network and parsing errors
        log.exception("mail poll failed")
        STATE["last_error"] = f"{type(exc).__name__}: {exc}"
    finally:
        STATE["last_run"] = store.now()
        STATE["processed"] += count
        con.close()
        _lock.release()
    return count


def start(db_path):
    def loop():
        while True:
            poll(db_path)
            time.sleep(max(15, int(os.environ.get("MAIL_POLL_SECONDS", "30"))))
    if os.environ.get("IMAP_USER"):
        threading.Thread(target=loop, daemon=True, name="mail-poller").start()
