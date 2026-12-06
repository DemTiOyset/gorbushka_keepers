from celery import Celery

from app.infrastructure.config import settings

celery_app = Celery(
    "dozor",
    broker=settings.REDIS_URL,
    include=["app.fin_report.tasks"],
)
celery_app.conf.update(
    broker_connection_retry_on_startup=True,
    broker_connection_timeout=5,
    broker_transport_options={
        "socket_connect_timeout": 5,
        "socket_timeout": 5,
    },
    enable_utc=True,
    task_ignore_result=True,
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    worker_prefetch_multiplier=1,
)
