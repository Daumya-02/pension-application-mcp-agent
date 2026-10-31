import os
import time

import requests
from dotenv import dotenv_values

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_env = dotenv_values(os.path.join(ROOT, ".env"))

if "GEMINI_API_KEY" not in _env:
    raise RuntimeError("GEMINI_API_KEY is not set in .env")

BASE = "https://generativelanguage.googleapis.com/v1beta/openai"
KEY = _env["GEMINI_API_KEY"]
MODEL = _env.get("MODEL") or "gemini-3.8-flash"
ATTEMPTS = 4
RETRY_STATUS = (429, 500, 502, 503, 504)


class ProviderUnavailable(RuntimeError):
    """The model service did not answer after all retries."""


def chat(messages, tools=None):
    body = {"model": MODEL, "messages": messages}
    if tools:
        body["tools"] = tools
    for attempt in range(ATTEMPTS):
        try:
            r = requests.post(BASE + "/chat/completions", json=body,
                              headers={"Authorization": "Bearer " + KEY}, timeout=90)
        except requests.exceptions.RequestException:
            pass                      # timeout or connection error: retry
        else:
            if r.status_code not in RETRY_STATUS:
                r.raise_for_status()  # real errors, such as a wrong model name, still show
                return r.json()["choices"][0]["message"]
        time.sleep(5 * (attempt + 1))
    raise ProviderUnavailable("Gemini did not answer after %d attempts" % ATTEMPTS)