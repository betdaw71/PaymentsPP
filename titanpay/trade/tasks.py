from trade.utils2 import expire, update_balances, update_pd, expire_pay_outs, update_ps
import fcntl
import logging

_LOCK_PATH = "/tmp/titanpay-update-all.lock"


def update_all():
    """Cron entry. Skip when the previous minute is still running.

    Overlapping runs each keep a Postgres session until they exit, and a
    pile of them hits max_connections. Login then returns 500.
    """
    lock_file = open(_LOCK_PATH, "a+")
    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        logging.warning("update_all skipped: previous run still holds the lock")
        lock_file.close()
        return
    try:
        _run_update_all()
    finally:
        from django.db import connections

        connections.close_all()
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        lock_file.close()


def _run_update_all():

    logging.debug('Updating balances')
    try:
        update_balances()
    except Exception as e:
        logging.error(f"update_balances failed: {e}")

    logging.debug('watched team crypto deposits')
    try:
        from trade.crypto_deposit_watch import poll_watched_crypto_deposits

        poll_watched_crypto_deposits()
    except Exception as e:
        logging.error(f"watched crypto deposits failed: {e}")

    logging.debug('Updating PDs')
    try:
        update_pd()
    except Exception as e:
        print(e)

    logging.debug('expiring')
    try:
        expire()
    except Exception as e:
        logging.error(f"expire failed: {e}")

    logging.debug('psp freeze reconcile')
    try:
        from payments.psp_payin import reconcile_stuck_psp_inorder_freezes

        released = reconcile_stuck_psp_inorder_freezes(limit=200)
        if released:
            logging.info("reconcile_stuck_psp_inorder_freezes: %s order(s)", released)
    except Exception as e:
        logging.error(f"psp freeze reconcile failed: {e}")

    logging.debug('Updating rates')
    try:
        update_ps()
    except Exception as e:
        logging.error(f"update_ps failed: {e}")

    logging.debug("provider appeal nudges")
    try:
        from appeals.notify import nudge_unanswered_provider_appeals

        nudge_unanswered_provider_appeals()
    except Exception as e:
        logging.error("provider appeal nudges failed: %s", e)

    logging.debug("admin balance alerts")
    try:
        from payments.admin_alerts import check_merchant_balance_alerts

        check_merchant_balance_alerts()
    except Exception as e:
        logging.error("admin balance alerts failed: %s", e)

    logging.debug("admin ops health alerts")
    try:
        from payments.admin_alerts import check_ops_health_alerts

        check_ops_health_alerts()
    except Exception as e:
        logging.error("admin ops health alerts failed: %s", e)

    logging.debug("requisite conversion guard")
    try:
        from payments.requisite_guard import maybe_run_requisite_guard

        maybe_run_requisite_guard()
    except Exception as e:
        logging.error("requisite guard failed: %s", e)

    logging.debug("admin bot commands")
    try:
        from payments.admin_bot import poll_admin_bot

        poll_admin_bot()
    except Exception as e:
        logging.error("admin bot poll failed: %s", e)

    logging.debug("merchant callback retries")
    try:
        from payments.merchant_callback import retry_due_merchant_callbacks

        retried = retry_due_merchant_callbacks()
        if retried:
            logging.info("merchant callback retries: %s", retried)
    except Exception as e:
        logging.error("merchant callback retries failed: %s", e)

