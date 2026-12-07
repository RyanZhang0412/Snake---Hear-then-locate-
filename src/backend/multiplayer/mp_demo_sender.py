"""Send simulated Spoken Bond or Duel keyword controls to multiplayer_app.py in demo mode."""
import argparse
import json
from urllib.request import Request, urlopen


def post(base, path, payload):
    request = Request(base.rstrip("/") + path, data=json.dumps(payload).encode("utf-8"),
                      headers={"Content-Type": "application/json", "X-Array-UI": "local"})
    with urlopen(request, timeout=5) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    commands = parser.add_subparsers(dest="command", required=True)
    bond = commands.add_parser("bond", help="send one simultaneous Spoken Bond batch, e.g. p1=.02 p6=.02")
    bond.add_argument("players", nargs="+", metavar="PLAYER=RMS")
    keyword = commands.add_parser("keyword", help="steer the snake owning a unique keyword")
    keyword.add_argument("word")
    keyword.add_argument("--azimuth", type=float, default=90)
    keyword.add_argument("--elevation", type=float, default=0)
    commands.add_parser("reset", help="restart the game round, keeping registrations")
    args = parser.parse_args()
    if args.command == "reset":
        result = post(args.url, "/api/mp/reset", {})
    elif args.command == "bond":
        players = []
        try:
            for value in args.players:
                key, rms = value.split("=", 1)
                players.append({"player_id": key, "rms": float(rms)})
        except (ValueError, TypeError):
            parser.error("Use PLAYER=RMS, for example p1=.02 p6=.02")
        result = post(args.url, "/api/mp/demo", {"type": "bond", "players": players})
    else:
        result = post(args.url, "/api/mp/demo", {
            "type": "keyword", "keyword": args.word,
            "azimuth": args.azimuth, "elevation": args.elevation,
        })
    print(result["status"])


if __name__ == "__main__":
    main()
