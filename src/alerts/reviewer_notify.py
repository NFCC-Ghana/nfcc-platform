"""Tell the reviewer when a real alert is waiting.

Nothing told anyone that the queue had work, so 165 alerts sat unseen
until they expired (19 Sep - 7 Dec 2026). This sends one Telegram message
to settings.REVIEWER_TELEGRAM_CHAT_ID when a real alert is queued for a
district and signal that had none waiting, or when its tier rises. The
risk job reassesses every 3 hours, so a steady wet spell does not repeat
the message; a worsening one does.

A failed notification never blocks queuing: the alert is safe in the
queue either way.
"""

import logging
from typing import Iterable, Optional

from src.alerts.formatter import TIER_RANK
from src.alerts.providers.telegram_provider import send_telegram_message
from src.config.settings import settings

logger = logging.getLogger("nfcc-api.reviewer-notify")

_BASIS_TEXT = {
    "forecast_next_24h": "heavy rain forecast for the next 24 h",
    "antecedent_3d_accumulation": "heavy rain over the last 3 days",
    "antecedent_3d_observed_fallback": "heavy rain over the last 3 days",
    "dam_river_pathway": "river or reservoir level above normal",
}


def should_notify(new_tier: str, waiting_tiers: Iterable[str]) -> bool:
    """True if nothing was waiting, or the new tier is higher."""
    waiting = [TIER_RANK.get(t, -1) for t in waiting_tiers]
    return not waiting or TIER_RANK.get(new_tier, -1) > max(waiting)


def reviewer_message(
    alert_id: int, location: str, tier: str, score: float, basis: str
) -> str:
    reason = _BASIS_TEXT.get(basis, basis)
    hours = settings.ALERT_REVIEW_TTL_HOURS
    return (
        f"NFCC: {tier} flood alert waiting for review\n"
        f"{location}: {reason} (score {score:.0f}).\n"
        f"Alert #{alert_id}. Approve or dismiss within {hours} h, "
        f"after which it expires unsent.\n"
        f"{settings.DASHBOARD_URL}"
    )


def notify_reviewer(
    alert_id: int, location: str, tier: str, score: float, basis: str
) -> Optional[bool]:
    """Send the message. Returns None when no reviewer is configured."""
    chat_id = settings.REVIEWER_TELEGRAM_CHAT_ID
    if not chat_id:
        return None
    try:
        result = send_telegram_message(
            chat_id, reviewer_message(alert_id, location, tier, score, basis)
        )
    except Exception as e:  # never let a notification break queuing
        logger.warning("Reviewer notification for #%s failed: %s", alert_id, e)
        return False
    if not result.get("success"):
        logger.warning("Reviewer notification for #%s failed: %s", alert_id, result)
        return False
    logger.info("Reviewer notified of alert #%s", alert_id)
    return True
