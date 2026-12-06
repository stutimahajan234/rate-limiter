"""Redis-backed limiters: the same four algorithms, shared across processes.

Every check() is ONE Lua script, which Redis executes atomically (no other
command runs in the middle of it). That is what makes the read-modify-write
safe when many workers or instances hit the same key at once. A client-side
GET -> compute -> SET would let two instances both see "1 token left".

Time: by default the script reads Redis' own clock (TIME), so every app
instance agrees on "now" regardless of local clock skew. Tests pass an
explicit clock so behaviour is deterministic.

Keys expire on their own (PEXPIRE), so there is nothing to purge.
"""
from __future__ import annotations

import time
import uuid

from .base import Clock, Decision, RateLimiter

# ARGV layout shared by every script:
#   1 now ('' = use Redis TIME)  2 limit  3 window  4 consume ('1'/'0')
#   5 ttl margin (ms)            6 unique member id (sliding log only)
_PRELUDE = r"""
local function now_seconds()
  if ARGV[1] ~= '' then return tonumber(ARGV[1]) end
  local t = redis.call('TIME')
  return tonumber(t[1]) + tonumber(t[2]) / 1000000
end
local function fmt(x) return string.format('%.17g', x) end
local key = KEYS[1]
local limit = tonumber(ARGV[2])
local window = tonumber(ARGV[3])
local consume = ARGV[4] == '1'
local margin = tonumber(ARGV[5])
local now = now_seconds()
"""

_TOKEN_BUCKET = _PRELUDE + r"""
local rate = limit / window
local data = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(data[1])
local ts = tonumber(data[2])
if tokens == nil or ts == nil then tokens = limit; ts = now end
tokens = math.min(limit, tokens + math.max(0, now - ts) * rate)
local allowed = tokens >= 1
if consume then
  if allowed then tokens = tokens - 1 end
  redis.call('HSET', key, 'tokens', fmt(tokens), 'ts', fmt(now))
  redis.call('PEXPIRE', key, math.ceil((limit - tokens) / rate * 1000) + margin)
end
local retry = 0
if not allowed then retry = (1 - tokens) / rate end
local reset = (limit - tokens) / rate
return {allowed and 1 or 0, math.floor(tokens + 1e-9), fmt(retry), fmt(reset)}
"""

_FIXED_WINDOW = _PRELUDE + r"""
local idx = math.floor(now / window)
local data = redis.call('HMGET', key, 'idx', 'count')
local w_idx = tonumber(data[1])
local count = tonumber(data[2])
if w_idx == nil or count == nil or w_idx ~= idx then count = 0 end
local allowed = count < limit
if consume then
  if allowed then count = count + 1 end
  redis.call('HSET', key, 'idx', fmt(idx), 'count', count)
  redis.call('PEXPIRE', key, math.ceil(window * 1000) + margin)
end
local time_left = (idx + 1) * window - now
local retry = 0
if not allowed then retry = time_left end
local reset = 0
if count > 0 then reset = time_left end
return {allowed and 1 or 0, limit - count, fmt(retry), fmt(reset)}
"""

_SLIDING_WINDOW_LOG = _PRELUDE + r"""
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
local count = redis.call('ZCARD', key)
local allowed = count < limit
if consume and allowed then
  redis.call('ZADD', key, now, ARGV[6])
  count = count + 1
  redis.call('PEXPIRE', key, math.ceil(window * 1000) + margin)
end
local retry = 0
if not allowed then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  retry = tonumber(oldest[2]) + window - now
end
local reset = 0
if count > 0 then
  local newest = redis.call('ZRANGE', key, -1, -1, 'WITHSCORES')
  reset = tonumber(newest[2]) + window - now
end
return {allowed and 1 or 0, limit - count, fmt(retry), fmt(reset)}
"""

