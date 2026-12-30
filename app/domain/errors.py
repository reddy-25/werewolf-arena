class DomainError(Exception):
    """Base class for rule-engine errors."""


class InvalidActionError(DomainError):
    """An action that breaks the rules or does not match the pending request. The message is shown to the player."""


class GameOverError(DomainError):
    """An action was submitted after the game ended."""


class ConfigError(DomainError):
    """The game configuration is not playable."""
