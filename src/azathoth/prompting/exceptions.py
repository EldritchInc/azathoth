"""Exceptions raised while rendering context-aware prompts."""


class PromptingError(Exception):
    """Base exception for prompt construction failures."""


class PromptBindingError(PromptingError):
    """Base exception for unresolved prompt bindings."""


class PromptBindingEventNotFoundError(PromptBindingError):
    """Raised when a binding's required context event is unavailable."""


class PromptBindingFieldNotFoundError(PromptBindingError):
    """Raised when a required field is absent from a context event."""


class PromptBindingInputNotFoundError(PromptBindingError):
    """Raised when a binding's workflow step input was never bound."""


class PromptOutputFormatError(PromptingError):
    """Raised when a model reply does not have the prompt's declared output format."""


class ModelBindingMismatchError(PromptingError):
    """Raised when a model response conflicts with its configured binding."""


class ModelNotAllowedError(PromptingError):
    """Raised when a step would ask a model its run may not use (ADR 0168). Nothing is sent."""


class RestrictedInputRefusedError(PromptingError):
    """Raised when a step of a restricted run would send its prompt to a model that may not
    receive restricted input (ADR 0123). Nothing is sent.
    """
