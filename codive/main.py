"""CoDive CLI entrypoint alias."""

from nano_skydive.main import *  # noqa: F401,F403
from nano_skydive.main import main

if __name__ == "__main__":
    raise SystemExit(main())
