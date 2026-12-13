"""Module entry point enabling `python -m app <command>` execution."""

import sys

from app.cli.main import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
