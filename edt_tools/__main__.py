"""Allow executing `python3 -m edt_tools ...` directly."""

from .cli import main

if __name__ == "__main__":
  raise SystemExit(main())
