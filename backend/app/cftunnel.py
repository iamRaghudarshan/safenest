"""Give each licensed copy its own web address, without the customer touching Cloudflare.

When a licence is issued this creates a tunnel, points a subdomain at it, and hands
the tunnel's token to the bundler. The customer's copy starts cloudflared with that
token and answers on their own address. They never see a dashboard, never create an
account, and never paste a token — which is exactly the wall people hit otherwise.

Tunnels are created as REMOTELY MANAGED (`config_src: cloudflare`), so their routing
lives in Cloudflare rather than in a config file on the customer's machine. That is
what lets the address be repointed, or switched off, from here.

WITHDRAWING ACCESS
Deleting the DNS record cuts a copy off within seconds — the only truly immediate
control in this system. A revoked licence still has to wait for that machine to
phone home; a deleted hostname simply stops resolving.
"""
from __future__ import annotations

import re

import requests

from .config import settings

API = "https://api.cloudflare.com/client/v4"
TIMEOUT = 20

# One label of a hostname: letters, digits and hyphens, not starting or ending with one.
LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")


class CloudflareError(RuntimeError):
    """Something Cloudflare refused, phrased for whoever is looking at the screen."""


def _brand() -> str:
    """The app's current name, for the comment left on the DNS record.

    That comment is what the publisher sees years later in the Cloudflare
    dashboard, next to records they no longer remember creating -- so it should
    say what the product is called now, not what it was called at build time.
    """
    from .routers.branding import app_name
    return app_name()


def configured() -> bool:
    return bool(settings.cf_api_token and settings.cf_account_id and settings.cf_zone_id)


def _headers() -> dict:
    return {"Authorization": f"Bearer {settings.cf_api_token}",
            "Content-Type": "application/json"}


def _call(method: str, path: str, **kw) -> dict:
    if not configured():
        raise CloudflareError(
            "Cloudflare is not set up on this server. Add CF_API_TOKEN, "
            "CF_ACCOUNT_ID and CF_ZONE_ID to backend/.env.")
    try:
        r = requests.request(method, f"{API}{path}", headers=_headers(),
                             timeout=TIMEOUT, **kw)
        body = r.json()
    except requests.RequestException as exc:
        raise CloudflareError(f"Could not reach Cloudflare: {exc}") from exc
    except ValueError as exc:
        raise CloudflareError("Cloudflare returned something unreadable.") from exc
    if not body.get("success"):
        errors = body.get("errors") or []
        detail = "; ".join(str(e.get("message") or e) for e in errors) or "unknown error"
        raise CloudflareError(detail)
    return body.get("result") or {}


# ------------------------------------------------------------------- naming
def suggest_label(name: str, email: str) -> str:
    """A subdomain label from whatever we know about them."""
    base = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")
    if not base:
        base = re.sub(r"[^a-z0-9]+", "-", (email or "").split("@")[0].lower()).strip("-")
    return (base or "customer")[:40].strip("-")


def valid_label(label: str) -> bool:
    return bool(LABEL.match((label or "").strip().lower()))


#: Names a customer may never take: our own hosts, and words that would let a
#: page under our domain pass for us ("login.safenesthub.in").
#:
#: your-name is the address in the guide's pictures (/guide, "The steps in
#: pictures"), and the QR code drawn there points at it. Nobody may own the
#: address every reader of the guide is shown.
RESERVED = frozenset("""
app www api admin mail smtp imap pop ftp ns ns1 ns2 dns mx cdn static assets
img media files download downloads get update updates releases status help
support docs blog shop store pay billing account accounts login signin signup
auth sso secure security safenest safenesthub finmate aibit ai-bit test dev
staging beta demo root system official team your-name yourname
""".split())

