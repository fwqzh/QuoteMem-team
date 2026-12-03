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
    """Import the provider exceptions lazily so helper imports stay lightweight."""
    global openai
    if openai is None:
        import openai
    return openai.RateLimitError, openai.APIConnectionError


def retry_delay(error, attempt, *, cap=RETRY_CAP_SECONDS):
    """Seconds to wait before retrying a transient provider error.

    ``attempt`` is zero based. A 429 uses a 15s exponential backoff; connection
    failures use a shorter linear backoff. Both are capped at ``cap`` seconds.
    """
    rate_limit, connection = _transient_errors()
    if isinstance(error, rate_limit):
        return min(cap, 15 * (2 ** attempt))
    if isinstance(error, connection):
        return min(cap, 10 + 5 * attempt)
    raise error


def call_with_retries(operation, *, attempts=RETRY_ATTEMPTS, cap=RETRY_CAP_SECONDS):
    """Run ``operation`` with bounded transient retries.

    The final failed attempt is re-raised without sleeping, preserving the
    provider's original exception. Only ``RateLimitError`` and
    ``APIConnectionError`` (including timeouts) are considered transient.
    """
    if type(attempts) is not int or attempts < 1:
        raise ValueError("attempts must be a positive integer")
    rate_limit, connection = _transient_errors()
    for attempt in range(attempts):
        try:
            return operation()
        except (rate_limit, connection) as error:
            if attempt + 1 >= attempts:
                raise
            time.sleep(retry_delay(error, attempt, cap=cap))
