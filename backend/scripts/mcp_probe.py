#!/usr/bin/env python3
"""Reusable Streamable HTTP MCP probe CLI for Octopus and Superset.

Correctly handles multi-frame SSE streams (skipping notifications/message frames).
Usage:
    uv run python scripts/mcp_probe.py --url http://localhost:8000/mcp/ --token oct_... list-tools
    uv run python scripts/mcp_probe.py --url http://localhost:5008/mcp --token <jwt> call list_datasets '{"request": {}}'
"""

import argparse
import json
import sys
from typing import Any

import httpx


def parse_mcp_response(resp: httpx.Response) -> dict[str, Any]:
    ctype = resp.headers.get("content-type", "")
    if "text/event-stream" in ctype:
        last: dict[str, Any] = {}
        for line in resp.text.splitlines():
            if line.startswith("data:"):
                obj = json.loads(line[5:].strip())
                if "result" in obj or "error" in obj:
                    return obj
                last = obj
        return last
    return resp.json() if resp.content else {}


def call_jsonrpc(
    client: httpx.Client,
    url: str,
    token: str,
    method: str,
    params: dict[str, Any],
    *,
    session_id: str | None = None,
    req_id: int | None = 1,
) -> tuple[dict[str, Any], str | None]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if session_id:
        headers["mcp-session-id"] = session_id
    body: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params}
    if req_id is not None:
        body["id"] = req_id
    resp = client.post(url, headers=headers, json=body)
    resp.raise_for_status()
    return parse_mcp_response(resp), resp.headers.get("mcp-session-id")


def main() -> int:
    parser = argparse.ArgumentParser(description="Streamable HTTP MCP probe CLI")
    parser.add_argument("--url", required=True, help="MCP endpoint URL")
    parser.add_argument("--token", required=True, help="Bearer token")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list-tools")
    call_p = sub.add_parser("call")
    call_p.add_argument("tool_name")
    call_p.add_argument("arguments_json", nargs="?", default="{}")
    args = parser.parse_args()

    with httpx.Client(timeout=30.0) as client:
        _, sid = call_jsonrpc(
            client,
            args.url,
            args.token,
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "octopus-mcp-probe", "version": "1.0"},
            },
            req_id=1,
        )
        call_jsonrpc(client, args.url, args.token, "notifications/initialized", {}, session_id=sid, req_id=None)

        if args.cmd == "list-tools":
            res, _ = call_jsonrpc(client, args.url, args.token, "tools/list", {}, session_id=sid, req_id=2)
            tools = (res.get("result") or {}).get("tools") or []
            print(json.dumps([t["name"] for t in tools], ensure_ascii=False, indent=2))
            return 0

        tool_args = json.loads(args.arguments_json)
        res, _ = call_jsonrpc(
            client,
            args.url,
            args.token,
            "tools/call",
            {"name": args.tool_name, "arguments": tool_args},
            session_id=sid,
            req_id=3,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0


if __name__ == "__main__":
    sys.exit(main())
