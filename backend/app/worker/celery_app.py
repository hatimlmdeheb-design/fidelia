from celery import Celery
from celery.schedules import crontab

from app.core.config import settings

celery_app = Celery("fidelia", broker=settings.REDIS_URL, backend=None, include=["app.worker.tasks"])
celery_app.conf.update(
    task_acks_late=True,  # a task killed mid-way is re-delivered (tasks are idempotent)
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=4,
    task_default_queue="default",
    task_routes={
        "app.worker.tasks.send_campaign_batch": {"queue": "messaging"},
        "app.worker.tasks.sync_card_wallets": {"queue": "wallet"},
    },
    task_time_limit=300,
    task_soft_time_limit=240,
    broker_connection_retry_on_startup=True,
    timezone="UTC",
    task_always_eager=settings.ENV == "test",
    task_eager_propagates=True,
    beat_schedule={
        "drain-outbox": {"task": "app.worker.tasks.drain_outbox", "schedule": 15.0},
        "expire-rewards": {"task": "app.worker.tasks.expire_rewards", "schedule": crontab(minute=5)},
        "scheduled-campaigns": {"task": "app.worker.tasks.dispatch_scheduled_campaigns", "schedule": 60.0},
        "daily-automations": {"task": "app.worker.tasks.run_daily_automations", "schedule": crontab(hour=8, minute=0)},
        "usage-alerts": {"task": "app.worker.tasks.check_usage_alerts", "schedule": crontab(minute=30)},
        "purge-tenants": {"task": "app.worker.tasks.purge_deleted_tenants", "schedule": crontab(hour=3, minute=15)},
    },
)
