# SPDX-License-Identifier: AGPL-3.0-or-later
"""State that several instances share: counters of the rate limits and caches, in Valkey.

``VALKEY_URL`` connects the app to Valkey (``valkey://`` or ``redis://``, the protocol is the same).
Without it, or while Valkey does not answer, everything falls back to the memory of the process:
rate limits then count per instance, caches fill per instance. Nothing in here is needed for
correct answers, so an outage of Valkey slows the app down at most; it never stops it.

After a failed call the store leaves Valkey alone for ``RETRY_AFTER_SECONDS``, so an outage costs
one short timeout and not one per request.

Cached values carry an HMAC derived from ``SECRET_KEY``. Whoever can write to Valkey but does not
know the key cannot plant permissions or signing keys; a value with a wrong signature counts as
missing. Counters are not signed, tampering with them only blocks or frees rate limits.
"""

import hashlib
import hmac
import logging
import threading
import time
from typing import Protocol

logger = logging.getLogger(__name__)

# Answers of Valkey are expected within a few milliseconds; a slow one counts as an outage
TIMEOUT_SECONDS = 0.5
RETRY_AFTER_SECONDS = 10.0
# Entries kept in the memory fallback at most, the oldest go first
MEMORY_MAX_ENTRIES = 10_000


class StateBackend(Protocol):
    """Operations the shared state needs from a backend."""

    def hit(self, key: str, window_seconds: int) -> int:
        """Counts one hit in a fixed window.

        :param key: Key of the counter.
        :param window_seconds: Length of the window; the counter expires with it.
        :return: Hits in the current window, this one included.
        """

    def get(self, key: str) -> str | None:
        """Reads a value.

        :param key: The key.
        :return: The value, ``None`` when missing or expired.
        """

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        """Writes a value with an expiry.

        :param key: The key.
        :param value: Text to store.
        :param ttl_seconds: Lifetime in seconds.
        """


class MemoryBackend:
    """Counters and values in the memory of this process, the fallback without Valkey."""

    def __init__(self) -> None:
        """Starts empty."""
        self._lock = threading.Lock()
        self._values: dict[str, tuple[float, str | int]] = {}

    def _alive(self, key: str, now: float) -> str | int | None:
        """Returns a value that has not expired, dropping it otherwise.

        :param key: The key.
        :param now: Current monotonic time.
        :return: The value or ``None``.
        """
        entry = self._values.get(key)
        if entry is None:
            return None
        if entry[0] <= now:
            del self._values[key]
            return None
        return entry[1]

    def _store(self, key: str, value: str | int, expires: float) -> None:
        """Writes an entry and keeps the memory bounded.

        :param key: The key.
        :param value: The value.
        :param expires: Monotonic time of expiry.
        """
        if len(self._values) >= MEMORY_MAX_ENTRIES and key not in self._values:
            now = time.monotonic()
            self._values = {k: v for k, v in self._values.items() if v[0] > now}
            while len(self._values) >= MEMORY_MAX_ENTRIES:
                self._values.pop(next(iter(self._values)))
        self._values[key] = (expires, value)

    def hit(self, key: str, window_seconds: int) -> int:
        """Counts one hit in a fixed window.

        :param key: Key of the counter.
        :param window_seconds: Length of the window.
        :return: Hits in the current window.
        """
        now = time.monotonic()
        with self._lock:
            current = self._alive(key, now)
            if current is None:
                self._store(key, 1, now + window_seconds)
                return 1
            expires = self._values[key][0]
            self._values[key] = (expires, int(current) + 1)
            return int(current) + 1

    def get(self, key: str) -> str | None:
        """Reads a value.

        :param key: The key.
        :return: The value or ``None``.
        """
        with self._lock:
            value = self._alive(key, time.monotonic())
        return None if value is None else str(value)

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        """Writes a value with an expiry.

        :param key: The key.
        :param value: Text to store.
        :param ttl_seconds: Lifetime in seconds.
        """
        with self._lock:
            self._store(key, value, time.monotonic() + ttl_seconds)


class ValkeyBackend:
    """Counters and values in Valkey, shared by all instances.

    :param client: A ``redis.Redis`` client (Valkey speaks the same protocol).
    """

    def __init__(self, client: object) -> None:
        """Keeps the client.

        :param client: The client.
        """
        self.client = client

    def hit(self, key: str, window_seconds: int) -> int:
        """Counts one hit; the first hit of a window sets the expiry.

        :param key: Key of the counter.
        :param window_seconds: Length of the window.
        :return: Hits in the current window.
        """
        pipeline = self.client.pipeline(transaction=True)
        pipeline.incr(key)
        pipeline.expire(key, window_seconds, nx=True)
        count, _ = pipeline.execute()
        return int(count)

    def get(self, key: str) -> str | None:
        """Reads a value.

        :param key: The key.
        :return: The value or ``None``.
        """
        value = self.client.get(key)
        return None if value is None else value.decode()

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        """Writes a value with an expiry.

        :param key: The key.
        :param value: Text to store.
        :param ttl_seconds: Lifetime in seconds.
        """
        self.client.set(key, value, ex=ttl_seconds)


