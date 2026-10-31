import contextvars
import os
from mcp.server.transport_security import TransportSecuritySettings
import httpx
from mcp.server.fastmcp import FastMCP
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Route

PORTAL_URL = os.environ.get("PORTAL_URL", "http://app:8000")
PORTAL_PUBLIC = os.environ.get("PORTAL_PUBLIC_URL", "http://localhost:8000")
PUBLIC_BASE = os.environ.get("PUBLIC_BASE", "http://localhost:8102")
RESOURCE_URL = PUBLIC_BASE + "/mcp"
METADATA_URL = PUBLIC_BASE + "/.well-known/oauth-protected-resource"

_token = contextvars.ContextVar("token", default=None)

mcp = FastMCP("sewasetu-citizen", stateless_http=True,
              transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

def _portal_result(r):
    data = r.json() if r.content else {}
    if r.status_code >= 400:
        return {"ok": False, "status": r.status_code, **data}
    return {"ok": True, **data}


def _headers():
    return {"Authorization": "Bearer " + _token.get()}


@mcp.tool()
def list_pending_applications(status: str = "PENDING") -> dict:
    """List applications for review. Defaults to PENDING. Returns ID, application
    number, applicant name, block and submission time."""
    r = httpx.get(PORTAL_URL + "/api/officer/applications",
                  params={"status": status}, headers=_headers(), timeout=10)
    return _portal_result(r)


@mcp.tool()
def view_application(application_id: int) -> dict:
    """View the full details of one application, including its status and decision history."""
    r = httpx.get(PORTAL_URL + "/api/officer/applications/%d" % application_id,
                  headers=_headers(), timeout=10)
    return _portal_result(r)


@mcp.tool()
def decide_application(application_id: int, decision: str, note: str = "") -> dict:
    """Approve or reject a PENDING application. decision must be 'approve' or 'reject'.
    Only call this after the officer has explicitly confirmed the decision."""
    r = httpx.post(PORTAL_URL + "/api/officer/applications/%d/decision" % application_id,
                   json={"decision": decision, "note": note}, headers=_headers(), timeout=10)
    return _portal_result(r)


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
        "scopes_supported": ["officer"],
        "bearer_methods_supported": ["header"],
    })


app = mcp.streamable_http_app()
app.router.routes.append(
    Route("/.well-known/oauth-protected-resource", protected_resource))
app.add_middleware(RequireBearer)