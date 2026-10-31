import contextvars
import os
import base64
from mcp.server.transport_security import TransportSecuritySettings

import httpx
from mcp.server.fastmcp import FastMCP
from starlette.responses import JSONResponse

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.routing import Route

PORTAL_URL = os.environ.get("PORTAL_URL", "http://app:8000")          # inside Docker
PORTAL_PUBLIC = os.environ.get("PORTAL_PUBLIC_URL", "http://localhost:8000")
PUBLIC_BASE = os.environ.get("PUBLIC_BASE", "http://localhost:8101")
RESOURCE_URL = PUBLIC_BASE + "/mcp"
METADATA_URL = PUBLIC_BASE + "/.well-known/oauth-protected-resource"

_token = contextvars.ContextVar("token", default=None)

mcp = FastMCP("sewasetu-citizen", stateless_http=True,
              transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

@mcp.tool()
def check_eligibility() -> dict:
    """Check whether the signed-in citizen can apply for the Old Age Pension now.
    Returns whether the application window is open, hours remaining, any existing
    application, and the eligibility rules."""
    r = httpx.get(PORTAL_URL + "/api/citizen/eligibility", timeout=10,
                  headers={"Authorization": "Bearer " + _token.get()})
    return r.json()

class RequireBearer(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.url.path == "/mcp":
            auth = request.headers.get("authorization", "")
            if not auth.lower().startswith("bearer "):
                return JSONResponse(
                    {"error": "unauthorized"}, status_code=401,
                    headers={"WWW-Authenticate":
                             'Bearer resource_metadata="%s"' % METADATA_URL})
            reset = _token.set(auth[7:])
            try:
                return await call_next(request)
            finally:
                _token.reset(reset)
        return await call_next(request)


async def protected_resource(request):
    return JSONResponse({
        "resource": RESOURCE_URL,
        "authorization_servers": [PORTAL_PUBLIC],
        "scopes_supported": ["citizen"],
        "bearer_methods_supported": ["header"],
    })
    
def _portal_result(r):
    data = r.json() if r.content else {}
    if r.status_code >= 400:
        return {"ok": False, "status": r.status_code, **data}
    return {"ok": True, **data}


@mcp.tool()
def upload_age_proof(filename: str, content_base64: str) -> dict:
    """Upload the applicant's age proof (JPG, PNG or PDF, up to 5 MB).
    Pass the file contents as base64. Returns a doc_ref for submit_application."""
    raw = base64.b64decode(content_base64)
    r = httpx.post(PORTAL_URL + "/api/citizen/age-proof",
                   headers={"Authorization": "Bearer " + _token.get()},
                   files={"document": (filename, raw)}, timeout=30)
    return _portal_result(r)


@mcp.tool()
def submit_application(applicant_name: str, dob: str, gender: str,
                       marital_status: str, village: str, block: str,
                       bank_account: str, ifsc: str, doc_ref: str,
                       husband_name: str = "") -> dict:
    """Submit the pension application for the signed-in citizen.
    dob is DD/MM/YYYY. doc_ref comes from upload_age_proof.
    Only call this after the citizen has confirmed every detail."""
    body = {"applicant_name": applicant_name, "dob": dob, "gender": gender,
            "marital_status": marital_status, "husband_name": husband_name,
            "village": village, "block": block, "bank_account": bank_account,
            "ifsc": ifsc, "doc_ref": doc_ref}
    r = httpx.post(PORTAL_URL + "/api/citizen/applications",
                   headers={"Authorization": "Bearer " + _token.get()},
                   json=body, timeout=30)
    return _portal_result(r)

@mcp.tool()
def get_application_status() -> dict:
    """List the signed-in citizen's applications with their current status."""
    r = httpx.get(PORTAL_URL + "/api/citizen/applications",
                  headers={"Authorization": "Bearer " + _token.get()}, timeout=10)
    return _portal_result(r)


@mcp.tool()
def withdraw_application(application_id: int) -> dict:
    """Withdraw one of the citizen's PENDING applications so they can apply afresh.
    Only call this after the citizen has explicitly confirmed they want to withdraw."""
    r = httpx.post(PORTAL_URL + "/api/citizen/applications/%d/withdraw" % application_id,
                   headers={"Authorization": "Bearer " + _token.get()}, timeout=10)
    return _portal_result(r)

app = mcp.streamable_http_app()
app.router.routes.append(
    Route("/.well-known/oauth-protected-resource", protected_resource))
app.add_middleware(RequireBearer)