"""Relay a local WorkBuddy/other MCP stdio session to a running StaffDeck instance."""

import argparse
import hmac
import http.client
import json
import os
import re
import secrets
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ENDPOINT = "/api/enterprise/shop-sync/mcp"
DISCOVERY_FILENAME = "shop-mcp-endpoint.json"
MAX_MESSAGE_BYTES = 32 * 1024
MAX_RESPONSE_BYTES = 1024 * 1024
HTTP_ERRORS = {
    401: "令牌无效或已撤销。请在 StaffDeck 的「MCP 接入」核对连接器，并确认配置指向同一个桌面实例。",
    403: "StaffDeck 拒绝了连接。请使用「MCP 接入」显示的本机地址。",
    404: "这个地址没有 StaffDeck MCP 接口。请更新桌面端，并从「MCP 接入」复制当前地址。",
}


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def discovery_proof(key, challenge):
    return hmac.digest(bytes.fromhex(key), ("staffdeck-mcp:" + challenge).encode("ascii"), "sha256").hex()


def desktop_request(path, line, headers):
    with path.open("rb") as stream:
        payload = stream.read(1025)
    descriptor = json.loads(payload) if len(payload) <= 1024 else None
    if not isinstance(descriptor, dict):
        raise ValueError("Invalid StaffDeck discovery file")
    port, key = descriptor.get("port"), descriptor.get("key")
    if type(port) is not int or not 1 <= port <= 65535 or not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{64}", key):
        raise ValueError("Invalid StaffDeck discovery address")
    challenge = secrets.token_hex(16)
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request("GET", ENDPOINT + "/discovery?challenge=" + challenge)
        reply = connection.getresponse()
        data = reply.read(513)
        if reply.status != 200 or len(data) > 512:
            raise ValueError("StaffDeck discovery probe failed")
        identity = json.loads(data)
        proof = identity.get("proof") if isinstance(identity, dict) else None
        if not isinstance(proof, str) or not hmac.compare_digest(proof, discovery_proof(key, challenge)):
            raise ValueError("StaffDeck discovery proof did not match")
        if connection.sock is None:
            raise ValueError("StaffDeck closed the discovery connection")
        # Keep the verified socket for the token-bearing request.
        connection.request("POST", ENDPOINT, body=line, headers=headers)
        reply = connection.getresponse()
        return reply.status, reply.read(MAX_RESPONSE_BYTES + 1)
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    address = parser.add_mutually_exclusive_group(required=True)
    address.add_argument("--url", help="MCP 地址，见 StaffDeck → 店铺采集 → MCP 接入")
    address.add_argument("--discovery-file", type=Path, help="由桌面端维护的本机连接描述文件")
    parser.add_argument("--token-file", type=Path, help="保存连接令牌的本机文件")
    options = parser.parse_args()
    if options.url:
        url = urlsplit(options.url)
        if (url.scheme not in {"http", "https"} or url.hostname not in {"127.0.0.1", "::1", "localhost"}
                or url.path != ENDPOINT or url.username or url.password or url.query or url.fragment):
            parser.error("请使用 StaffDeck 的本机 MCP 地址")
    try:
        token = options.token_file.read_text(encoding="utf-8-sig").strip() if options.token_file else os.environ.get("STAFFDECK_MCP_TOKEN", "")
    except (OSError, UnicodeError):
        parser.error("无法读取本机连接令牌文件")
    if not re.fullmatch(r"sdmcp_[A-Za-z0-9_-]{43}", token):
        parser.error("请设置有效的 STAFFDECK_MCP_TOKEN 或 --token-file")

    opener = build_opener(ProxyHandler({}), NoRedirects())
    headers = {
        "Authorization": "Bearer " + token, "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    while line := sys.stdin.buffer.readline(MAX_MESSAGE_BYTES + 1):
        if len(line) > MAX_MESSAGE_BYTES:
            print("MCP 消息过大。", file=sys.stderr)
            return 1
        if not line.strip():
            continue
        try:
            message = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeError, RecursionError):
            write_reply({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            continue
        try:
            if isinstance(message, dict) and message.get("method") == "initialize":
                headers.pop("MCP-Protocol-Version", None)
            if options.discovery_file:
                status, data = desktop_request(options.discovery_file, line, headers)
                if status not in {200, 202}:
                    raise HTTPError(ENDPOINT, status, "StaffDeck request failed", {}, None)
            else:
                with opener.open(Request(options.url, data=line, headers=headers), timeout=10) as reply:
                    status, data = reply.status, reply.read(MAX_RESPONSE_BYTES + 1)
            if status == 202:
                continue
            if len(data) > MAX_RESPONSE_BYTES:
                raise ValueError("Response exceeds the bridge limit")
            response = json.loads(data)
            if isinstance(message, dict) and message.get("method") == "initialize":
                version = response.get("result", {}).get("protocolVersion")
                if isinstance(version, str):
                    headers["MCP-Protocol-Version"] = version
            write_reply(response)
        except HTTPError as exc:
            error = HTTP_ERRORS.get(exc.code, f"StaffDeck MCP 返回 HTTP {exc.code}。")
            if isinstance(message, dict) and "id" in message:
                write_reply({"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32000, "message": error}})
        except (URLError, OSError, ValueError, http.client.HTTPException):
            if isinstance(message, dict) and "id" in message:
                error = ("无法确认本机 StaffDeck 实例。请启动桌面端，或从「MCP 接入」重新复制配置。"
                         if options.discovery_file else "无法联系 StaffDeck，请确认桌面端已启动且 MCP 地址正确。")
                write_reply({"jsonrpc": "2.0", "id": message["id"], "error": {
                    "code": -32000, "message": error,
                }})
    return 0


def write_reply(value):
    sys.stdout.buffer.write(json.dumps(value, ensure_ascii=False).encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    raise SystemExit(main())
