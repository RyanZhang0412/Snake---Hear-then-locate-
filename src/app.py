"""Compatibility launcher for backend.app (run: cd src && python app.py)."""
from backend.app import *  # noqa: F401,F403
from backend.app import main

if __name__ == "__main__":
    main()
