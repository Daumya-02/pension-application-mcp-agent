import base64, hashlib, json, secrets, sys, urllib.parse
import requests
import jwt

BASE = "http://localhost:8000"
REDIRECT = "http://localhost:9999/callback"
SCOPE = sys.argv[1] if len(sys.argv) > 1 else "citizen"  # "citizen" or "officer"

# 1. Register a test client
reg = requests.post(f"{BASE}/oauth/register", json={
    "client_name": "oauth-check",
    "redirect_uris": [REDIRECT],
    "token_endpoint_auth_method": "none",
    "grant_types": ["authorization_code", "refresh_token"],
    "response_types": ["code"],
}, timeout=10)
print("register:", reg.status_code, reg.text)
reg.raise_for_status()
client_id = reg.json()["client_id"]

# 2. PKCE values and sign-in link
verifier = secrets.token_urlsafe(48)
challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
state = secrets.token_urlsafe(16)
params = {
    "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT,
    "scope": SCOPE, "resource": BASE, "code_challenge": challenge,
    "code_challenge_method": "S256", "state": state,
}
print("\nOpen this link in your browser and sign in:\n" + f"{BASE}/oauth/authorize?" + urllib.parse.urlencode(params))
print("\nAfter you approve, the browser shows an error page. That's expected.")
callback = input("Paste the full address-bar URL here: ").strip()

# 3. Exchange the code for tokens
q = urllib.parse.parse_qs(urllib.parse.urlparse(callback).query)
assert q.get("state", [""])[0] == state, "state mismatch"
tok = requests.post(f"{BASE}/oauth/token", data={
    "grant_type": "authorization_code", "code": q["code"][0],
    "redirect_uri": REDIRECT, "client_id": client_id, "code_verifier": verifier,
}, timeout=10)
print("token:", tok.status_code, tok.text[:300])
tok.raise_for_status()
access = tok.json()["access_token"]

# 4. Verify the token against the portal's public keys
key = jwt.PyJWKClient(f"{BASE}/.well-known/jwks.json").get_signing_key_from_jwt(access).key
claims = jwt.decode(access, key, algorithms=["RS256"], audience=BASE, issuer=BASE)
print("\nVERIFIED. Claims:")
print(json.dumps(claims, indent=2))

open("token.txt", "w").write(access)