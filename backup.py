"""Full-site backup and restore.

A backup is one zip: database, every uploaded image and a copy of the source code.
Restore puts back the database and images. Code is restored by deploying it again,
so a web upload can never replace the running program. Secrets are never included.
"""
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile

import requests

from . import db as store
from . import mail

FORMAT = 1
NAME = re.compile(r"^(manual|auto|before-restore|uploaded)-\d{8}-\d{6}-[a-f0-9]{4}\.zip$")
UPLOAD = re.compile(r"^uploads/[a-f0-9]{32}\.webp$")
MAX_UNPACKED = 2 * 1024 ** 3
SOURCE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CODE_FILES = ("wsgi.py", "manage.py", "requirements.txt", "railway.json", ".python-version", ".gitignore",
              ".env.example", "README.md", "THIRD_PARTY.md")
ENV_NAMES = ("SECRET_KEY", "BASE_URL", "DATA_DIR", "ADMIN_EMAILS", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET",
             "GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET", "IMAP_USER", "IMAP_PASSWORD", "TELEGRAM_BOT_TOKEN",
             "TELEGRAM_CHAT_ID")

RESTORING = threading.Event()  # the site answers "back soon" while this is set
_lock = threading.Lock()
STATE = {"last_error": "", "telegram": ""}
log = logging.getLogger("shisha.backup")


def folder(data_dir):
    path = os.path.join(data_dir, "backups")
    os.makedirs(path, exist_ok=True)
    return path


def listing(data_dir):
    rows = []
    for name in os.listdir(folder(data_dir)):
        if NAME.match(name):
            st = os.stat(os.path.join(folder(data_dir), name))
            rows.append({"name": name, "size": st.st_size, "at": int(st.st_mtime)})
    return sorted(rows, key=lambda r: (r["at"], r["name"]), reverse=True)


def new_name(kind):
    return f"{kind}-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{secrets.token_hex(2)}.zip"


