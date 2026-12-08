"""Button-press counting, notifications, blocked senders and username look-alikes."""
import re
from datetime import datetime

from flask import g

from . import IST, client_ip, limited
from . import db as store


def press(owner_id, name, kind="tap"):
    """Count a press on someone's page. Their own presses and rapid repeats are left out."""
    if g.user and g.user["id"] == owner_id:
        return
    if limited(("press", client_ip(), owner_id, name), 1, 60):
        return
    store.db().execute("INSERT INTO stats(user_id,day,kind,ref,n) VALUES(?,?,?,?,1) "
                       "ON CONFLICT(user_id,day,kind,ref) DO UPDATE SET n=n+1",
                       (owner_id, datetime.now(IST).strftime("%Y-%m-%d"), kind, name))


def notify(user_id, text, url):
    """One unread copy of the same notice is enough."""
    con = store.db()
    if not con.execute("SELECT 1 FROM notices WHERE user_id=? AND text=? AND seen=0", (user_id, text)).fetchone():
        con.execute("INSERT INTO notices(user_id,text,url,created_at) VALUES(?,?,?,?)",
                    (user_id, text, url, store.now()))


def is_blocked(owner_id, user_id):
    return bool(store.db().execute("SELECT 1 FROM blocked WHERE user_id=? AND blocked_id=?",
                                   (owner_id, user_id)).fetchone())


def block(owner_id, user_id, label):
    if user_id and user_id != owner_id:
        store.db().execute("INSERT OR IGNORE INTO blocked VALUES(?,?,?,?)", (owner_id, user_id, label, store.now()))


def name_key(handle):
    """ar.man, arman_ and Arman are the same name."""
    return re.sub(r"[._]", "", (handle or "").lower())


def plain_name(name):
    return " ".join((name or "").split()).casefold()
