import asyncio
import json
import sys

from llm import chat
from runner import SERVERS, call_tool, list_tools
from signin import get_token

MAX_TURNS = 6

SYSTEM = ("You help citizens with the Sewa Setu Old Age Pension. Use the tools to look up "
          "facts. Never guess an application status or eligibility. Follow these steps in "
          "order: 1) collect every detail from the person, 2) read back the full list and ask "
          "'Is this correct?', 3) stop and wait for the person's reply, 4) only after a clear "
          "yes, upload the age proof and submit. If the person changes any detail while you "
          "read it back, update it and read the whole list back again. Never invent a value "
          "such as a block, bank account, IFSC, or date of birth. Do not change anything "
          "unless the person clearly asks you to.")

def _clean(schema):
    """Gemini rejects some JSON Schema keys that MCP adds; strip them."""
    if isinstance(schema, dict):
        return {k: _clean(v) for k, v in schema.items()
                if k not in ("$schema", "title", "additionalProperties")}
    if isinstance(schema, list):
        return [_clean(v) for v in schema]
    return schema


def to_llm_tools(tools):
    return [{"type": "function", "function": {
                "name": t.name,
                "description": t.description or "",
                "parameters": _clean(t.inputSchema)}} for t in tools]


async def run_tool_calls(calls, server, token, messages):
    for c in calls:
        name = c["function"]["name"]
        args = json.loads(c["function"].get("arguments") or "{}")
        print("  tool call:", name, args)
        result = await call_tool(server, token, name, args)
        print("  tool result:", result[:200])
        messages.append({"role": "tool", "tool_call_id": c["id"], "content": result})


async def ask(server, mobile, question):
    token = get_token(server, mobile, resource=SERVERS[server])
    tools = to_llm_tools(await list_tools(server, token))
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": question}]
    for _ in range(MAX_TURNS):
        msg = chat(messages, tools)
        messages.append(msg)
        calls = msg.get("tool_calls") or []
        if not calls:
            return messages
        await run_tool_calls(calls, server, token, messages)
    return messages


if __name__ == "__main__":
    server, mobile, question = sys.argv[1], sys.argv[2], " ".join(sys.argv[3:])
    history = asyncio.run(ask(server, mobile, question))
    print("\nANSWER:", history[-1].get("content") or "")