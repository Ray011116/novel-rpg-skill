"""Optional local GM-only stdio MCP transport. Pin this process to one work."""

import json
import sys
from pathlib import Path

WORK = Path(sys.argv[1]).resolve()
PACK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACK / "scripts"))
from story import optional_resource, run

TOOLS = [
    {
        "name": "guide",
        "description": "Read the local installed NovelRPG guide or reference by relative path.",
        "inputSchema": {
            "type": "object",
            "properties": {"file": {"type": "string"}},
            "required": ["file"],
        },
    },
    {
        "name": "story",
        "description": "Run a NovelRPG command against the selected work. Use request object; see references/save.md.",
        "inputSchema": {
            "type": "object",
            "properties": {"request": {"type": "object", "additionalProperties": True}},
            "required": ["request"],
        },
    },
]


def process(method, params):
    if method == "initialize":
        return {
            "protocolVersion": params["protocolVersion"],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "noveltest", "version": "1"},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        error = False
        try:
            args = params["arguments"]
            if params["name"] == "guide":
                rel = args["file"]
                choices = ["SKILL.md"] + [
                    "references/" + p.name for p in (PACK / "references").glob("*.md")
                ]
                if rel == "references/adventures.md" and optional_resource(rel).is_file():
                    content = optional_resource(rel).read_text(encoding="utf-8")
                elif rel in choices:
                    content = (PACK / rel).read_text(encoding="utf-8")
                else:
                    raise ValueError("Select SKILL.md or a linked reference")
            elif params["name"] == "story":
                req = args["request"]
                if "to" in req:
                    name = req["to"]
                    if (
                        not isinstance(name, str)
                        or Path(name).name != name
                        or name in (".", "..")
                    ):
                        raise ValueError("Use an output filename only")
                    suffix = ".zip" if req["op"] == "backup" else ".md"
                    if Path(name).suffix.lower() != suffix or req["op"] not in (
                        "backup",
                        "export",
                    ):
                        raise ValueError("Use .zip for backup or .md for export")
                    out = WORK.parent / (WORK.name + "-exports")
                    out.mkdir(exist_ok=True)
                    req = dict(req, to=str(out / name))
                content = json.dumps(run(WORK, req), ensure_ascii=False)
            else:
                raise ValueError("Unknown tool")
        except Exception as exc:
            error = True
            content = str(exc)
        return {"content": [{"type": "text", "text": content}], "isError": error}
    raise ValueError("Unknown method")


for line in sys.stdin.buffer:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    response = {"jsonrpc": "2.0", "id": msg["id"]}
    try:
        response["result"] = process(msg["method"], msg.get("params", {}))
    except Exception as exc:
        response["error"] = {"code": -32601, "message": str(exc)}
    sys.stdout.buffer.write(json.dumps(response, ensure_ascii=True).encode() + b"\n")
    sys.stdout.buffer.flush()
