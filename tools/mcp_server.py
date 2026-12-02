#!/usr/bin/env python3
"""MCP stdio adapter for the authenticated War Agent API (Python stdlib only).

HF_WAR_URL=https://your-server  HF_WAR_AI_TOKEN=... python tools/mcp_server.py
Read-only by default; --allow-write enables preview/commit. stdout is JSON-RPC only.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

PREFIX = "/admin/api/ai"
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_MESSAGE = 1_000_000


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward an administrator token to a redirected origin.
        return None


class Client:
    def __init__(self, base: str, token: str, allow_write: bool = False, header: str = "X-AI-Token"):
        parsed = urllib.parse.urlsplit(base)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password
                or parsed.query or parsed.fragment or parsed.path not in ("", "/")):
            raise ValueError("HF_WAR_URL must be an http(s) origin with no credentials, path, query or fragment")
        if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError("Remote servers require HTTPS; HTTP is allowed only on loopback")
        if not token:
            raise ValueError("Set HF_WAR_AI_TOKEN (or HF_WAR_ADMIN_TOKEN) in the MCP process environment")
        self.base, self.token, self.allow_write = base.rstrip("/"), token, allow_write
        self.header = header
        self.opener = urllib.request.build_opener(NoRedirect())
        self.catalog: list[dict] | None = None

    def request(self, route: str, body: dict | None = None) -> tuple[int, dict]:
        req = urllib.request.Request(self.base + PREFIX + route,
                                     data=None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                     headers={self.header: self.token, "Accept": "application/json",
                                              "Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=30) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            with error:
                raw = error.read()
                try:
                    payload = json.loads(raw)
                except (ValueError, UnicodeError):
                    payload = {"error": f"HTTP {error.code}; non-JSON response"}
                return error.code, payload

    def tools(self) -> list[dict]:
        if self.catalog is None:
            status, body = self.request("/tools")
            if status != 200:
                raise ValueError(f"Agent API discovery failed (HTTP {status}); check server URL, version and token")
            self.catalog = [t for t in body["tools"] if self.allow_write or t.get("annotations", {}).get("readOnlyHint") is True]
        return self.catalog

    def call(self, name: str, arguments: dict) -> dict:
        if name not in {t["name"] for t in self.tools()}:
            return {"isError": True, "content": [{"type": "text", "text": "Unknown or disabled tool; writes require --allow-write."}]}
        status, body = self.request("/tools/" + name, arguments)
        return {"isError": status >= 400, "content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False)}]}


def rpc(client: Client, message: Any) -> dict | None:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return {"jsonrpc": "2.0", "id": message.get("id") if isinstance(message, dict) else None,
                "error": {"code": -32600, "message": "Invalid Request"}}
    if "id" not in message:
        return None  # initialized/cancelled notifications require no reply
    response = {"jsonrpc": "2.0", "id": message["id"]}
    method, params = message["method"], message.get("params", {})
    if not isinstance(params, dict):
        return {**response, "error": {"code": -32602, "message": "params must be an object"}}
    try:
        if method == "initialize":
            requested = params.get("protocolVersion")
            result = {"protocolVersion": requested if requested in PROTOCOLS else PROTOCOLS[0],
                      "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "hf-war-server", "version": "1.0.0"},
                      "instructions": "Read current state, preview changes, inspect warnings, then commit the returned planId only when the user's request authorizes that change."}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": client.tools()}
        elif method == "tools/call":
            if not isinstance(params.get("name"), str) or not isinstance(params.get("arguments", {}), dict):
                return {**response, "error": {"code": -32602, "message": "name must be a string and arguments an object"}}
            result = client.call(params["name"], params.get("arguments", {}))
        else:
            return {**response, "error": {"code": -32601, "message": "Method not found"}}
        return {**response, "result": result}
    except (OSError, ValueError, KeyError) as error:
        # Avoid echoing environment credentials, HTTP headers or arbitrary server content.
        text = f"Agent API unavailable ({type(error).__name__}); check URL, server version, token and connectivity."
        if method == "tools/call":
            return {**response, "result": {"isError": True, "content": [{"type": "text", "text": text}]}}
        return {**response, "error": {"code": -32603, "message": text}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("HF_WAR_URL", "http://127.0.0.1:5093"))
    parser.add_argument("--allow-write", action="store_true", help="Expose preview_changes and commit_changes")
    args = parser.parse_args(argv)
    try:
        token = os.environ.get("HF_WAR_AI_TOKEN", "")
        client = Client(args.url, token or os.environ.get("HF_WAR_ADMIN_TOKEN", ""), args.allow_write,
                        header="X-AI-Token" if token else "X-Admin-Token")
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    while True:
        raw = sys.stdin.buffer.readline(MAX_MESSAGE + 1)
        if not raw:
            return 0
        if len(raw) > MAX_MESSAGE:
            print("MCP request exceeds 1 MB", file=sys.stderr)
            return 2
        try:
            result = rpc(client, json.loads(raw))
        except (ValueError, RecursionError):
            result = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if result is not None:
            sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8") + b"\n")
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    raise SystemExit(main())
