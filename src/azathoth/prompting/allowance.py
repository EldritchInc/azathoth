"""Send nothing to a model the running step's run may not use (ADR 0168)."""

from azathoth.context import active_step_lineage
from azathoth.prompting.exceptions import ModelNotAllowedError


def require_allowed_model(
    identifier: str,
    *,
    decides: bool,
) -> None:
    """Refuse to ask a model the running step's run may not use, as a decision model if `decides`.

    A step of a run given the models it may use, as the wiki's judge and
    weigher are, sends its prompt only to a language model they name, and
    its input only to a decision model they name as one. A step of any other
    run, or no step, may ask any model.

    Raises:
        ModelNotAllowedError: The step's run may not use the model. Nothing
            is sent.
    """

    step = active_step_lineage()

    if step is None or step.models is None or step.models.allows(identifier, decides=decides):
        return

    raise ModelNotAllowedError(
        f"Step {step.step.step_id} sent nothing. {step.models.refusal(identifier, decides=decides)}"
    )


__all__ = ["require_allowed_model"]
