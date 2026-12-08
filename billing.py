"""Plans, UPI orders, activation and partner commission."""
import secrets
from urllib.parse import urlencode

from reportlab.graphics.barcode import qr

from . import db as store

PLAN_RANK = {"free": 0, "pro": 1, "partner": 2}
PERIOD = 30 * 86400
# what each plan gets; the free block limit is also editable in Admin -> Settings
PERKS = {"free": {"blocks": 12, "images": 10, "themes": 1, "history": 14, "links": 3},
         "pro": {"blocks": 500, "images": 150, "themes": 20, "history": 90, "links": 50},
         "partner": {"blocks": 500, "images": 500, "themes": 50, "history": 365, "links": 300}}
PLAN_NAMES = {"free": "Free", "pro": "Premium", "partner": "Partner"}


def effective_plan(user):
    if user["plan"] != "free" and user["plan_expires"] > store.now():
        return user["plan"]
    return "free"


def ref_code():
    return "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(7))


def price_paise(con, user, plan):
    s = store.settings(con)
    base = int(round(float(s["price_" + plan]) * 100))
    first = not con.execute("SELECT 1 FROM orders WHERE user_id=? AND status='paid'", (user["id"],)).fetchone()
    if user["referred_by"] and first:
        base -= base * int(s["referral_discount_pct"]) // 100
    return base


LEVELS = [(0, "Bronze", 0), (5, "Silver", 5), (20, "Gold", 10), (50, "Diamond", 15)]  # paying referrals, name, bonus %


def partner_level(con, partner_id):
    n = con.execute("SELECT COUNT(DISTINCT user_id) FROM commissions WHERE partner_id=? AND status='available'",
                    (partner_id,)).fetchone()[0]
    current = [lv for lv in LEVELS if n >= lv[0]][-1]
    upcoming = next((lv for lv in LEVELS if lv[0] > n), None)
    return {"name": current[1], "bonus": current[2], "paying": n,
            "next": upcoming[1] if upcoming else None, "need": upcoming[0] - n if upcoming else 0}


def find_coupon(con, code, user_id):
    """Uses count paid orders plus orders still open, so a limit cannot be raced past."""
    c = con.execute("SELECT * FROM coupons WHERE code=? AND active=1", (code,)).fetchone()
    if not c or (c["expires_at"] and c["expires_at"] < store.now()):
        raise ValueError("That coupon is not valid.")
    used = con.execute("SELECT COUNT(*) FROM orders WHERE coupon=? AND (status IN('paid','review') OR "
                       "(status='pending' AND expires_at>?))", (code, store.now())).fetchone()[0]
    if used >= c["max_uses"]:
        raise ValueError("That coupon has been used up.")
    if con.execute("SELECT 1 FROM orders WHERE coupon=? AND user_id=? AND status='paid'", (code, user_id)).fetchone():
        raise ValueError("You already used that coupon.")
    return c


