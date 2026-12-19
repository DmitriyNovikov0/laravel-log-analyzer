"""Allow running via `python -m laravel_log_analyzer`."""

from .main import main

if __name__ == "__main__":
    raise SystemExit(main())
