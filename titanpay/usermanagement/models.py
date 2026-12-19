import uuid
from django.contrib.auth.models import User
from django.db import models
from merchant.models import Agent, Merchant
from basics.models import Language, TeamLead, TraderTeam


class SupportMember(models.Model):
    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    language = models.ForeignKey(to=Language, on_delete=models.SET_NULL, null=True)
    telegram = models.CharField(max_length=64, default=None, null=True)
    phone = models.CharField(max_length=64, default=None, null=True)
    user = models.OneToOneField(to=User, on_delete=models.CASCADE)
    controlled_teams = models.ManyToManyField(to=TraderTeam, blank=True)
    controlled_merchants = models.ManyToManyField(to=Merchant, blank=True)
    controlled_agents = models.ManyToManyField(to=Agent, blank=True)
    controlled_teamleads = models.ManyToManyField(to=TeamLead, blank=True)
    is_head = models.BooleanField(default=False)
    # Партнёр-админ: кабинет хеда, данные только по своему пулу.
    is_partner_admin = models.BooleanField(default=False)
    pool_owner = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="pool_supports",
    )

