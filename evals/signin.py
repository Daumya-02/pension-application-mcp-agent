import base64, hashlib, os, re, secrets, subprocess, sys, urllib.parse
import requests

PORTAL = "http://localhost:8000"
REDIRECT = "http://localhost:9999/callback"   # never opened; only the code is read from it
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


from dotenv import dotenv_values

def _env(name, default=None):
    value = dotenv_values(os.path.join(ROOT, ".env")).get(name)
    return value if value is not None else default

def _latest_otp(mobile):
    out = subprocess.run(
        ["docker", "compose", "exec", "-T", "db", "psql", "-U", "sewasetu", "-d", "sewasetu",
         "-tAc", "SELECT code FROM otps WHERE mobile = '%s' ORDER BY id DESC LIMIT 1" % mobile],
        cwd=ROOT, capture_output=True, text=True, check=True)
    return out.stdout.strip()


def get_token(role, mobile=None, resource=PORTAL):
    s = requests.Session()
    client_id = s.post(PORTAL + "/oauth/register", json={
        "client_name": "eval-runner", "redirect_uris": [REDIRECT],
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"]}, timeout=10).json()["client_id"]

    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(12)
    page = s.get(PORTAL + "/oauth/authorize", params={
        "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT,
        "scope": role, "resource": PORTAL, "code_challenge": challenge,
        "code_challenge_method": "S256", "state": state}, timeout=10)
    login_url = page.url                       # the login page, carrying the request id (rid)

    if role == "citizen":
        s.post(login_url, data={"mobile": mobile}, timeout=10)     # sends the OTP
        s.post(login_url, data={"otp": _latest_otp(mobile)}, timeout=10)
    else:
        s.post(login_url, data={"username": _env("ADMIN_USERNAME"),
                                "password": _env("ADMIN_PASSWORD")}, timeout=10)

    query = urllib.parse.parse_qs(urllib.parse.urlparse(login_url).query)
    if "rid" not in query:
        raise RuntimeError("authorize did not reach the login page: HTTP %s at %s\n%s"
                           % (page.status_code, login_url, page.text[:300]))
    rid = query["rid"][0]
    r = s.post(PORTAL + "/oauth/consent", params={"rid": rid},
               data={"decision": "allow"}, allow_redirects=False, timeout=10)
    loc = r.headers.get("Location", "")
    code = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query).get("code", [None])[0]
    if not code:
        raise RuntimeError("no authorization code; redirect was: " + loc)

    tok = s.post(PORTAL + "/oauth/token", data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
        "client_id": client_id, "code_verifier": verifier}, timeout=10).json()
    return tok["access_token"]


if __name__ == "__main__":
    role = sys.argv[1] if len(sys.argv) > 1 else "citizen"
    mobile = sys.argv[2] if len(sys.argv) > 2 else None
    token = get_token(role, mobile)
    print("token obtained, length", len(token))
    endpoint = "/api/citizen/eligibility" if role == "citizen" else "/api/officer/applications"
    r = requests.get(PORTAL + endpoint, headers={"Authorization": "Bearer " + token}, timeout=10)
    print("portal call:", r.status_code)