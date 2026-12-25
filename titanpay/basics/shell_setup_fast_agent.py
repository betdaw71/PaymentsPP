"""Создать агента fast с 0.3% от оборота и привязать мерчанта express.

Комиссия агента берётся из Agent.commission_percent (0.30 = 0.3%).
Начисление идёт с completed in-order мерчанта, как у L_payments / CardsMG.

  # dry-run
  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_setup_fast_agent.py

  # записать
  docker compose exec -T -e APPLY=1 app python manage.py shell \\
    < titanpay/basics/shell_setup_fast_agent.py

Env:
  APPLY=1                 — записать в БД
  AGENT_PASSWORD=...      — пароль при создании (иначе случайный)
  AGENT_USERNAME=fast
  MERCHANT_USERNAME=express
  COMMISSION_PERCENT=0.30
  FORCE=1                 — перепривязать express, если уже стоит другой агент

Пароль нового кабинета: AGENT_PASSWORD, иначе скрипт генерирует его и печатает один раз.
Повторный запуск не меняет пароль. Ставку 0.3% выставляет снова.
"""
from __future__ import annotations

import os
import secrets
import string
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction

from basics.models import Balance, Language
from merchant.models import Agent, Merchant

AGENT_USERNAME = (os.environ.get("AGENT_USERNAME") or "fast").strip() or "fast"
MERCHANT_USERNAME = (os.environ.get("MERCHANT_USERNAME") or "express").strip() or "express"
COMMISSION_PERCENT = Decimal((os.environ.get("COMMISSION_PERCENT") or "0.30").strip())


def _apply() -> bool:
    return (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes"}


def _force() -> bool:
    return (os.environ.get("FORCE") or "").strip().lower() in {"1", "true", "yes"}


def _env_password() -> str:
    return (os.environ.get("AGENT_PASSWORD") or "").strip()


def _generate_password() -> str:
    alphabet = string.ascii_letters + string.digits
    return "Fast_" + "".join(secrets.choice(alphabet) for _ in range(12)) + "!"


def _ensure_balances(agent: Agent) -> None:
    updates = []
    if agent.balance_id is None:
        agent.balance = Balance.objects.create(type=0, amount=Decimal("0"))
        updates.append("balance")
    if agent.frozen_balance_id is None:
        agent.frozen_balance = Balance.objects.create(type=1, amount=Decimal("0"))
        updates.append("frozen_balance")
    if updates:
        agent.save(update_fields=updates)


def run(password: str | None = None) -> dict:
    apply_flag = _apply()
    force_flag = _force()
    env_password = password if password is not None else _env_password()

    merchant = (
        Merchant.objects.select_related("user", "agent", "agent__user")
        .filter(user__username__iexact=MERCHANT_USERNAME)
        .first()
    )
    agent = Agent.objects.select_related("user", "balance").filter(user__username__iexact=AGENT_USERNAME).first()
    user = User.objects.filter(username__iexact=AGENT_USERNAME).first()

    print(
        f"agent={AGENT_USERNAME} exists={bool(agent)} "
        f"merchant={MERCHANT_USERNAME} exists={bool(merchant)} "
        f"pct={COMMISSION_PERCENT}% APPLY={apply_flag}",
        flush=True,
    )
    if merchant is None:
        near = list(
            Merchant.objects.select_related("user")
            .filter(user__username__icontains=MERCHANT_USERNAME[:4])
            .values_list("user__username", flat=True)[:10]
        )
        print(f"FAIL: merchant {MERCHANT_USERNAME!r} not found", flush=True)
        if near:
            print(f"  similar: {near}", flush=True)
        raise SystemExit(1)

    current_agent_name = merchant.agent.user.username if merchant.agent_id and merchant.agent.user_id else None
    if current_agent_name and current_agent_name.lower() != AGENT_USERNAME.lower() and not force_flag:
        print(
            f"FAIL: merchant {merchant.user.username} already linked to agent {current_agent_name}. "
            f"Set FORCE=1 to rebind.",
            flush=True,
        )
        raise SystemExit(1)

    if user is not None and agent is None:
        roles = [
            name
            for name in ("merchant", "trader", "teamlead", "supportmember", "submerchant")
            if hasattr(user, name)
        ]
        print(
            f"FAIL: user {user.username!r} exists and is not an agent ({roles or ['no role']})",
            flush=True,
        )
        raise SystemExit(1)

    created_password = ""
    if not apply_flag:
        if agent is None:
            print(f"  would create agent {AGENT_USERNAME} commission={COMMISSION_PERCENT}%", flush=True)
        elif Decimal(str(agent.commission_percent or 0)) != COMMISSION_PERCENT:
            print(
                f"  would update agent {agent.user.username} "
                f"{agent.commission_percent}% → {COMMISSION_PERCENT}%",
                flush=True,
            )
        else:
            print(
                f"  agent {agent.user.username} already commission={agent.commission_percent}%",
                flush=True,
            )
        print(
            f"  would bind {merchant.user.username} → {AGENT_USERNAME} "
            f"(now={current_agent_name or 'none'})",
            flush=True,
        )
        print("DRY-RUN. APPLY=1 to write.", flush=True)
        return {}

    lang = Language.objects.filter(name="Russian").first() or Language.objects.first()
    with transaction.atomic():
        if agent is None:
            created_password = env_password or _generate_password()
            user, created = User.objects.get_or_create(
                username=AGENT_USERNAME,
                defaults={"email": f"{AGENT_USERNAME}@example.com"},
            )
            if created or not user.has_usable_password() or env_password:
                user.set_password(created_password)
                user.save()
            agent = Agent.objects.create(
                user=user,
                balance=Balance.objects.create(type=0, amount=Decimal("0")),
                frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
                commission_percent=COMMISSION_PERCENT,
                language=lang,
            )
            print(f"+ agent {AGENT_USERNAME} id={agent.id}", flush=True)
        else:
            _ensure_balances(agent)
            if Decimal(str(agent.commission_percent or 0)) != COMMISSION_PERCENT:
                print(
                    f"  commission {agent.commission_percent}% → {COMMISSION_PERCENT}%",
                    flush=True,
                )
                agent.commission_percent = COMMISSION_PERCENT
                agent.save(update_fields=["commission_percent"])

        if merchant.agent_id != agent.id:
            merchant.agent = agent
            merchant.save(update_fields=["agent"])
            print(f"+ {merchant.user.username} → {agent.user.username}", flush=True)
        else:
            print(f"  {merchant.user.username} already → {agent.user.username}", flush=True)

    agent.refresh_from_db()
    merchant.refresh_from_db()
    print(
        f"DONE agent={agent.user.username} pct={agent.commission_percent}% "
        f"merchant={merchant.user.username} agent_id={merchant.agent_id} "
        f"balance={agent.balance.amount if agent.balance_id else None}",
        flush=True,
    )
    if created_password:
        print(f"password : {created_password}", flush=True)
    return {
        "agent_id": str(agent.id),
        "username": agent.user.username,
        "commission_percent": str(agent.commission_percent),
        "merchant": merchant.user.username,
        "password": created_password,
    }


if not str(__name__).startswith("basics."):
    run()
