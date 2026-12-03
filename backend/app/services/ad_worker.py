"""Background worker for advertising (one of the application's schedulers)."""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Optional

logger = logging.getLogger(__name__)


def run_once(session_factory) -> dict:
    from app.services import ad_delivery, ad_revenue_sharing

    result = ad_delivery.run_cycle(session_factory)
    db = session_factory()
    try:
        result["claimed_released"] = ad_revenue_sharing.release_claimed(db)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.error("Ad share claim release failed: %s", type(exc).__name__)
    finally:
        db.close()
    result.update(_finalize_tasks(session_factory))
    return result


_LAST_MEDIA_CLEANUP: dict = {}


def _finalize_tasks(session_factory) -> dict:
    """Low-budget notices (each pass) and the advertising-media orphan cleanup (at most once a day; files are
    deleted only when AD_MEDIA_CLEANUP_ENABLED=1, otherwise the pass only reports what it would delete)."""
    from datetime import datetime

    from app.services import ad_campaigns as camp, ad_finalize

    out = {}
    db = session_factory()
    try:
        out["budget_low_notices"] = ad_finalize.notify_budget_low(db)
        db.commit()
        camp.send_pending(db)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        camp.discard_pending(db)
        logger.error("Ad budget-low notices failed: %s", type(exc).__name__)
        out["budget_low_notices"] = "ERROR"
    finally:
        db.close()
    today = datetime.utcnow().date()
    if _LAST_MEDIA_CLEANUP.get("day") != today:
        db = session_factory()
        try:
            enabled = os.getenv("AD_MEDIA_CLEANUP_ENABLED", "").strip().lower() in ("1", "true", "yes")
            report = ad_finalize.cleanup_orphan_media(db, dry_run=not enabled)
            db.commit()
            _LAST_MEDIA_CLEANUP["day"] = today
            out["media_cleanup"] = {k: report[k] for k in ("dry_run", "candidates", "deleted", "bytes")}
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            logger.error("Ad media cleanup failed: %s", type(exc).__name__)
            out["media_cleanup"] = "ERROR"
        finally:
            db.close()
    return out


class AdDeliveryScheduler:
    def __init__(self, interval_seconds: Optional[int] = None):
        self.interval = max(int(interval_seconds or os.getenv("AD_WORKER_INTERVAL_SECONDS", "30")), 10)
        self.running = False
        self._task: Optional[asyncio.Task] = None

    async def start(self):
        if self.running:
            return
        self.running = True
        self._task = asyncio.create_task(self._loop())
        logger.info("Ad delivery worker started (interval: %ss)", self.interval)

    async def stop(self):
        self.running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _loop(self):
        await asyncio.sleep(30)
        while self.running:
            try:
                await self._run_pass()
            except Exception as exc:  # noqa: BLE001 - the scheduler must never die
                logger.error("Ad delivery pass failed: %s", type(exc).__name__)
            await asyncio.sleep(self.interval)

    async def _run_pass(self):
        from app.db.session import SessionLocal

        await asyncio.to_thread(run_once, SessionLocal)