#: Parts no free address may CONTAIN, anywhere, even split by hyphens or with
#: digits for letters ("pay-pal", "g00gle", "hdfc-netbanking"): the names of
#: banks, payment apps and big brands, and the words a fake sign-in page is
#: built from. A page at "sbi-kyc-update.safenesthub.in" would carry our
#: domain's good name into somebody else's trick (found 1 January 2027).
#: Only words that are not inside ordinary names: "apple" is in "pineapple",
#: "pay" in "payal", "mail" in "ismail" and "kotak" is a surname, so those are
#: in _LOOKALIKE_WORDS below instead.
_LOOKALIKE_PARTS = (
    "safenest", "finmate", "aibit",
    "login", "logon", "signin", "verify", "verification", "password", "passwd",
    "otpcode", "netbanking", "banking", "helpline", "customercare", "tollfree",
    "paypal", "paytm", "phonepe", "googlepay", "gpay", "razorpay",
    "google", "gmail", "youtube", "icloud", "microsoft", "office365", "hotmail",
    "whatsapp", "facebook", "instagram", "telegram", "amazon", "flipkart",
    "netflix", "hdfc", "icici", "axisbank", "kotakbank", "yesbank", "indusind",
    "canarabank", "unionbank", "bankofbaroda", "idfcbank", "incometax",
    "uidai", "aadhaar", "aadhar", "digilocker", "epfo", "irctc", "binance",
)

#: Whole words (the parts between hyphens, trailing digits ignored) that no
#: free address may have, because on their own they say "bank", "pay" or
#: "government", though inside a longer name they are harmless.
_LOOKALIKE_WORDS = frozenset("""
pay upi otp kyc bank banks wallet refund refunds cashback reward rewards prize
lottery loan loans apple outlook mail email care service services helpdesk
tax gst gov govt rbi sbi pnb boi lic police court official verified
admin secure account accounts billing invoice update
""".split())

#: Digits people write for letters, to get past a word list.
_LEET = str.maketrans("013457@$", "oleastas")


def _lookalike(v: str) -> bool:
    joined = v.replace("-", "")
    for form in {joined, joined.translate(_LEET)}:
        if any(p in form for p in _LOOKALIKE_PARTS):
            return True
    for word in v.split("-"):
        w = word.rstrip("0123456789") or word
        if w in _LOOKALIKE_WORDS or w.translate(_LEET) in _LOOKALIKE_WORDS:
            return True
    return False


#: A free address is a word people type on a phone: keep it short.
FREE_MIN, FREE_MAX = 3, 30


def free_label_problem(label: str) -> str:
    """Why this name cannot be a free address, or "" when it can.

    Stricter than `valid_label` (which also serves the publisher's own issue
    screen): a self-chosen name must be short, not reserved, and not look like a
    tunnel or internal record.
    """
    v = (label or "").strip().lower()
    if not v:
        return "Choose a name."
    if len(v) < FREE_MIN:
        return f"Use at least {FREE_MIN} letters."
    if len(v) > FREE_MAX:
        return f"Use at most {FREE_MAX} letters."
    if not valid_label(v):
        return "Use letters, numbers and hyphens only, not starting or ending with a hyphen."
    if "--" in v:
        return "Do not use two hyphens in a row."
    if v in RESERVED or v.startswith(("safenest", "xn--", "_")):
        return "That name is reserved. Try another."
    if _lookalike(v):
        return ("That name looks like a bank, a brand or a sign-in page. "
                "Use your own name or your family's.")
    return ""


#: Words in front of a name that are not the name ("Dr. Priya Sharma").
_TITLES = frozenset("mr mrs ms miss dr prof sri shri smt kumari".split())


def _ascii_words(text: str) -> list[str]:
    """The letter-and-digit runs of a name, accents folded ("José" -> "jose")."""
    import unicodedata
    folded = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9]+", folded.lower())


