import pytest

from src.processor.ad_filter import AdFilterResult, classify_ad


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("#реклама Купуйте зараз за посиланням", "sponsored_marker"),
        (
            "Зареєструйся за https://shop.example/?ref=friend",
            "referral_or_promo_link",
        ),
        ("Розіграш подарунків! Виконайте умови до п'ятниці.", "giveaway"),
        ("Купуйте квитки зараз на нашому сайті.", "promotional_call_to_action"),
    ],
)
def test_obvious_promotions_are_classified_with_reasons(text, reason):
    result = classify_ad(text)

    assert result == AdFilterResult(True, reason, result.score)
    assert 0 <= result.score <= 1


def test_clean_news_is_not_classified_as_an_ad():
    result = classify_ad(
        "The central bank held interest rates steady after its latest review."
    )

    assert result == AdFilterResult(False, "no_promotional_signals", 0.0)


@pytest.mark.parametrize("text", ["", " \n ", "https://t.me/+invite"])
def test_empty_or_link_only_posts_are_low_signal(text):
    result = classify_ad(text)

    assert result.is_ad is True
    assert result.reason == "empty_or_low_signal"


def test_forwarded_promotional_post_is_identified_without_rejecting_all_forwards():
    promotional = classify_ad(
        "Use code NEWS20 to get 20% off today.",
        is_forwarded=True,
    )
    news = classify_ad(
        "The city council approved the new transport plan.",
        is_forwarded=True,
    )

    assert promotional.is_ad is True
    assert promotional.reason == "forwarded_promotion"
    assert news.is_ad is False
