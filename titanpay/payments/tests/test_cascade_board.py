import uuid
from types import SimpleNamespace

from django.test import SimpleTestCase

from payments.cascade_board import order_groups_by_positions


def _group(username, trader_id, team_id=None):
    trader = SimpleNamespace(user=SimpleNamespace(username=username), team_id=team_id)
    return SimpleNamespace(pk=uuid.uuid4(), trader=trader, trader_id=trader_id)


class OrderGroupsByPositionsTest(SimpleTestCase):
    def test_psp_then_team_drops_unlisted(self):
        psp_id = uuid.uuid4()
        team_id = uuid.uuid4()
        groups = [
            _group("trader_a", uuid.uuid4(), team_id),
            _group("prochub1", psp_id),
            _group("trader_b", uuid.uuid4(), uuid.uuid4()),
            _group("trader_a2", uuid.uuid4(), team_id),
        ]
        ordered = order_groups_by_positions(groups, {psp_id: 1}, {team_id: 2})
        self.assertEqual(
            [group.trader.user.username for group in ordered],
            ["prochub1", "trader_a", "trader_a2"],
        )
