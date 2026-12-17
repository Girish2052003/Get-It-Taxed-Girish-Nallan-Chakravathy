"""Model Context Protocol tools for a user-selected, local audit.

The MCP wire is deliberately separate from the desktop's private RPC. No
client-supplied method, filename, mode or setting is forwarded to the engine.
"""
from __future__ import annotations

import json
import sys
import threading

from . import __version__
from .config import unique_fields
from .diagnostics import _run_id
from .mcp_workspace import ToolError, Workspace
from .stdio_transport import isolated_protocol_input

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
PREFIX = "io.modelcontextprotocol/"
SERVER = {"name": "get-it-taxed", "version": __version__}
CAPABILITIES = {"tools": {"listChanged": False}}
MAX_LINE = 64 * 1024
INSTRUCTIONS = ("Run only the audit selected on this computer. Check status until active is false. "
                "Report any unverified cells or issues. Never treat a review workbook as a filled template.")
OPERATIONS = {
    "info": "Check the selected local folders and get a redacted issue summary for a recent matching desktop audit.",
    "start": "Start a new offline audit with the selected template and source folder. Store a new result on this computer.",
    "status": "Check progress for an audit started on this connection.",
    "results": "List Excel outputs in the returned folder under the chosen output location. Offset counts files.",
    "diagnostics": "Get issue counts and troubleshooting steps without client names, workbook values or raw logs.",
    "cancel": "Stop this connection's active audit. Ask the user before cancelling.",
    "read": "Transfer a generated workbook to the client. May contain confidential data. Use only with user permission. "
            "Decode each base64 block, append in order and pass next_offset as the byte offset until null.",
}


def _tools(share):
    tools = {}
    for operation, description in OPERATIONS.items():
        if operation == "read" and not share:
            continue
        name = "get_it_taxed_" + operation
        fields = {}
        if operation not in {"info", "start"}:
            fields["run_id"] = {"type": "string", "pattern": "^[a-f0-9]{32}$"}
        if operation == "read":
            fields["artifact_id"] = {"type": "integer", "minimum": 0}
        required = list(fields)
        if operation in {"read", "results"}:
            fields["offset"] = {"type": "integer", "minimum": 0}
        tools[name] = {"name": name, "description": description,
                       "inputSchema": {"type": "object", "properties": fields, "required": required,
                                       "additionalProperties": False},
                       "annotations": {"readOnlyHint": operation not in {"start", "cancel"},
                                       "destructiveHint": operation == "cancel",
                                       "idempotentHint": operation != "start", "openWorldHint": False}}
    return tools


def _error(identity, code, message, **data):
    return {"jsonrpc": "2.0", "id": identity,
            "error": {"code": code, "message": message, **({"data": data} if data else {})}}


def _tool_error(message):
    return {"isError": True, "content": [{"type": "text", "text": message}]}


