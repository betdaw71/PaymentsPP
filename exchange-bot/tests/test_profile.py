from exchange_bot.profile import DESCRIPTION, SHORT_DESCRIPTION


def test_telegram_profile_texts_fit_botfather_limits():
    assert len(SHORT_DESCRIPTION) <= 120
    assert len(DESCRIPTION) <= 512
    assert "Rubix" in DESCRIPTION
    assert "USDT" in SHORT_DESCRIPTION
