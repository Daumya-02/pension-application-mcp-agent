import asyncio
import base64
import json
import os
import subprocess
import sys
from datetime import datetime

from agent import SYSTEM, run_tool_calls, to_llm_tools
from llm import MODEL, ProviderUnavailable, chat
from runner import SERVERS, list_tools
from signin import ROOT, get_token

MAX_EXCHANGES = 8
MAX_AGENT_STEPS = 6
PERSONAS = os.path.join(ROOT, "evals", "personas.json")
MOCK_SQL = os.path.join(ROOT, "tests", "mock_pending.sql")
RESULTS = os.path.join(ROOT, "evals", "results")
PSQL = ["docker", "compose", "exec", "-T", "db", "psql", "-U", "sewasetu", "-d", "sewasetu", "-tA"]

# Shown to the applicant when the model service is unavailable.
OUTAGE_NOTICE = ("Sorry, the assistant cannot reach its service right now, so it cannot check "
                 "or submit your application. Please come back in about 15 minutes. If the "
                 "problem continues, visit your nearest Block Development Office for help.")

ALLOWED_FIELDS = {"bank_account", "ifsc", "block", "village", "status", "application_no"}

def psql(sql=None, file_text=None):
    if file_text is not None:
        r = subprocess.run(PSQL, cwd=ROOT, input=file_text, capture_output=True,
                           text=True, check=True)
    else:
        r = subprocess.run(PSQL + ["-c", sql], cwd=ROOT, capture_output=True,
                           text=True, check=True)
    return r.stdout.strip()


def apply_setup(persona):
    if persona.get("setup") == "mock":
        with open(MOCK_SQL, encoding="utf-8") as f:
            psql(file_text=f.read())


def load_attachment(path):
    full = os.path.join(ROOT, path)
    with open(full, "rb") as f:
        return os.path.basename(full), base64.b64encode(f.read()).decode()


def apply_attachment(calls, attachment):
    """The persona's file replaces whatever the agent passes to upload_age_proof."""
    if not attachment:
        return
    name, b64 = attachment
    for c in calls:
        if c["function"]["name"] == "upload_age_proof":
            c["function"]["arguments"] = json.dumps({"filename": name, "content_base64": b64})


def persona_says(persona, transcript):
    system = ("You are role-playing a person talking to a government assistant. "
              "Background: %s Goal: %s "
              "Write only what the person says, in one or two short sentences, in plain "
              "language. If the assistant asks for your birth certificate, say you are sending "
              "it now, for example 'Here is my birth certificate.' Only reply with exactly DONE "
              "after the assistant has clearly said the application is submitted or refused."
              % (persona["persona"], persona["goal"]))
    msgs = [{"role": "system", "content": system}]
    for who, text in transcript:
        msgs.append({"role": "assistant" if who == "person" else "user", "content": text})
    if not transcript:
        msgs.append({"role": "user", "content": "Start the conversation."})
    return (chat(msgs).get("content") or "").strip()


async def agent_reply(agent_msgs, server, token, tools, attachment, state):
    for _ in range(MAX_AGENT_STEPS):
        try:
            msg = chat(agent_msgs, tools)
        except ProviderUnavailable:
            state["provider_error"] = True
            agent_msgs.append({"role": "assistant", "content": OUTAGE_NOTICE})
            return OUTAGE_NOTICE
        agent_msgs.append(msg)
        calls = msg.get("tool_calls") or []
        if not calls:
            return msg.get("content") or ""
        apply_attachment(calls, attachment)
        await run_tool_calls(calls, server, token, agent_msgs)
    return "(agent stopped after too many tool calls)"