def _sha(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _code():
    for name in CODE_FILES:
        if os.path.isfile(os.path.join(SOURCE, name)):
            yield name
    for top in ("shisha", "tests"):
        for root, dirs, files in os.walk(os.path.join(SOURCE, top)):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for f in files:
                if not f.endswith(".pyc"):
                    yield os.path.relpath(os.path.join(root, f), SOURCE)


def create(data_dir, kind="manual"):
    """Write a new backup zip and return its file name."""
    name = new_name(kind)
    target = os.path.join(folder(data_dir), name)
    with _lock, tempfile.TemporaryDirectory(dir=folder(data_dir)) as tmp:
        snapshot = os.path.join(tmp, "app.db")
        source = store.connect(os.path.join(data_dir, "app.db"))
        copy = sqlite3.connect(snapshot)
        source.backup(copy)  # consistent even while people are using the site
        counts = {t: copy.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("users", "orders")}
        copy.close()
        source.close()
        files = {"app.db": snapshot}
        uploads = os.path.join(data_dir, "uploads")
        for f in os.listdir(uploads):
            if UPLOAD.match("uploads/" + f):
                files["uploads/" + f] = os.path.join(uploads, f)
        part = os.path.join(tmp, "backup.zip")
        checks = {}
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            for arc, path in files.items():
                try:
                    with open(path, "rb") as fh:
                        data = fh.read()
                except FileNotFoundError:
                    continue  # a photo replaced while we were reading
                checks[arc] = hashlib.sha256(data).hexdigest()
                z.writestr(arc, data)
            for rel in _code():
                z.write(os.path.join(SOURCE, rel), "code/" + rel.replace(os.sep, "/"))
            z.writestr("variables-needed.txt",
                       "Set these again on a new server (values are not stored in backups):\n" + "\n".join(ENV_NAMES))
            z.writestr("manifest.json", json.dumps(
                {"app": "shisha", "format": FORMAT, "created_at": int(time.time()),
                 "counts": counts, "sha256": checks}, indent=1))
        os.replace(part, target)
    return name


def _unpack(path, tmp):
    """Check a backup completely before anything on the live site is touched."""
    try:
        z = zipfile.ZipFile(path)
        manifest = json.loads(z.read("manifest.json"))
        checks = manifest["sha256"]
        if manifest["app"] != "shisha" or manifest["format"] != FORMAT or "app.db" not in checks:
            raise ValueError("This is not a backup of this website.")
        if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
            raise ValueError("Backup is too large.")
        os.mkdir(os.path.join(tmp, "uploads"))
        with z:
            for arc, digest in checks.items():
                if arc != "app.db" and not UPLOAD.match(arc):
                    raise ValueError("Backup contains an unexpected file.")
                out = os.path.join(tmp, *arc.split("/"))
                with z.open(arc) as src, open(out, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                if _sha(out) != digest:
                    raise ValueError(f"Backup is damaged: {arc} does not match its checksum.")
        con = sqlite3.connect(os.path.join(tmp, "app.db"))
        try:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("The database inside the backup is damaged.")
            if con.execute("SELECT 1 FROM sqlite_master WHERE type IN('trigger','view')").fetchone():
                raise ValueError("The database inside the backup has been modified.")
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"users", "orders", "settings", "emails"} <= tables:
                raise ValueError("The database inside the backup is incomplete.")
        finally:
            con.close()
    except (zipfile.BadZipFile, KeyError, TypeError, json.JSONDecodeError, sqlite3.DatabaseError) as exc:
        raise ValueError("That file is not a valid backup.") from exc
    return manifest


def restore(data_dir, path):
    """Replace all site data with the backup. Returns (manifest, name of the safety backup)."""
    db_path = os.path.join(data_dir, "app.db")
    with tempfile.TemporaryDirectory(dir=folder(data_dir)) as tmp:
        manifest = _unpack(path, tmp)
        safety = create(data_dir, "before-restore")
        RESTORING.set()
        try:
            with mail._lock, _lock:
                source = sqlite3.connect(os.path.join(tmp, "app.db"))
                live = store.connect(db_path)
                source.backup(live)
                source.close()
                live.close()
                store.init(db_path)  # add anything newer than the backup
                live = store.connect(db_path)
                # ids may now belong to different people, so every session must sign in again
                live.execute("INSERT OR REPLACE INTO settings VALUES('epoch',?)", (secrets.token_hex(8),))
                store.log(live, None, "restore", f"safety copy {safety}")
                live.close()
                uploads = os.path.join(data_dir, "uploads")
                old = os.path.join(tmp, "old-uploads")
                os.rename(uploads, old)
                os.rename(os.path.join(tmp, "uploads"), uploads)
        finally:
            RESTORING.clear()
    return manifest, safety


def prune(data_dir, keep):
    for kind in ("auto", "before-restore"):
        for row in [r for r in listing(data_dir) if r["name"].startswith(kind)][max(1, keep):]:
            os.remove(os.path.join(folder(data_dir), row["name"]))


def send_to_telegram(data_dir, name):
    """Optional off-site copy: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID."""
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return False
    path = os.path.join(folder(data_dir), name)
    if os.path.getsize(path) > 49 * 1024 * 1024:
        STATE["telegram"] = "Backup is over Telegram's 50 MB bot limit. Download it from this page."
        return False
    try:
        with open(path, "rb") as fh:
            r = requests.post(f"https://api.telegram.org/bot{token}/sendDocument", timeout=120,
                              data={"chat_id": chat, "caption": name}, files={"document": (name, fh)})
        ok = r.ok and r.json().get("ok", False)
        STATE["telegram"] = f"Sent {name}" if ok else f"Telegram refused the file ({r.status_code})"
        return ok
    except Exception as exc:  # the message may contain the bot token, so only the type is kept
        STATE["telegram"] = f"Telegram upload failed ({type(exc).__name__})"
        return False


def run_auto(data_dir):
    con = store.connect(os.path.join(data_dir, "app.db"))
    s = store.settings(con)
    con.close()
    if s["auto_backup"] != "1":
        return None
    last = next((r["at"] for r in listing(data_dir) if r["name"].startswith("auto")), 0)
    if time.time() - last < int(s["backup_hours"]) * 3600:
        return None
    name = create(data_dir, "auto")
    prune(data_dir, int(s["backup_keep"]))
    send_to_telegram(data_dir, name)
    return name


def start(data_dir):
    def loop():
        while True:
            try:
                run_auto(data_dir)
                STATE["last_error"] = ""
            except Exception as exc:
                log.exception("auto backup failed")
                STATE["last_error"] = f"{type(exc).__name__}: {exc}"
            time.sleep(600)
    threading.Thread(target=loop, daemon=True, name="auto-backup").start()
