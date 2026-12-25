"""update_all must not start a second copy while the first still holds the lock."""
from unittest.mock import patch

from django.test import SimpleTestCase

from trade.tasks import update_all


class UpdateAllLockTest(SimpleTestCase):
    @patch("trade.tasks._run_update_all")
    @patch("trade.tasks.fcntl.flock", side_effect=BlockingIOError)
    def test_skips_when_previous_run_holds_the_lock(self, _flock, run):
        update_all()
        run.assert_not_called()

    @patch("django.db.connections.close_all")
    @patch("trade.tasks._run_update_all")
    @patch("trade.tasks.fcntl.flock")
    def test_runs_and_closes_db_when_lock_is_free(self, _flock, run, close_all):
        update_all()
        run.assert_called_once()
        close_all.assert_called_once()
