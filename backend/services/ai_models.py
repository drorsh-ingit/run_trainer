"""Which AI models the app offers."""

DEFAULT_MODEL = "claude-sonnet-5-5"
ALLOWED_MODELS = {
    "claude-opus-5-5",
    DEFAULT_MODEL,
    "claude-haiku-4-5-20251001",
    "gpt-4o",
    "gpt-4o-mini",
    "gpt-3.5-turbo",
}

# Models we used to offer. Saved plans (and browser tabs opened before an update) still name them.
_SUCCESSORS = {
    "claude-opus-5": "claude-opus-5-5",
    "claude-sonnet-4-6": "claude-sonnet-5-5",
}


def current_model(name: str | None) -> str:
    """The model to use for `name`: itself, its successor if retired, or the default if unset."""
    return _SUCCESSORS.get(name, name) if name else DEFAULT_MODEL