_SLIDING_WINDOW_COUNTER = _PRELUDE + r"""
local idx = math.floor(now / window)
local frac = (now - idx * window) / window
local data = redis.call('HMGET', key, 'idx', 'cur', 'prev')
local w_idx = tonumber(data[1])
local cur = tonumber(data[2])
local prev = tonumber(data[3])
if w_idx == nil or cur == nil or prev == nil then
  cur = 0; prev = 0
elseif w_idx == idx - 1 then
  prev = cur; cur = 0
elseif w_idx ~= idx then
  cur = 0; prev = 0
end
local estimate = prev * (1 - frac) + cur
local allowed = estimate + 1 <= limit + 1e-9
if consume then
  if allowed then cur = cur + 1; estimate = estimate + 1 end
  redis.call('HSET', key, 'idx', fmt(idx), 'cur', cur, 'prev', prev)
  redis.call('PEXPIRE', key, math.ceil(window * 2000) + margin)
end
local to_roll = (1 - frac) * window
local retry = 0
if not allowed then
  local slack = limit - cur - 1
  if prev > 0 and slack >= 0 then
    retry = math.max(0, (1 - slack / prev) - frac) * window
  elseif cur > 0 then
    retry = to_roll + math.max(0, 1 - (limit - 1) / cur) * window
  else
    retry = to_roll
  end
end
local reset = 0
if cur > 0 then reset = to_roll + window elseif prev > 0 then reset = to_roll end
local remaining = math.max(0, math.floor(limit - estimate + 1e-9))
return {allowed and 1 or 0, remaining, fmt(retry), fmt(reset)}
"""


class RedisLimiter(RateLimiter):
    """Base class: runs one Lua script per call. Subclasses set name + script."""

    SCRIPT = ""
    NEEDS_MEMBER = False

    def __init__(self, limit: int, window: float, clock: Clock | None = None, *,
                 client, prefix: str = "rl", ttl_margin: float = 1.0):
        super().__init__(limit, window, clock or time.monotonic)
        self._time_source = clock          # None -> use Redis server time
        self._client = client
        self._prefix = prefix
        self._ttl_margin_ms = int(ttl_margin * 1000)
        self._script = client.register_script(self.SCRIPT)   # no network call here

    def _now(self) -> str:
        return "" if self._time_source is None else repr(float(self._time_source()))

    def _run(self, key: str, consume: bool) -> Decision:
        member = uuid.uuid4().hex if self.NEEDS_MEMBER else ""
        allowed, remaining, retry, reset = self._script(
            keys=[f"{self._prefix}:{key}"],
            args=[self._now(), self.limit, self.window,
                  "1" if consume else "0", self._ttl_margin_ms, member],
        )
        return Decision(bool(int(allowed)), self.limit, int(remaining),
                        float(retry), float(reset))

    # No process-local lock: atomicity comes from Redis, so threads, workers
    # and separate instances all contend only inside the script.
    def check(self, key: str) -> Decision:
        return self._run(key, consume=True)

    def peek(self, key: str) -> Decision:
        return self._run(key, consume=False)

    def purge(self) -> None:
        pass                                # keys expire via PEXPIRE

    def __len__(self) -> int:
        return self._size()

    def _evaluate(self, key, now, consume):   # satisfies the abstract interface
        return self._run(key, consume)

    def _purge(self, now: float) -> None:
        pass

    def _size(self) -> int:
        return sum(1 for _ in self._client.scan_iter(match=f"{self._prefix}:*", count=1000))


class RedisTokenBucketLimiter(RedisLimiter):
    name = "token_bucket"
    SCRIPT = _TOKEN_BUCKET


class RedisFixedWindowLimiter(RedisLimiter):
    name = "fixed_window"
    SCRIPT = _FIXED_WINDOW


class RedisSlidingWindowLogLimiter(RedisLimiter):
    name = "sliding_window_log"
    SCRIPT = _SLIDING_WINDOW_LOG
    NEEDS_MEMBER = True


class RedisSlidingWindowCounterLimiter(RedisLimiter):
    name = "sliding_window_counter"
    SCRIPT = _SLIDING_WINDOW_COUNTER


REDIS_ALGORITHMS: dict[str, type[RedisLimiter]] = {
    cls.name: cls
    for cls in (
        RedisTokenBucketLimiter,
        RedisFixedWindowLimiter,
        RedisSlidingWindowLogLimiter,
        RedisSlidingWindowCounterLimiter,
    )
}
