"""Relay a local WorkBuddy/other MCP stdio session to a running StaffDeck instance."""

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ENDPOINT = "/api/enterprise/shop-sync/mcp"
MAX_MESSAGE_BYTES = 32 * 1024


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="MCP 地址，见 StaffDeck → 店铺采集 → MCP 接入")
    parser.add_argument("--token-file", type=Path, help="保存连接令牌的本机文件")
    options = parser.parse_args()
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
            with opener.open(Request(options.url, data=line, headers=headers), timeout=10) as reply:
                if reply.status == 202:
                    continue
                data = reply.read(1024 * 1024 + 1)
                if len(data) > 1024 * 1024:
                    raise ValueError("Response exceeds the bridge limit")
                response = json.loads(data)
            if isinstance(message, dict) and message.get("method") == "initialize":
                version = response.get("result", {}).get("protocolVersion")
                if isinstance(version, str):
                    headers["MCP-Protocol-Version"] = version
            write_reply(response)
        except HTTPError as exc:
            error = "StaffDeck MCP 令牌无效或已撤销。" if exc.code == 401 else f"StaffDeck MCP 返回 HTTP {exc.code}。"
            if isinstance(message, dict) and "id" in message:
                write_reply({"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32000, "message": error}})
        except (URLError, OSError, ValueError):
            if isinstance(message, dict) and "id" in message:
                write_reply({"jsonrpc": "2.0", "id": message["id"], "error": {
                    "code": -32000, "message": "无法联系 StaffDeck，请确认桌面端已启动且 MCP 地址正确。",
                }})
    return 0


def write_reply(value):
    sys.stdout.buffer.write(json.dumps(value, ensure_ascii=False).encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    raise SystemExit(main())
