"""TEN Capital Investment Thesis Matcher.

A modular engine that scores how well a startup matches an investor's stated
investment thesis, and renders a one-page PDF plus a structured JSON record.

Environment loading happens here, before any submodule reads a setting, so every
entry point (CLI, Streamlit, tests, a future API) sees the same configuration.
"""

__version__ = "1.1.0"


def _load_environment() -> None:
    """Load the project's .env, if one exists.

    ``override=True`` makes the project file authoritative for local runs so a
    stale key left in the machine environment cannot silently shadow it. In
    production there is no .env file, so the platform's real environment
    variables (Railway service variables) are used unchanged.
    """
    try:
        from pathlib import Path

        from dotenv import load_dotenv

        env_file = Path(__file__).resolve().parent.parent / ".env"
        if env_file.exists():
            load_dotenv(env_file, override=True)
        else:
            load_dotenv(override=False)
    except Exception:  # pragma: no cover - dotenv is optional
        pass


_load_environment()

__all__ = ["__version__"]
