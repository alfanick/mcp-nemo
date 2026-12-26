"""Console entry point used by MCPProxy and by the desktop menu."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from .paths import Policy, absolute
from .selection import MAX_BYTES, publish


def self_test() -> int:
    from .server import server

    tools = asyncio.run(server.list_tools())
    path = Path("/example/Résumé 01.pdf")
    if absolute(path.as_uri()) != path or len(tools) != 12 or not all(t.annotations for t in tools):
        print("mcp-nemo self-test failed", file=sys.stderr)
        return 1
    print(f"mcp-nemo OK: {len(tools)} tools, Unicode file URI round-trip. Offline test only.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Local Nemo MCP server (default transport: stdio)")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--self-test", action="store_true", help="check tool schemas and URI handling offline"
    )
    modes.add_argument(
        "--send-selection",
        action="store_true",
        help="read a JSON array of paths or URIs from stdin",
    )
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if args.send_selection:
        try:
            raw = sys.stdin.buffer.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError("Selection exceeds 1 MiB")
            print(json.dumps(publish(Policy.load(), json.loads(raw))))
            return 0
        except (ValueError, OSError, RecursionError) as exc:
            print(f"Selection rejected: {exc}", file=sys.stderr)
            return 1

    from .server import server

    server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