def create_order(con, user, plan, ip, coupon=""):
    """Each open order gets its own paise amount, so a payment email maps to one buyer."""
    t = store.now()
    s = store.settings(con)
    con.execute("BEGIN IMMEDIATE")
    try:
        recent = con.execute("SELECT COUNT(*) FROM orders WHERE user_id=? AND created_at>?",
                             (user["id"], t - 86400)).fetchone()[0]
        if recent >= 6:
            raise ValueError("Too many orders today. Try again tomorrow or contact support.")
        con.execute("UPDATE orders SET status='cancelled' WHERE user_id=? AND status='pending'", (user["id"],))
        base = price_paise(con, user, plan)
        coupon = coupon.strip().upper()[:20] or None
        if coupon:
            c = find_coupon(con, coupon, user["id"])
            full = int(round(float(s["price_" + plan]) * 100))
            discounted = max(100, full - full * c["percent"] // 100)
            if discounted < base:  # discounts do not stack; the better one wins
                base = discounted
            else:
                coupon = None
        # amounts stay reserved for 48h so a late payment cannot land on a stranger's order
        taken = {r[0] for r in con.execute("SELECT amount_paise FROM orders WHERE created_at>?", (t - 172800,))}
        free = []
        for band in range(5):
            free = [base + band * 100 + p for p in range(1, 100) if base + band * 100 + p not in taken]
            if free:
                break
        if not free:
            raise ValueError("Payment queue is full. Please try again later.")
        cur = con.execute(
            "INSERT INTO orders(user_id,plan,amount_paise,ip,created_at,expires_at,coupon) VALUES(?,?,?,?,?,?,?)",
            (user["id"], plan, secrets.choice(free), ip, t, t + int(s["order_minutes"]) * 60, coupon))
        con.execute("COMMIT")
        return cur.lastrowid
    except Exception:
        con.execute("ROLLBACK")
        raise


def activate(con, order_id, email_id=None, utr=None, note=""):
    """Mark an order paid exactly once and give the user their plan."""
    t = store.now()
    con.execute("BEGIN IMMEDIATE")
    try:
        order = con.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if not order or order["status"] == "paid":
            con.execute("ROLLBACK")
            return False
        user = con.execute("SELECT * FROM users WHERE id=?", (order["user_id"],)).fetchone()
        if not user:
            con.execute("ROLLBACK")
            return False
        con.execute("UPDATE orders SET status='paid', paid_at=?, email_id=?, utr=COALESCE(?,utr), note=? WHERE id=?",
                    (t, email_id, utr, note, order_id))
        start = user["plan_expires"] if effective_plan(user) == order["plan"] else t
        code = user["ref_code"] or (ref_code() if order["plan"] == "partner" else None)
        con.execute("UPDATE users SET plan=?, plan_expires=?, ref_code=? WHERE id=?",
                    (order["plan"], start + PERIOD, code, user["id"]))
        _commission(con, order, user)
        store.log(con, user["id"], "plan_activated", f"order #{order_id} {order['plan']} {note}")
        con.execute("COMMIT")
        return True
    except Exception:
        con.execute("ROLLBACK")
        raise


def _commission(con, order, user):
    if not user["referred_by"]:
        return
    partner = con.execute("SELECT * FROM users WHERE id=?", (user["referred_by"],)).fetchone()
    if not partner or partner["banned"] or effective_plan(partner) != "partner":
        return
    pct = min(90, int(store.settings(con)["commission_pct"]) + partner_level(con, partner["id"])["bonus"])
    status = "available"
    if user["signup_ip"] and user["signup_ip"] in (partner["signup_ip"], partner["last_ip"]):
        status = "held"
        store.flag(con, "self_referral", "high", partner["id"],
                   f"Referred user #{user['id']} shares an IP with the partner; commission held")
    con.execute("INSERT OR IGNORE INTO commissions(partner_id,user_id,order_id,amount_paise,status,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (partner["id"], user["id"], order["id"], order["amount_paise"] * pct // 100, status, store.now()))


def balance(con, partner_id):
    earned = con.execute("SELECT COALESCE(SUM(amount_paise),0) FROM commissions WHERE partner_id=? AND status='available'",
                         (partner_id,)).fetchone()[0]
    spent = con.execute("SELECT COALESCE(SUM(amount_paise),0) FROM payouts WHERE partner_id=? AND status!='rejected'",
                        (partner_id,)).fetchone()[0]
    return earned - spent


def upi_link(s, order):
    return "upi://pay?" + urlencode({
        "pa": s["upi_id"], "pn": s["upi_name"] or s["site_name"],
        "am": f"{order['amount_paise'] / 100:.2f}", "cu": "INR", "tn": f"Order {order['id']}"})


def qr_svg(text):
    code = qr.QrCodeWidget(text, barLevel="M").qr
    code.make()
    n = code.getModuleCount()
    path = "".join(f"M{c + 4} {r + 4}h1v1h-1z" for r in range(n) for c in range(n) if code.isDark(r, c))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n + 8} {n + 8}" shape-rendering="crispEdges" '
            f'role="img" aria-label="UPI payment QR"><rect width="100%" height="100%" fill="#fff"/>'
            f'<path d="{path}" fill="#000"/></svg>')