class AuditMCP:
    def __init__(self, template, source, output, data_dir, share_results=False, first_row_headings=False):
        self.workspace = Workspace(template, source, output, data_dir, share_results, first_row_headings)
        self.tools = _tools(self.workspace.share_results)
        self.instructions = INSTRUCTIONS
        self._legacy = None
        self._ready = False
        self._lock = threading.Lock()
        self._closed = False

    def close(self):
        with self._lock:
            if not self._closed:
                self._closed = True
                self.workspace.close()

    def handle(self, message):
        with self._lock:
            return self._handle(message)

    def _handle(self, message):
        if (not isinstance(message, dict) or message.get("jsonrpc") != "2.0"
                or not isinstance(message.get("method"), str)):
            return _error(None, -32600, "Invalid Request")
        method = message["method"]
        if "id" not in message:
            if method == "notifications/initialized" and self._legacy:
                self._ready = True
            return None  # A notification must never start work or receive a response.
        identity = message["id"]
        if type(identity) not in (int, str) or set(message) - {"id", "method", "params", "jsonrpc"}:
            return _error(None, -32600, "Invalid Request")
        if self._closed:
            return _error(identity, -32603, "This connection is closed.")
        params = message.get("params", {})
        invalid = _error(identity, -32602, "Invalid params")
        if not isinstance(params, dict) or not isinstance(params.get("_meta", {}), dict):
            return invalid
        meta = params.get("_meta", {})
        modern = PREFIX + "protocolVersion" in meta
        if modern:
            version = meta[PREFIX + "protocolVersion"]
            if not isinstance(version, str):
                return invalid
            if version != MODERN:
                return _error(identity, -32022, "Unsupported protocol version",
                              supported=[MODERN, *LEGACY], requested=version)
            if not isinstance(meta.get(PREFIX + "clientCapabilities"), dict):
                return invalid
            if PREFIX + "clientInfo" in meta:
                client = meta[PREFIX + "clientInfo"]
                if (not isinstance(client, dict) or not isinstance(client.get("name"), str)
                        or not isinstance(client.get("version"), str)):
                    return invalid
        elif method == "server/discover" or PREFIX + "clientCapabilities" in meta:
            return invalid
        elif method == "initialize":
            version = params.get("protocolVersion")
            if (not isinstance(version, str) or not isinstance(params.get("clientInfo"), dict)
                    or not isinstance(params.get("capabilities"), dict)):
                return invalid
            self._legacy = version if version in LEGACY else LEGACY[0]
            self._ready = False
            return {"jsonrpc": "2.0", "id": identity,
                    "result": {"protocolVersion": self._legacy, "serverInfo": SERVER,
                               "capabilities": CAPABILITIES, "instructions": self.instructions}}
        elif not self._ready and method != "ping":
            return _error(identity, -32602, "Initialize this connection or include MCP request metadata.")
        if method == "ping":
            result = {}
        elif modern and method == "server/discover":
            result = {"supportedVersions": [MODERN, *LEGACY], "capabilities": CAPABILITIES,
                      "instructions": self.instructions}
        elif method == "tools/list":
            if set(params) - {"_meta", "cursor"} or params.get("cursor") is not None:
                return invalid
            result = {"tools": list(self.tools.values())}
        elif method == "tools/call":
            name = params.get("name")
            if not isinstance(name, str) or name not in self.tools or set(params) - {"name", "arguments", "_meta"}:
                return invalid
            result = self._call(name, params.get("arguments", {}))
        else:
            return _error(identity, -32601, "Method not found")
        if modern:
            result = {**result, "resultType": "complete", "_meta": {PREFIX + "serverInfo": SERVER}}
        return {"jsonrpc": "2.0", "id": identity, "result": result}

    def _call(self, name, args):
        schema = self.tools[name]["inputSchema"]
        if (not isinstance(args, dict) or set(args) - schema["properties"].keys()
                or not set(schema["required"]).issubset(args)
                or ("run_id" in args and not _run_id(args["run_id"]))
                or any(type(args[k]) is not int or args[k] < 0 for k in ("artifact_id", "offset") if k in args)):
            return _tool_error("Use only the arguments in this tool's schema.")
        try:
            payload = self.workspace.call(name.removeprefix("get_it_taxed_"), args)
            return {"isError": False, "structuredContent": payload,
                    "content": [{"type": "text", "text": json.dumps(payload, allow_nan=False)}]}
        except ToolError as exc:
            return _tool_error(str(exc))
        except Exception:
            # Paths, providers, source names and workbook text may appear in exceptions.
            return _tool_error("Could not complete the local action. Check the selection and file permissions in Get It Taxed.")


def _reject_constant(_):
    raise ValueError("Non-finite number")


def _stdio(server, reader, writer):
    while line := reader.readline(MAX_LINE + 1):
        try:
            if len(line) > MAX_LINE:
                while line and not line.endswith(b"\n"):
                    line = reader.readline(MAX_LINE + 1)
                raise ValueError("Input too long")
            message = json.loads(line.decode("utf-8"), object_pairs_hook=unique_fields, parse_constant=_reject_constant)
        except (ValueError, RecursionError):
            response = _error(None, -32700, "Parse error")
        else:
            response = server.handle(message)
        if response is not None:
            writer.write(json.dumps(response, allow_nan=False, separators=(",", ":")).encode("utf-8") + b"\n")
            writer.flush()


def serve(template, source, output, data_dir, share_results=False, first_row_headings=False):
    with isolated_protocol_input(sys.stdin) as wire:
        try:
            server = AuditMCP(template, source, output, data_dir, share_results, first_row_headings)
        except (OSError, ValueError, ToolError):
            print("Check the selected local folders and template.", file=sys.stderr)
            return 2
        try:
            from .plugin_maintenance import plugin_input
            with plugin_input(wire.buffer) as reader:
                _stdio(server, reader, sys.stdout.buffer)
        except BrokenPipeError:
            pass
        finally:
            server.close()
    return 0