class SharedState:
    """Valkey when configured and answering, otherwise the memory of the process.

    :param valkey: Backend on Valkey, ``None`` without ``VALKEY_URL``.
    :param prefix: Put in front of every key, keeps installations on one Valkey apart.
    :param secret: Signs cached values, derived from ``SECRET_KEY``.
    """

    def __init__(
        self, valkey: StateBackend | None, prefix: str = "tutti:", secret: str = ""
    ) -> None:
        """Prepares both backends.

        :param valkey: Backend on Valkey or ``None``.
        :param prefix: Key prefix.
        :param secret: Secret for the signatures of cached values.
        """
        self.valkey = valkey
        self.memory = MemoryBackend()
        self.prefix = prefix
        self._signing_key = hashlib.sha256(f"tutti-shared-state:{secret}".encode()).digest()
        self._down_until = 0.0

    @property
    def shared(self) -> bool:
        """Tells whether Valkey is configured and currently used.

        :return: True when calls go to Valkey.
        """
        return self.valkey is not None and time.monotonic() >= self._down_until

    def _call(self, operation: str, *arguments: object) -> object:
        """Runs an operation on Valkey, or on the memory while Valkey is down.

        :param operation: Name of the method of the backend.
        :param arguments: Its arguments, the key first.
        :return: What the backend returned.
        """
        key = f"{self.prefix}{arguments[0]}"
        rest = arguments[1:]
        if self.shared:
            try:
                return getattr(self.valkey, operation)(key, *rest)
            except Exception as error:  # noqa: BLE001 - any failure of Valkey means "fall back"
                self._down_until = time.monotonic() + RETRY_AFTER_SECONDS
                logger.warning(
                    "Valkey not available, using process memory for %ss: %r",
                    RETRY_AFTER_SECONDS,
                    error,
                )
        return getattr(self.memory, operation)(key, *rest)

    def hit(self, key: str, window_seconds: int) -> int:
        """Counts one hit in a fixed window.

        :param key: Key of the counter, without prefix.
        :param window_seconds: Length of the window.
        :return: Hits in the current window.
        """
        return int(self._call("hit", key, window_seconds))

    def _signature(self, key: str, value: str) -> str:
        """Signs a value together with its key, so a value cannot be moved to another key.

        :param key: The key, without prefix.
        :param value: The value.
        :return: Hex HMAC-SHA256.
        """
        message = f"{key}\n{value}".encode()
        return hmac.new(self._signing_key, message, hashlib.sha256).hexdigest()

    def get(self, key: str) -> str | None:
        """Reads a cached value whose signature holds.

        :param key: The key, without prefix.
        :return: The value, ``None`` when missing, expired or not signed with our key.
        """
        stored = self._call("get", key)
        if stored is None:
            return None
        signature, _, value = stored.partition(".")
        if not hmac.compare_digest(signature, self._signature(key, value)):
            logger.warning("Shared state entry with a wrong signature ignored: %s", key)
            return None
        return value

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        """Caches a value with its signature.

        :param key: The key, without prefix.
        :param value: Text to store.
        :param ttl_seconds: Lifetime in seconds.
        """
        self._call("set", key, f"{self._signature(key, value)}.{value}", ttl_seconds)


def connect(url: str, prefix: str = "tutti:", password: str = "", secret: str = "") -> SharedState:
    """Builds the shared state for ``VALKEY_URL``; connecting happens on first use.

    :param url: ``valkey://``, ``valkeys://``, ``redis://`` or ``rediss://`` URL, empty for none.
    :param prefix: Key prefix.
    :param password: Password from ``VALKEY_PASSWORD``, empty keeps the one of the URL (if any).
    :param secret: ``SECRET_KEY``, signs the cached values.
    :return: The shared state.
    """
    if not url:
        return SharedState(None, prefix, secret)
    import redis

    # The client knows the redis schemes only; Valkey speaks the same protocol
    url = url.replace("valkeys://", "rediss://", 1).replace("valkey://", "redis://", 1)
    client = redis.Redis.from_url(
        url,
        socket_timeout=TIMEOUT_SECONDS,
        socket_connect_timeout=TIMEOUT_SECONDS,
        health_check_interval=30,
        **({"password": password} if password else {}),
    )
    return SharedState(ValkeyBackend(client), prefix, secret)
