import re
from dataclasses import dataclass

SPONSORED_MARKER = re.compile(
    r"#(?:ad|реклама)\b|(?:^|\s)(?:ad|реклама)\s*[:|]|"
    r"\b(?:реклама|рекламний матеріал|партнерський матеріал|"
    r"sponsored(?: content)?|advertisement|paid partnership|promoted post)\b",
    re.IGNORECASE,
)
PROMO_LINK_OR_CODE = re.compile(
    r"(?:t\.me/(?:\+|joinchat/)|"
    r"[?&](?:ref|referral|affiliate|aff_id|promo(?:_code)?|coupon)=|"
    r"\b(?:promo\s*code|промокод)\s*[:#]?\s*[a-z0-9_-]{3,})",
    re.IGNORECASE,
)
GIVEAWAY = re.compile(
    r"\b(?:giveaway|give\s+away|розіграш|розыгрыш|конкурс)\b",
    re.IGNORECASE,
)
PROMOTIONAL_CALL_TO_ACTION = re.compile(
    r"\b(?:buy\s+now|shop\s+now|order\s+now|place\s+your\s+order|"
    r"subscribe\s+now|register\s+now|claim\s+your|use\s+(?:the\s+)?(?:promo\s+)?code|"
    r"get\s+\d{1,3}%\s+off|click\s+(?:here|the\s+link)|"
    r"visit\s+our\s+(?:site|website)|sign\s+up(?:\s+now)?|"
    r"book\s+now|download\s+now|join\s+now|limited\s+time|"
    r"купуй(?:те)?|замовляй(?:те)?|придбай(?:те)?|"
    r"підписуй(?:теся|тесь)|реєструй(?:теся|тесь)|забирай(?:те)?|"
    r"заказывай(?:те)?|покупай(?:те)?|"
    r"купить|заказать|"
    r"встигніть\s+(?:купити|замовити)|"
    r"знижк[аи]\s+\d+%)\b",
    re.IGNORECASE,
)
URL = re.compile(r"https?://\S+", re.IGNORECASE)
WORD = re.compile(r"\w+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class AdFilterResult:
    is_ad: bool
    reason: str
    score: float


def classify_ad(text: str, *, is_forwarded: bool = False) -> AdFilterResult:
    """Classify explicit ad signals; score is a rule confidence, not a probability."""
    normalized = text.strip() if text else ""
    if not normalized or not WORD.search(URL.sub("", normalized)):
        return AdFilterResult(True, "empty_or_low_signal", 0.85)

    if SPONSORED_MARKER.search(normalized):
        return AdFilterResult(True, "sponsored_marker", 0.99)
    if GIVEAWAY.search(normalized):
        return AdFilterResult(
            True,
            "forwarded_promotion" if is_forwarded else "giveaway",
            0.96 if is_forwarded else 0.92,
        )
    if PROMO_LINK_OR_CODE.search(normalized):
        return AdFilterResult(
            True,
            "forwarded_promotion" if is_forwarded else "referral_or_promo_link",
            0.96 if is_forwarded else 0.9,
        )
    if PROMOTIONAL_CALL_TO_ACTION.search(normalized):
        return AdFilterResult(
            True,
            "forwarded_promotion"
            if is_forwarded
            else "promotional_call_to_action",
            0.94 if is_forwarded else 0.82,
        )
    return AdFilterResult(False, "no_promotional_signals", 0.0)
