"""Compatibility launcher for backend.multiplayer_app (run: cd src && python multiplayer_app.py)."""
from backend.multiplayer_app import *  # noqa: F401,F403
from backend.multiplayer_app import _ClapTap, main

if __name__ == "__main__":
    main()
