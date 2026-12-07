import math
from collections import OrderedDict, deque
from time import monotonic

from fastapi import Request
from fastapi.responses import JSONResponse

LIMIT = 100  # requests per client in any WINDOW-second period
WINDOW = 60  # seconds
EXEMPT_PATHS = {"/health"}

# Client address -> timestamps of its last LIMIT allowed requests, oldest first.
# Ordered by most recent allowed request, so idle clients sit at the front.
_requests: OrderedDict[str, deque[float]] = OrderedDict()


async def rate_limit(request: Request, call_next):
    """Allow at most LIMIT requests per client in any WINDOW-second period."""
    if request.url.path in EXEMPT_PATHS:
        return await call_next(request)

    now = monotonic()
    _evict_idle_clients(now)

    client = request.client.host if request.client else "unknown"
    if client not in _requests:
        _requests[client] = deque(maxlen=LIMIT)
    timestamps = _requests[client]

    # A full deque holds the last LIMIT allowed requests. If the oldest is still
    # inside the window, all of them are, so this request would exceed the limit.
    if len(timestamps) == LIMIT:
        oldest = timestamps[0]
        if now - oldest < WINDOW:
            seconds_until_oldest_expires = math.ceil(oldest + WINDOW - now)
            return JSONResponse(
                status_code=429,
                content={"errors": ["Rate limit exceeded"]},
                headers={"Retry-After": str(seconds_until_oldest_expires)},
            )

    timestamps.append(now)  # a full deque drops its oldest timestamp
    _requests.move_to_end(client)
    return await call_next(request)


def _evict_idle_clients(now: float) -> None:
    """Remove clients with no allowed request in the last WINDOW seconds.

    _requests is ordered from least to most recently active, so idle clients are
    at the front. Remove from the front until reaching an active client.
    """
    while _requests:
        least_recent_client = next(iter(_requests))
        last_request_time = _requests[least_recent_client][-1]
        if now - last_request_time < WINDOW:
            break
        del _requests[least_recent_client]