def free_name_candidates(name: str, email: str = "", typed: str = "") -> list[str]:
    """Free-address names worth offering, best first. Pure: nothing is checked here.

    Made from the name on the licence: the first name, the whole name run
    together, then the first name with -home, a number or -family. The first
    one is the name people would type themselves (Priya Sharma -> priya). When
    `typed` is given because their own pick was taken, names built on it come
    instead: "home" -> home-priya, priya-home, home2.

    Every name returned passes `free_label_problem`. The supplier still decides
    which ones are actually free (`/api/licence/address/check-many`).
    """
    words = [w for w in _ascii_words(name) if w not in _TITLES]
    if not words:       # a name in another script: the email's local part instead
        words = _ascii_words((email or "").split("@")[0])
    first = next((w for w in words if len(w) >= FREE_MIN), words[0] if words else "")[:20]
    last = words[-1] if len(words) > 1 and words[-1] != first else ""
    t = "-".join(_ascii_words(typed))
    if not first and not t:
        return []       # nothing of theirs to build on: "home" alone helps nobody

    if t:
        raw = ([f"{t}-{first}", f"{first}-{t}"] if first else [f"my-{t}"]) \
            + [f"{t}2", f"{t}-home", f"{t}3"]
    else:
        raw = [first, "".join(words)[:FREE_MAX], f"{first}-home", f"{first}2",
               f"{first}-family", f"{last}-family" if len(last) >= FREE_MIN else "",
               f"{first}{last[:1]}" if last else "", f"{first}3"]
    out: list[str] = []
    for c in raw:
        c = c.strip("-")
        parts = c.split("-")
        if (c and c != t and c not in out and len(set(parts)) == len(parts)
                and not free_label_problem(c)):     # no "priya-priya", no "home-home"
            out.append(c)
    return out[:8]


def hostname_for(label: str) -> str:
    return f"{label.strip().lower()}.{settings.licence_domain}"


# ------------------------------------------------------------------- tunnels
def create_tunnel(name: str, port: int = 8080, hostname: str = "") -> dict:
    """Make a tunnel, tell Cloudflare where it should route, and return its token."""
    tunnel = _call("POST", f"/accounts/{settings.cf_account_id}/cfd_tunnel",
                   json={"name": name, "config_src": "cloudflare"})
    tunnel_id = tunnel["id"]

    if hostname:
        # Ingress lives server-side for a remotely-managed tunnel. The trailing
        # catch-all is required: without it Cloudflare rejects the configuration.
        _call("PUT",
              f"/accounts/{settings.cf_account_id}/cfd_tunnel/{tunnel_id}/configurations",
              json={"config": {"ingress": [
                  {"hostname": hostname, "service": f"http://127.0.0.1:{int(port)}"},
                  {"service": "http_status:404"},
              ]}})

    token = _call("GET",
                  f"/accounts/{settings.cf_account_id}/cfd_tunnel/{tunnel_id}/token")
    return {"tunnel_id": tunnel_id, "token": token if isinstance(token, str) else "",
            "name": name}


def delete_tunnel(tunnel_id: str) -> None:
    try:
        _call("DELETE",
              f"/accounts/{settings.cf_account_id}/cfd_tunnel/{tunnel_id}?cascade=true")
    except CloudflareError:
        # Already gone, or deleted by hand in the dashboard. Withdrawing access
        # must not fail because the thing being withdrawn is missing.
        pass


def set_ingress(tunnel_id: str, hostname: str, port: int) -> None:
    """Point an existing tunnel at a hostname and local port (a reinstall may have
    moved the app to another port).

    127.0.0.1, not "localhost": the app listens on IPv4, and "localhost" may be
    tried as ::1 first, where a different program can be listening on the same
    port and would then be handed the family's visits (2 January 2027)."""
    _call("PUT",
          f"/accounts/{settings.cf_account_id}/cfd_tunnel/{tunnel_id}/configurations",
          json={"config": {"ingress": [
              {"hostname": hostname, "service": f"http://127.0.0.1:{int(port)}"},
              {"service": "http_status:404"},
          ]}})


def list_tunnels() -> list[dict]:
    """Every tunnel on the account, with Cloudflare's own word on its connection.

    Each row carries `status` ("healthy", "degraded", "down", "inactive") and
    `conns_active_at` / `conns_inactive_at`. One request per hundred tunnels, so
    asking about every customer at once costs the same as asking about one.
    """
    out: list[dict] = []
    for page in range(1, 21):               # 2000 tunnels; far past any real account
        rows = _call("GET", f"/accounts/{settings.cf_account_id}/cfd_tunnel"
                            f"?is_deleted=false&per_page=100&page={page}")
        if not isinstance(rows, list) or not rows:
            break
        out.extend(r for r in rows if isinstance(r, dict))
        if len(rows) < 100:
            break
    return out


