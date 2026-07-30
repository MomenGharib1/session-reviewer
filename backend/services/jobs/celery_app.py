from celery import Celery

from ...config import settings

celery_app = Celery("session_reviewer", broker=settings.REDIS_URL, backend=settings.REDIS_URL)

# How long a single session may take, worst case.
#
# 3600 was the old value for both the time limit and the visibility timeout, and
# it is exactly the wrong number: an hour-long session takes ~2 hours on CPU, so
# every limit tripped precisely when the job mattered most.
#
# Measured on CPU: a 48.5-min session took 92 min (1.9x realtime), diarization
# being 73% of it. A 90-min session therefore projects to ~3 hours. 4 hours
# leaves headroom without being infinite — a job still stuck after 4 hours is
# genuinely wedged and should die.
#
# Revisit downward once the GPU path lands (expected ~10-15 min per session).
MAX_JOB_SECONDS = 4 * 3600

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_track_started=True,
    broker_transport_options={
        # How long the broker waits before assuming a task was dropped and
        # handing it to another worker.
        #
        # This is not theoretical: at 3600 we watched a task get redelivered
        # exactly one hour in and processed a second time. Anything longer than
        # the visibility timeout gets silently run twice — double the CPU, double
        # the LLM spend, and a race to write the same report row.
        "visibility_timeout": MAX_JOB_SECONDS,
        # Hosted Redis (Upstash, Redis Cloud, ElastiCache...) drops idle
        # connections after a few minutes. Without these the worker sees
        # "Connection closed by server", logs "Trying to re-establish the
        # connection", and then silently wedges forever — still running, but
        # consuming nothing, while jobs pile up in the queue looking "queued"
        # to the user. Observed against Upstash roughly 5 minutes after the
        # last task.
        #
        # health_check_interval makes redis-py PING an idle connection and
        # transparently reconnect a dead one; socket_keepalive lets the OS
        # notice a half-open socket instead of blocking on a read forever.
        "socket_keepalive": True,
        "health_check_interval": 25,
        "retry_on_timeout": True,
    },
    # Same treatment for the result backend, which uses its own connections.
    result_backend_transport_options={
        "socket_keepalive": True,
        "health_check_interval": 25,
        "retry_on_timeout": True,
    },
    # Keep retrying a lost broker rather than giving up: a transient blip on a
    # hosted broker shouldn't require someone to notice and restart the worker.
    broker_connection_retry_on_startup=True,
    broker_connection_max_retries=None,
    # Hard kill for a genuinely wedged task.
    #
    # Note this does nothing under `--pool=solo` (required on Windows): the hard
    # limit works by killing a prefork child, and solo has none. So on Windows
    # it is inert, and on Linux prefork it is live — which made the old 3600
    # value a trap that only sprang in production, on the first real hour-long
    # session, on a machine nobody was watching.
    task_time_limit=MAX_JOB_SECONDS,
    # Fire ~5 min earlier than the hard kill, as a catchable exception, so the
    # task can mark the session FAILED with a real message instead of vanishing.
    task_soft_time_limit=MAX_JOB_SECONDS - 300,
)

# Autodiscover tasks.py in this package
celery_app.autodiscover_tasks(["backend.services.jobs"])
