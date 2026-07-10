"""Run the AISIF conformance mock server.

    python -m conformance.mock_server [--host 127.0.0.1] [--port 8088]
"""

from __future__ import annotations

import argparse

from .server import make_server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8088)
    args = parser.parse_args()

    server = make_server(args.host, args.port)
    print(f"[aisif-conformance] mock server listening on http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
