"""Bounded retries for transient model-provider failures.

The benchmark runners disable the OpenAI SDK's own retries (``max_retries=0``)
and use this single helper so a rate limit or a dropped connection is retried
once, here, rather than by both the SDK and the caller. Permanent failures are
never caught: they propagate immediately with their original type and message.
"""

import time

try:  # Keep helper-only imports usable in offline test environments.
    import openai
except ImportError:  # pragma: no cover - exercised when the optional client is absent
    openai = None


RETRY_ATTEMPTS = 9
RETRY_CAP_SECONDS = 300


def _transient_errors():
    """Import the provider exceptions lazily so helper imports stay lightweight.

    The returned tuple is ``(rate_limit, connection, server_error)``. Callers
    may keep patching this helper with the older two-item form; the retry
    helpers below tolerate a missing third item so a provider SDK that does
    not expose ``InternalServerError`` still fails closed to the two known
    transient classes.
    """
    global openai
    if openai is None:
        import openai
    server_error = getattr(openai, "InternalServerError", None)
    if server_error is None:
        return openai.RateLimitError, openai.APIConnectionError
    return openai.RateLimitError, openai.APIConnectionError, server_error


def retry_delay(error, attempt, *, cap=RETRY_CAP_SECONDS):
    """Seconds to wait before retrying a transient provider error.

    ``attempt`` is zero based. A 429 uses a 15s exponential backoff. Dropped
    connections and SDK 5xx ``InternalServerError`` responses share the same
    linear ``10 + 5 * attempt`` delay, so a gateway 504 does not abort a long
    run. Both classes are capped at ``cap`` seconds. Permanent errors are
    re-raised unchanged and are never retried.
    """
    errors = _transient_errors()
    rate_limit, connection = errors[0], errors[1]
    linear = tuple(candidate for candidate in errors[1:3] if isinstance(candidate, type))
    if isinstance(error, rate_limit):
        return min(cap, 15 * (2 ** attempt))
    if isinstance(error, linear):
        return min(cap, 10 + 5 * attempt)
    raise error


def call_with_retries(operation, *, attempts=RETRY_ATTEMPTS, cap=RETRY_CAP_SECONDS):
    """Run ``operation`` with bounded transient retries.

    The final failed attempt is re-raised without sleeping, preserving the
    provider's original exception. Only ``RateLimitError``,
    ``APIConnectionError`` (including timeouts) and the SDK's
    ``InternalServerError`` (HTTP 5xx) are considered transient. Any other
    exception is a permanent error and propagates without a sleep.
    """
    if type(attempts) is not int or attempts < 1:
        raise ValueError("attempts must be a positive integer")
    errors = _transient_errors()
    transient = tuple(error for error in errors[:3] if isinstance(error, type))
    for attempt in range(attempts):
        try:
            return operation()
        except transient as error:
            if attempt + 1 >= attempts:
                raise
            time.sleep(retry_delay(error, attempt, cap=cap))
