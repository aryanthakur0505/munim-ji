"""Shop PIN: keeps strangers out of the khata once the app is on the internet.

On a laptop (no SHOP_PIN set) the app opens straight away, as before.
With SHOP_PIN set, every page and API call needs the PIN first:
  1. A visitor without the login cookie is sent to /login (API calls get 401).
  2. The right PIN sets a cookie for 30 days, so the shopkeeper types it once per phone.
  3. After 5 wrong PINs in 10 minutes from one address, that address must wait, and after
     30 wrong PINs in 10 minutes from anywhere, new logins pause (addresses can be faked).
     Phones that are already logged in keep working. Use a PIN of 6+ digits.

The cookie holds a signature of the PIN, never the PIN itself, so it can't be read back.
Changing SHOP_PIN logs every phone out.
"""
import hashlib
import hmac
import html
import os
import secrets
import time
from urllib.parse import parse_qs

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from .ledger import default_db_path

COOKIE = "munim_login"
COOKIE_DAYS = 30
OPEN_PATHS = {"/login", "/health"}       # reachable without the PIN
MAX_FAILURES, WINDOW_S = 5, 600           # 5 wrong PINs per 10 minutes per address
MAX_FAILURES_ALL = 30                     # ...and 30 per 10 minutes in total
_failures: dict[str, list[float]] = {}
ALL = "*"


def hosted() -> bool:
    """True when running on a public host (Render or Railway), not on a laptop."""
    return any(os.getenv(k) for k in ("RENDER", "RAILWAY_PROJECT_ID", "RAILWAY_ENVIRONMENT_NAME"))


def shop_pin() -> str:
    return os.getenv("SHOP_PIN", "").strip()


def enabled() -> bool:
    return bool(shop_pin())


def _secret() -> bytes:
    """The key that signs login cookies. Without a secret key, someone could make a cookie
    for every possible PIN and test them against the API, skipping the wrong-PIN limit.
    Use SESSION_SECRET if set; otherwise make a random one once and keep it next to the
    khata file (on the server's volume), so logins also survive restarts."""
    if os.getenv("SESSION_SECRET", "").strip():
        return os.getenv("SESSION_SECRET").strip().encode()
    path = default_db_path().parent / ".session_secret"
    if not path.exists():
        path.write_text(secrets.token_hex(32), encoding="utf-8")
    return path.read_text(encoding="utf-8").strip().encode()


def _token(pin: str) -> str:
    return hmac.new(_secret(), pin.encode(), hashlib.sha256).hexdigest()


def is_logged_in(request: Request) -> bool:
    cookie = request.cookies.get(COOKIE, "")
    return bool(cookie) and secrets.compare_digest(cookie, _token(shop_pin()))


def _client(request: Request) -> str:
    # Behind a host's proxy the real address is the first one in X-Forwarded-For.
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or (request.client.host if request.client else "?")


def _recent(key: str) -> list[float]:
    now = time.time()
    _failures[key] = [t for t in _failures.get(key, []) if now - t < WINDOW_S]
    return _failures[key]


def _too_many_failures(who: str) -> bool:
    return len(_recent(who)) >= MAX_FAILURES or len(_recent(ALL)) >= MAX_FAILURES_ALL


def _record_failure(who: str) -> None:
    for key in (who, ALL):
        _failures.setdefault(key, []).append(time.time())


async def gate(request: Request, call_next):
    """Middleware: let the request through only if no PIN is set or the visitor is logged in."""
    if not enabled() or request.url.path in OPEN_PATHS or is_logged_in(request):
        return await call_next(request)
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "PIN required"}, status_code=401)
    return RedirectResponse("/login", status_code=303)


def login_page(error: str = "", status: int = 200) -> HTMLResponse:
    shop = html.escape(os.getenv("SHOP_NAME", "Kirana Store"))
    msg = f'<p class="err">{html.escape(error)}</p>' if error else ""
    return HTMLResponse(f"""<!doctype html>
<html lang="hi"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Munim ji · Login</title>
<style>
  body {{ font-family: system-ui, sans-serif; background: #fff7ed; margin: 0;
         display: grid; place-items: center; min-height: 100vh; }}
  form {{ background: #fff; padding: 28px 24px; border-radius: 16px; width: min(320px, 88vw);
         box-shadow: 0 4px 20px rgba(0,0,0,.08); text-align: center; }}
  h1 {{ color: #c2410c; margin: 0 0 4px; font-size: 26px; }}
  p {{ color: #78716c; margin: 0 0 18px; }}
  input {{ font-size: 24px; letter-spacing: 6px; text-align: center; width: 100%;
          padding: 10px; border: 2px solid #fed7aa; border-radius: 10px; box-sizing: border-box; }}
  button {{ margin-top: 14px; width: 100%; padding: 12px; font-size: 18px; border: 0;
           border-radius: 10px; background: #c2410c; color: #fff; }}
  .err {{ color: #b91c1c; margin: 12px 0 0; }}
</style></head>
<body><form method="post" action="/login">
  <h1>मुनीम जी</h1><p>{shop} · दुकान का PIN डालें</p>
  <input name="pin" type="password" inputmode="numeric" autocomplete="current-password"
         placeholder="PIN" autofocus required>
  <button type="submit">खोलें / Open</button>{msg}
</form></body></html>""", status_code=status)


async def login_submit(request: Request):
    who = _client(request)
    if _too_many_failures(who):
        return login_page("बहुत बार गलत PIN। 10 मिनट बाद कोशिश करें। / Too many tries, wait 10 min.", 429)
    form = parse_qs((await request.body()).decode("utf-8", "replace"))
    pin = (form.get("pin") or [""])[0].strip()
    if not enabled() or not secrets.compare_digest(pin.encode(), shop_pin().encode()):
        _record_failure(who)
        return login_page("गलत PIN / Wrong PIN", 401)
    _failures.pop(who, None)
    response = RedirectResponse("/", status_code=303)
    secure = request.url.scheme == "https" or hosted()  # hosts serve HTTPS through their proxy
    response.set_cookie(COOKIE, _token(shop_pin()), max_age=COOKIE_DAYS * 86400,
                        httponly=True, samesite="lax", secure=secure)
    return response
