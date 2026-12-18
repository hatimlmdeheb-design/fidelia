"""Fixed-window rate limiter on Redis (shared by all API replicas)."""

import logging
import time

import redis

from app.core.config import settings
from app.core.errors import RateLimited

log = logging.getLogger("app.ratelimit")
_redis: redis.Redis | None = None


def get_redis() -> redis.Redis:
    global _redis
    if _redis is None:
        _redis = redis.Redis.from_url(settings.REDIS_URL, socket_timeout=2, decode_responses=True)
    return _redis


def parse_rule(rule: str) -> tuple[int, int]:
    limit, window = rule.split("/")
    return int(limit), int(window)


def hit(key: str, rule: str) -> None:
    """Raise RateLimited when `key` exceeded `rule` ("N/seconds") in the current window.

    If Redis is down we log an error and allow the request: Nginx applies a coarse per-IP
    limit in front, and the Redis failure is visible in the platform health panel.
    """
    limit, window = parse_rule(rule)
    bucket = int(time.time() // window)
    rkey = f"rl:{key}:{bucket}"
    try:
        r = get_redis()
        pipe = r.pipeline()
        pipe.incr(rkey)
        pipe.expire(rkey, window + 5)
        count, _ = pipe.execute()
    except redis.RedisError:
        log.error("rate limiter unavailable (redis error)", extra={"key": key})
        return
    if count > limit:
        raise RateLimited("Demasiados intentos. Espera unos minutos e inténtalo de nuevo.")


def reset(key: str, rule: str) -> None:
    limit, window = parse_rule(rule)
    bucket = int(time.time() // window)
    try:
        get_redis().delete(f"rl:{key}:{bucket}")
    except redis.RedisError:
        pass