def tunnel_token(tunnel_id: str) -> str:
    tok = _call("GET", f"/accounts/{settings.cf_account_id}/cfd_tunnel/{tunnel_id}/token")
    return tok if isinstance(tok, str) else ""


# ----------------------------------------------------------------------- DNS
def route_dns(hostname: str, tunnel_id: str) -> str:
    """Point a hostname at a tunnel. Returns the DNS record id."""
    content = f"{tunnel_id}.cfargotunnel.com"
    existing = find_dns(hostname)
    if existing:
        _call("PATCH", f"/zones/{settings.cf_zone_id}/dns_records/{existing}",
              json={"type": "CNAME", "name": hostname, "content": content,
                    "proxied": True})
        return existing
    record = _call("POST", f"/zones/{settings.cf_zone_id}/dns_records",
                   json={"type": "CNAME", "name": hostname, "content": content,
                         "proxied": True,
                         "comment": f"{_brand()} licensed copy"})
    return record.get("id", "")


def find_dns(hostname: str) -> str:
    try:
        rows = _call("GET", f"/zones/{settings.cf_zone_id}/dns_records?name={hostname}")
    except CloudflareError:
        return ""
    if isinstance(rows, list) and rows:
        return rows[0].get("id", "")
    return ""


def dns_exists(hostname: str) -> bool:
    """Any record of any type at this name. Unlike `find_dns` this does NOT turn a
    Cloudflare error into "no", because here "no" means "you may have it"."""
    rows = _call("GET", f"/zones/{settings.cf_zone_id}/dns_records?name={hostname}")
    return bool(isinstance(rows, list) and rows)


def delete_dns(hostname: str) -> bool:
    """Stop a hostname resolving. This is the immediate part of withdrawal."""
    record = find_dns(hostname)
    if not record:
        return False
    try:
        _call("DELETE", f"/zones/{settings.cf_zone_id}/dns_records/{record}")
        return True
    except CloudflareError:
        return False


# ------------------------------------------------------------------ combined
def provision(label: str, port: int = 8080) -> dict:
    """Everything a customer's copy needs to answer on its own address.

    Rolls back on a half-failure. A tunnel with no DNS record is invisible waste
    that still counts against the account, and it would be created afresh on every
    retry until somebody noticed.
    """
    label = (label or "").strip().lower()
    if not valid_label(label):
        raise CloudflareError(
            "Use letters, numbers and hyphens only — no spaces or dots.")
    hostname = hostname_for(label)
    made = create_tunnel(f"finmate-{label}", port=port, hostname=hostname)
    try:
        route_dns(hostname, made["tunnel_id"])
    except CloudflareError:
        delete_tunnel(made["tunnel_id"])
        raise
    return {"hostname": hostname, "url": f"https://{hostname}", **made}


class NameTaken(CloudflareError):
    """The hostname already has a DNS record that is not this licence's."""


def provision_free(label: str, tunnel_name: str, port: int = 8080) -> dict:
    """A customer-chosen free address. Unlike `provision`, it REFUSES a name that
    already has any DNS record: `route_dns` overwrites, which is right for the
    publisher's own screen and would let a customer claim `app.` or another
    customer's name here."""
    label = (label or "").strip().lower()
    problem = free_label_problem(label)
    if problem:
        raise CloudflareError(problem)
    hostname = hostname_for(label)
    if dns_exists(hostname):
        raise NameTaken(f"{hostname} is taken. Try another name.")
    made = create_tunnel(tunnel_name, port=port, hostname=hostname)
    try:
        route_dns(hostname, made["tunnel_id"])
    except CloudflareError:
        delete_tunnel(made["tunnel_id"])
        raise
    return {"hostname": hostname, "url": f"https://{hostname}", **made}


def deprovision(hostname: str, tunnel_id: str) -> dict:
    """Cut a copy off. DNS first — that is the part the customer notices."""
    dns_gone = delete_dns(hostname) if hostname else False
    if tunnel_id:
        delete_tunnel(tunnel_id)
    return {"dns_removed": dns_gone, "tunnel_removed": bool(tunnel_id)}
