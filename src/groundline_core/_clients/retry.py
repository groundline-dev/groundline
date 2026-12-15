"""Provider-neutral outage scheduling with cancellable elapsed budgets."""

import asyncio
import logging
import random as randomness
import time
from collections.abc import Awaitable, Callable

from groundline_core._core.deadline import raise_if_cancelling
from groundline_core._core.deadline import remaining as evaluation_remaining
from groundline_core._core.errors import ModelTimeoutError

logger = logging.getLogger("groundline.retry")


async def retry_call[T](
    operation: Callable[[], Awaitable[T]],
    *,
    decide: Callable[[Exception], tuple[bool, float | None]],
    max_attempts: int,
    budget_seconds: float,
    base_seconds: float,
    cap_seconds: float,
    remaining: Callable[[], float] = evaluation_remaining,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    random: Callable[[], float] = randomness.random,
) -> T:
    """Retry transient failures within the attempt and elapsed-time limits.

    If backoff or a provider's minimum wait cannot fit the remaining allowance,
    stop immediately with the original error, without sleeping or another call.
    Actual allowance expiry raises ModelTimeoutError; cancellation propagates.
    """
    end = clock() + budget_seconds

    def allowance() -> float:
        return min(end - clock(), remaining())

    delay_cap = min(base_seconds, cap_seconds)
    for attempt in range(max_attempts):
        if allowance() <= 0:
            raise ModelTimeoutError("retry")
        boundary = asyncio.timeout(allowance())
        try:
            async with boundary:
                return await operation()
        except Exception as error:
            if boundary.expired():
                raise ModelTimeoutError("retry") from None
            raise_if_cancelling()
            retryable, minimum = decide(error)
            if not retryable or attempt + 1 >= max_attempts:
                raise
            if allowance() <= 0:
                raise ModelTimeoutError("retry") from None
            wait = max(random() * delay_cap, minimum or 0)
            if wait >= allowance():
                # Neither backoff nor provider guidance fits another attempt.
                # Preserve the upstream error without waiting out the budget.
                raise
            logger.info(
                "outage retry after attempt=%d wait_seconds=%.3f", attempt + 1, wait
            )
            wait_boundary = asyncio.timeout(allowance())
            try:
                async with wait_boundary:
                    await sleep(wait)
            except Exception:
                if wait_boundary.expired():
                    raise ModelTimeoutError("retry") from None
                raise
            delay_cap = min(cap_seconds, delay_cap * 2)
    raise AssertionError("positive attempt limit required")