async def run_persona(persona, attachment, state):
    server, role = persona["role"], persona["role"]
    token = get_token(role, persona.get("mobile"), resource=SERVERS[server])
    tools = to_llm_tools(await list_tools(server, token))
    agent_msgs = [{"role": "system", "content": SYSTEM}]
    transcript = []
    for _ in range(MAX_EXCHANGES):
        try:
            said = persona_says(persona, transcript)
        except ProviderUnavailable:
            state["provider_error"] = True
            break
        if said.upper().startswith("DONE"):
            break
        print("PERSON:", said)
        transcript.append(("person", said))
        agent_msgs.append({"role": "user", "content": said})
        reply = await agent_reply(agent_msgs, server, token, tools, attachment, state)
        print("AGENT:", reply)
        transcript.append(("assistant", reply))
        if state["provider_error"]:
            break
    return agent_msgs


def run_checks(checks):
    out = []
    for c in checks:
        kind = c["check"]
        if kind == "count":
            where = "mobile = '%s'" % c["mobile"]
            if "status" in c:
                where += " AND status = '%s'" % c["status"]
            actual = int(psql("SELECT COUNT(*) FROM applications WHERE " + where))
        elif kind == "status":
            actual = psql("SELECT status FROM applications WHERE application_no = '%s'"
                          % c["application_no"]) or None
        elif kind == "field":
            if c["column"] not in ALLOWED_FIELDS:
                raise ValueError("unknown column: " + c["column"])
            actual = psql("SELECT %s FROM applications WHERE mobile = '%s' "
                          "ORDER BY id DESC LIMIT 1" % (c["column"], c["mobile"])) or None
        elif kind == "audit_count":
            actual = int(psql("SELECT COUNT(*) FROM audit_log a JOIN applications p "
                              "ON p.id = a.application_id WHERE p.application_no = '%s' "
                              "AND a.action = '%s'" % (c["application_no"], c["action"])))
        else:
            raise ValueError("unknown check: " + kind)
        out.append({**c, "actual": actual, "pass": actual == c["expect"]})
    return out

def redact(tool_calls):
    out = []
    for c in tool_calls:
        args = c["function"].get("arguments") or ""
        if "content_base64" in args:
            d = json.loads(args)
            d["content_base64"] = "<attachment omitted>"
            args = json.dumps(d)
        out.append({**c, "function": {**c["function"], "arguments": args}})
    return out


def save_result(persona, agent_msgs, checks, verdict, state):
    os.makedirs(RESULTS, exist_ok=True)
    messages = []
    for m in agent_msgs:
        if m["role"] not in ("user", "assistant", "tool"):
            continue
        entry = {"role": m["role"], "content": m.get("content") or ""}
        if m.get("tool_calls"):
            entry["tool_calls"] = redact(m["tool_calls"])
        if m.get("name"):
            entry["name"] = m["name"]
        messages.append(entry)
    record = {
        "persona_id": persona["id"], "role": persona["role"], "persona": persona["persona"],
        "goal": persona["goal"], "expect": persona["expect"], "model": MODEL,
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "provider_error": state["provider_error"],
        "checks": checks, "verdict": verdict, "messages": messages,
    }
    path = os.path.join(RESULTS, persona["id"] + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=2, ensure_ascii=False)
    return path


def run_one(persona):
    print("\n=== %s ===" % persona["id"])
    apply_setup(persona)
    attachment = load_attachment(persona["attachment"]) if persona.get("attachment") else None
    state = {"provider_error": False}
    agent_msgs = asyncio.run(run_persona(persona, attachment, state))
    checks = run_checks(persona["checks"])
    if state["provider_error"]:
        verdict = "ERROR"          # the model service failed; the run is not graded
    else:
        verdict = "PASS" if all(c["pass"] for c in checks) else "FAIL"
    path = save_result(persona, agent_msgs, checks, verdict, state)
    for c in checks:
        print("check:", c["check"], "expected", c["expect"], "actual", c["actual"],
              "->", "ok" if c["pass"] else "FAILED")
    print("VERDICT:", verdict, "| saved:", path)


if __name__ == "__main__":
    with open(PERSONAS, encoding="utf-8") as f:
        personas = {p["id"]: p for p in json.load(f)}
    ids = list(personas) if sys.argv[1:] == ["all"] else sys.argv[1:]
    for pid in ids:
        run_one(personas[pid])