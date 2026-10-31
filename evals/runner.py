import asyncio
import sys

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from signin import get_token

SERVERS = {"citizen": "http://localhost:8101/mcp",
           "officer": "http://localhost:8102/mcp"}


async def _session(url, token):
    return streamablehttp_client(url, headers={"Authorization": "Bearer " + token})


async def list_tools(server, token):
    async with streamablehttp_client(SERVERS[server],
                                     headers={"Authorization": "Bearer " + token}) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return (await session.list_tools()).tools


async def call_tool(server, token, name, args):
    async with streamablehttp_client(SERVERS[server],
                                     headers={"Authorization": "Bearer " + token}) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(name, args)
            return result.content[0].text if result.content else ""


if __name__ == "__main__":
    server = sys.argv[1]
    mobile = sys.argv[2] if len(sys.argv) > 2 else None
    token = get_token(server, mobile, resource=SERVERS[server])
    tools = asyncio.run(list_tools(server, token))
    print("tools:", [t.name for t in tools])
    if server == "citizen":
        print("eligibility:", asyncio.run(call_tool(server, token, "check_eligibility", {})))