from basics.exchange_bot_desk import SCREENS, editor_state, merge_editor_update, runtime_state, seal, unseal


def test_secrets_roundtrip_and_stay_out_of_the_editor():
    blob = seal({"bot_token": "1234567890abcdef"}, "desk-secret")
    assert "1234567890abcdef" not in blob
    opened = unseal(blob, "desk-secret")
    assert opened["bot_token"] == "1234567890abcdef"

    start = next(item["text"] for item in SCREENS if item["key"] == "start")
    config, secrets = merge_editor_update(
        {},
        {},
        {
            "brand": "EXCHANGE",
            "screens": {"start": start, "sell": "Только через оператора"},
            "secrets": {"bot_token": "1234567890abcdef"},
            "wallets": [
                {
                    "asset": "usdt",
                    "network": "trc20",
                    "address": "TAddress",
                    "enabled": True,
                    "private_key": "ab" * 32,
                }
            ],
        },
    )
    assert "start" not in config["screens"]
    assert config["screens"]["sell"] == "Только через оператора"
    assert secrets["wallets"]["USDT|TRC20"] == "ab" * 32

    state = editor_state(config, secrets, {"start": "https://example.com/start.png"})
    packed = str(state)
    assert "1234567890abcdef" not in packed
    assert "ab" * 32 not in packed
    assert state["secrets"]["bot_token_set"] is True
    assert state["wallets"][0]["key_set"] is True

    runtime = runtime_state(config, secrets, {"start": "https://example.com/start.png"})
    assert runtime["bot_token"] == "1234567890abcdef"
    assert runtime["wallet_keys"]["USDT|TRC20"] == "ab" * 32
    assert runtime["screens"] == {"sell": "Только через оператора"}


def test_old_exchange_bot_username_becomes_rubix():
    state = editor_state({"brand": "EXCHANGE", "bot_username": "exchange_bot"}, {}, {})
    assert state["brand"] == "Rubix"
    assert state["bot_username"] == "rubix_exchange_bot"
    runtime = runtime_state({"bot_username": "exchange_bot"}, {}, {})
    assert runtime["bot_username"] == "rubix_exchange_bot"
    config, _secrets = merge_editor_update({"bot_username": "exchange_bot"}, {}, {"bot_username": "exchange_bot"})
    assert config["bot_username"] == "rubix_exchange_bot"


def test_cabinet_shows_avapay_and_keeps_the_saved_token():
    state = editor_state(
        {"titanpay_base_url": "https://pay.example", "titanpay_ftd": True},
        {"titanpay_token": "public-token"},
        {},
    )
    packed = str(state)
    assert "titanpay" not in packed
    assert "TitanPay" not in packed
    assert state["avapay_base_url"] == "https://pay.example"
    assert state["avapay_ftd"] is True
    assert state["secrets"]["avapay_token_set"] is True
    assert state["secrets"]["avapay_token_hint"].endswith("oken")

    config, secrets = merge_editor_update(
        {},
        {},
        {
            "avapay_base_url": "https://pay.example",
            "avapay_currency": "RUB",
            "secrets": {"avapay_token": "public-token"},
        },
    )
    assert config["titanpay_base_url"] == "https://pay.example"
    assert secrets["titanpay_token"] == "public-token"


def test_disabled_usdt_wallet_is_not_sent_to_the_bot():
    config, secrets = merge_editor_update(
        {},
        {},
        {
            "wallets": [
                {
                    "asset": "USDT",
                    "network": "TRC20",
                    "enabled": False,
                    "private_key": "cd" * 32,
                }
            ],
            "secrets": {"tron_private_key": "ef" * 32},
        },
    )
    runtime = runtime_state(config, secrets, {})
    assert "wallet_keys" not in runtime
    assert "tron_private_key" not in runtime
    assert "cd" * 32 not in str(runtime)
    assert "ef" * 32 not in str(runtime)
