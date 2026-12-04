"""Tell every server process, at once, that the workflow rules changed.

Each process keeps the rules in memory (see workflow.py). Without this
module, a process learns of a change made elsewhere only at its next timed
refresh. With `REDIS_URL` set, the process that saves a change announces it
on a Redis channel, and every process, listening on a background thread,
drops its copy within milliseconds.

Redis carries only the announcement, never the rules: the database remains
the one place they are stored. So Redis being down loses nothing. Changes are
still saved, and processes fall back to the timed refresh until it returns.
"""

import logging
import threading
import time
from collections.abc import Callable

import redis
from django.conf import settings

CHANNEL = "workflow-rules-changed" # Turn to an environment variable if needed
RECONNECT_SECONDS = 5 # Number of seconds to wait before reconnecting to Redis after a failure. TODO: Turn to an environment variable if needed

logger = logging.getLogger(__name__)


def announce_change() -> None:
    """Tell all listening processes the rules changed. Never raises: a rule
    change that has been saved must not fail because Redis is unreachable."""
    if not settings.REDIS_URL:
        return
    try:
        # Rule changes are rare, so a short-lived connection per announcement
        # is simpler than keeping one open. The timeouts keep a dead Redis
        # from holding up the admin.
        with redis.Redis.from_url(
            settings.REDIS_URL, socket_connect_timeout=1, socket_timeout=1
        ) as client:
            client.publish(CHANNEL, "changed")
    except redis.RedisError:
        logger.warning(
            "Could not announce a workflow rule change; other processes will "
            "apply it within %s seconds.",
            settings.WORKFLOW_REFRESH_SECONDS,
        )


_listening = False
_start_lock = threading.Lock()


def listen_for_changes(on_change: Callable[[], None]) -> None:
    """Start this process's listener thread, if it is not already running.

    Called on first use of the rules rather than at startup, so that a server
    which forks worker processes gets one listener in each worker.
    """
    global _listening
    if _listening or not settings.REDIS_URL:
        return
    with _start_lock:
        if _listening:
            return
        threading.Thread(
            target=_listen_forever,
            args=(on_change,),
            name="workflow-rules-listener",
            daemon=True,
        ).start()
        _listening = True


def _listen_forever(on_change: Callable[[], None]) -> None:
    while True:
        try:
            _listen(on_change)
        except redis.RedisError:
            logger.warning(
                "Lost the connection to Redis; retrying in %s seconds. Workflow "
                "rule changes will be applied by the timed refresh meanwhile.",
                RECONNECT_SECONDS,
            )
            time.sleep(RECONNECT_SECONDS)


def _listen(on_change: Callable[[], None]) -> None:
    """Call `on_change` for every announcement, until the connection fails."""
    client = redis.Redis.from_url(
        settings.REDIS_URL, socket_connect_timeout=2, socket_keepalive=True
    )
    with client.pubsub(ignore_subscribe_messages=True) as subscription:
        subscription.subscribe(CHANNEL)
        # An announcement may have been made while this process was not
        # connected, so assume one was.
        on_change()
        for _announcement in subscription.listen():
            on_change()
