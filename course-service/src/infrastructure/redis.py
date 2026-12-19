import asyncio
import logging
from math import ceil
from uuid import UUID

from pydantic import ValidationError
from redis.asyncio import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry

from src.core.config import Settings
from src.core.schemas.courses import Courses

logger = logging.getLogger(__name__)

RATE_LIMIT_SCRIPT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then
    redis.call('PEXPIRE', KEYS[1], ARGV[1])
end
if count > tonumber(ARGV[2]) then
    return math.max(1, redis.call('PTTL', KEYS[1]))
end
return 0
"""


def create_redis(settings: Settings) -> Redis:
    assert settings.redis_url is not None
    return Redis.from_url(
        settings.redis_url.get_secret_value(),
        socket_connect_timeout=settings.redis_timeout_seconds,
        socket_timeout=settings.redis_timeout_seconds,
        retry=Retry(NoBackoff(), 0),
    )


class RedisCourseListCache:
    def __init__(self, client: Redis, settings: Settings):
        self.client = client
        self.prefix = f"{settings.redis_key_prefix}:courses:v1:"
        self.ttl = settings.cache_ttl_seconds
        self.timeout = settings.redis_timeout_seconds

    async def get(self, key: str) -> Courses | None:
        try:
            async with asyncio.timeout(self.timeout):
                value = await self.client.get(self.prefix + key)
            return Courses.model_validate_json(value) if value is not None else None
        except (RedisError, TimeoutError, ValidationError) as exc:
            logger.debug("Course cache read skipped type=%s",
                         type(exc).__name__)
            return None

    async def put(self, key: str, page: Courses) -> None:
        try:
            async with asyncio.timeout(self.timeout):
                await self.client.set(self.prefix + key, page.model_dump_json(), ex=self.ttl)
        except (RedisError, TimeoutError) as exc:
            logger.debug("Course cache write skipped type=%s",
                         type(exc).__name__)


class RedisRateLimiter:
    def __init__(self, client: Redis, settings: Settings):
        self.client = client
        self.prefix = f"{settings.redis_key_prefix}:rate:v1:"
        self.window_ms = settings.rate_limit_window_seconds * 1000
        self.limit = settings.rate_limit_requests
        self.timeout = settings.redis_timeout_seconds

    async def retry_after(self, user_id: UUID) -> int:
        try:
            async with asyncio.timeout(self.timeout):
                wait_ms = await self.client.execute_command(
                    "EVAL",
                    RATE_LIMIT_SCRIPT,
                    1,
                    self.prefix + str(user_id),
                    self.window_ms,
                    self.limit,
                )
            return ceil(wait_ms / 1000) if wait_ms > 0 else 0
        except (RedisError, TimeoutError) as exc:
            logger.debug("Rate limiter skipped type=%s", type(exc).__name__)
            return 0
