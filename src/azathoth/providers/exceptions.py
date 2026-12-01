"""Exceptions raised by language model providers."""


class ModelExecutionError(RuntimeError):
    """Base exception raised when model execution cannot proceed."""


class UnsupportedModelRequestError(ModelExecutionError):
    """Raised when a model request requires unsupported execution behavior."""


class PromptContentError(ModelExecutionError):
    """Raised when content a prompt shows cannot be given to its model (ADR 0115)."""


class ModelDiscoveryError(RuntimeError):
    """Raised when provider model discovery cannot complete."""


class ProviderSetupError(Exception):
    """Raised when a provider that is on is set up in a way that cannot be used (ADR 0143).

    Each provider's own errors of this kind derive from it, such as Bedrock
    without its extra or its region, so whoever reaches providers can stop
    on any of them without naming each.
    """
