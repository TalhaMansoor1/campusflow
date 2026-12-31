"""Command-line presentation layer.

Usage:
    python3 -m campusflow demo
    python3 -m campusflow serve [--host H] [--port P] [--db campusflow.db]
    python3 -m campusflow resources
    python3 -m campusflow analytics
"""
from __future__ import annotations

import argparse
import json

from .app import build_app, demo_scenario, seed_demo
from .repositories import RepositorySet


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="campusflow",
                                     description="CampusFlow booking platform")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("demo", help="run the scripted end-to-end scenario")
    serve = sub.add_parser("serve", help="start the REST API + web UI")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--db", default=None,
                       help="SQLite file for persistence (default: in-memory)")
    serve.add_argument("--seed", action="store_true",
                       help="seed demo users/resources before serving")
    sub.add_parser("resources", help="list seeded demo resources")
    sub.add_parser("analytics", help="print demo usage analytics")
    args = parser.parse_args(argv)

    if args.command == "demo":
        for line in demo_scenario(build_app()):
            print(line)
        return 0
    if args.command == "resources":
        app = build_app()
        seed_demo(app)
        for resource in app.resources.list_resources():
            print(f"{resource.id}  {resource.name}  "
                  f"[{resource.resource_type.value}]  {resource.describe()}")
        return 0
    if args.command == "analytics":
        app = build_app()
        demo_scenario(app)
        print(json.dumps(app.analytics.summary(), indent=2))
        return 0
    if args.command == "serve":
        from .api import make_server
        repos = RepositorySet.sqlite(args.db) if args.db else None
        app = build_app(repos)
        if args.seed and not app.resources.list_resources():
            seed_demo(app)
        server = make_server(app, args.host, args.port)
        print(f"CampusFlow listening on http://{args.host}:{args.port} "
              f"(Ctrl+C to stop)")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")
        finally:
            server.server_close()
        return 0
    return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
