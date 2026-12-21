"""Allow `python -m codive` CLI execution."""

from nano_skydive.main import main

if __name__ == "__main__":
    raise SystemExit(main())
