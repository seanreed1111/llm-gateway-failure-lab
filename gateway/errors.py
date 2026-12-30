"""Every way an ask can fail, and what each failure allows."""


class GatewayError(Exception):
    """The app sees one of these, never a provider's own error."""


class ProviderFailure(GatewayError):
    """Something went wrong at one provider. Another provider may still answer."""

    worth_retrying = True  # could the same request work in a moment?
    counts_against_health = True  # does it say the provider is unwell?
    maybe_billed = False  # could the provider have started work?

    def __init__(self, detail: str = "", retry_after: float | None = None):
        super().__init__(detail or type(self).__name__)
        self.retry_after = retry_after


class RateLimited(ProviderFailure):
    """429: we sent too much. The provider is fine."""

    counts_against_health = False


class AccountProblem(ProviderFailure):
    """A revoked key, an unpaid bill or a spend cap. A person has to fix it, but the backup has its own account."""

    worth_retrying = False
    counts_against_health = False


class Overloaded(ProviderFailure):
    """529 or 503: everyone is sending too much."""


class Broken(ProviderFailure):
    """500s, connections that never opened, and replies that make no sense."""


class ModelGone(ProviderFailure):
    """404: the model was retired, or the name is wrong."""

    worth_retrying = False


class CutOff(ProviderFailure):
    """The stream ended before the answer did."""

    maybe_billed = True


class TooSlow(ProviderFailure):
    """The model took too long. A second try would spend the rest of the deadline on the same slow model."""

    worth_retrying = False
    maybe_billed = True


class OutOfTime(ProviderFailure):
    """Our own deadline ran out. That isn't the model's fault."""

    worth_retrying = False
    counts_against_health = False
    maybe_billed = True


class Truncated(ProviderFailure):
    """The answer hit the output limit. The same request would hit it again."""

    worth_retrying = False
    counts_against_health = False


class ShapeMissed(ProviderFailure):
    """The provider says that the model never matched our schema. Trying again can work."""

    counts_against_health = False


class BreakerOpen(ProviderFailure):
    """We stopped asking this model for a while. Nothing was sent."""

    worth_retrying = False
    counts_against_health = False


class BadRequest(GatewayError):
    """400, 413 or 422: we built a bad request. No other provider will fix it."""


class Declined(GatewayError):
    """The model refused. This arrives with HTTP 200."""


class BudgetSpent(GatewayError):
    """The tenant's money for today is gone."""


class LedgerDown(GatewayError):
    """We can't tell what has been spent, so we don't spend."""


class TooBusy(GatewayError):
    """The tenant's own earlier asks took all the time."""


class CheckFailed(GatewayError):
    def __init__(self, problems: list[str]):
        super().__init__(f"{len(problems)} checks failed")
        self.problems = problems  # may quote the answer, so they stay out of the log


class Suspicious(GatewayError):
    """The answer looks steered by the customer's text."""
