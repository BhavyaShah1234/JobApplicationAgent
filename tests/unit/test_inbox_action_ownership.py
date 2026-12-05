"""Exact verification-action ownership on real SQLite, without IMAP/SMTP access."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import threading
import time

import pytest

from jobagent import db
from jobagent.config import get_settings
from jobagent.tools import inbox as mail_tools, portal_receipts


NOW = datetime.now(UTC)
SINCE = NOW - timedelta(minutes=1)
ADDRESS = 'agent@example.test'


def message(uid='1', **changes):
    """A deterministic verification fixture, never actual personal mail."""
    return replace(mail_tools.Mail(uid, f'<fixture-{uid}@vendor.com>', 'no-reply@vendor.com',
        'Your verification code', NOW, 'Your verification code is 123456', recipients=(ADDRESS,), uidvalidity='42'), **changes)


class OfflineInbox(mail_tools.Inbox):
    """Exercise the real polling/classification path with explicit in-memory mail."""

    def __init__(self, connection, messages):
        super().__init__(ADDRESS, 'offline-unused', connection)
        self.messages = {mail.uid: mail for mail in messages}
        self.body_reads = []
        self.header_reads = []

    def search(self, criteria='ALL', folder='INBOX'):
        return list(self.messages)

    def fetch_headers(self, uid, folder='INBOX'):
        self.header_reads.append(uid)
        return replace(self.messages[uid], text='', has_text=False)

    def fetch_text(self, mail, folder='INBOX'):
        self.body_reads.append(mail.uid)
        return self.messages[mail.uid]  # Deliberately the same shared Mail instance on each read.


@pytest.fixture
def mailbox(tmp_path, monkeypatch):
    for name in ('data', 'state', 'outputs'):
        folder = tmp_path / name
        folder.mkdir()
        monkeypatch.setenv(name.upper() + '_DIR', str(folder))
    monkeypatch.setattr(mail_tools.imaplib, 'IMAP4_SSL', lambda *_a, **_k: pytest.fail('No network mailbox allowed'))
    monkeypatch.setattr(mail_tools.smtplib, 'SMTP_SSL', lambda *_a, **_k: pytest.fail('No network mailbox allowed'))
    get_settings.cache_clear()
    path = tmp_path / 'state/jobs.sqlite'
    connection = db.connect(path)
    try:
        yield connection, path
    finally:
        connection.close()
        get_settings.cache_clear()


def select(inbox, **kwargs):
    """Use the actual action registration, privacy checks, polling and selection."""
    return inbox.wait_for_verification('https://vendor.com', SINCE, timeout_s=0, **kwargs)


def test_candidate_binding_is_a_copy_and_only_its_exact_action_is_consumed(mailbox):
    conn, _ = mailbox
    original = message()
    inbox = OfflineInbox(conn, [original])
    selected, _ = select(inbox)
    later_action = inbox.begin_action('https://vendor.com', since=SINCE)
    assert selected is not original and original.action_id is None
    assert selected.action_id is not None and selected.action_id != later_action
    assert inbox.mark_used(selected, 'The exact action was accepted') is True
    actions = {row['id']: dict(row) for row in conn.execute('SELECT * FROM agent_actions')}
    assert actions[selected.action_id]['status'] == 'consumed'
    assert actions[later_action]['status'] == 'open' and actions[later_action]['consumed_message_id'] is None


def test_two_actions_select_distinct_messages_and_skip_owned_bodies(mailbox):
    conn, _ = mailbox
    inbox = OfflineInbox(conn, [message('1'), message('2')])
    first, _ = select(inbox)
    inbox.body_reads.clear()
    second, _ = select(inbox)
    assert first.message_id != second.message_id and first.action_id != second.action_id
    assert inbox.body_reads == ['1'], 'Reserved message must be rejected on headers, before fetching its body'
    assert inbox.mark_used(first) is True
    assert conn.execute('SELECT consumed_message_id FROM agent_actions WHERE id=?', (second.action_id,)).fetchone()[0] is None
    assert inbox.mark_used(second) is True


def test_two_connections_racing_one_message_have_one_candidate_owner(mailbox):
    conn, path = mailbox
    barrier = threading.Barrier(2)
    shared = message()

    def attempt(_index):
        connection = db.connect(path)
        inbox = OfflineInbox(connection, [shared])
        def classifier(mail):
            barrier.wait(timeout=3)
            return mail_tools.classify_verification(mail)
        try:
            try:
                mail, _ = select(inbox, classify=classifier)
                return mail.action_id
            except TimeoutError:
                return None
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(attempt, (1, 2)))
    assert sum(value is not None for value in outcomes) == 1
    assert shared.action_id is None
    assert conn.execute("SELECT COUNT(*) FROM agent_actions WHERE candidate_message_id=?", (shared.message_id,)).fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM agent_actions WHERE consumed_message_id IS NOT NULL").fetchone()[0] == 0


@pytest.mark.parametrize('change', ['unbound', 'wrong_action', 'wrong_message'])
def test_wrong_or_unbound_mail_cannot_consume_even_a_single_candidate(mailbox, change):
    conn, _ = mailbox
    inbox = OfflineInbox(conn, [message()])
    selected, _ = select(inbox)
    if change == 'unbound':
        changed = inbox.fetch('1')
    elif change == 'wrong_action':
        changed = replace(selected, action_id=inbox.begin_action('https://vendor.com', since=SINCE))
    else:
        changed = replace(selected, message_id='<different@vendor.com>')
    assert inbox.mark_used(changed) is False
    assert conn.execute("SELECT COUNT(*) FROM agent_actions WHERE status='consumed'").fetchone()[0] == 0
    assert inbox.mark_used(selected) is True


def test_repeated_mark_is_not_a_second_consumption_or_evidence_rewrite(mailbox):
    conn, _ = mailbox
    inbox = OfflineInbox(conn, [message()])
    selected, _ = select(inbox)
    assert inbox.mark_used(selected, 'Original accepted proof') is True
    saved = dict(conn.execute('SELECT * FROM agent_actions WHERE id=?', (selected.action_id,)).fetchone())
    later = inbox.begin_action('https://vendor.com', since=SINCE)
    assert inbox.mark_used(selected, 'Must not replace proof') is False
    assert dict(conn.execute('SELECT * FROM agent_actions WHERE id=?', (selected.action_id,)).fetchone()) == saved
    assert conn.execute('SELECT consumed_message_id FROM agent_actions WHERE id=?', (later,)).fetchone()[0] is None


def test_failed_or_abandoned_verification_is_not_consumption(mailbox):
    conn, _ = mailbox
    inbox = OfflineInbox(conn, [message()])
    selected, _ = select(inbox)
    assert not inbox.is_agent_mail(selected)
    with pytest.raises(PermissionError):
        inbox.consume_and_trash(selected, 'otp')
    with pytest.raises(TimeoutError):
        select(inbox)  # Another action cannot reuse an unaccepted candidate either.
    assert conn.execute("SELECT COUNT(*) FROM agent_actions WHERE status='consumed'").fetchone()[0] == 0


def test_preexisting_ambiguous_legacy_candidates_are_not_inferred_or_consumed(mailbox):
    conn, _ = mailbox
    inbox = OfflineInbox(conn, [message()])
    selected, _ = select(inbox)
    other = inbox.begin_action('https://vendor.com', since=SINCE)
    with conn:
        conn.execute('UPDATE agent_actions SET candidate_message_id=? WHERE id=?', (selected.message_id, other))
    assert inbox.mark_used(selected) is False
    assert conn.execute("SELECT COUNT(*) FROM agent_actions WHERE status='consumed'").fetchone()[0] == 0


def test_deferred_receipt_preserves_binding_through_a_fresh_header_copy(mailbox):
    conn, _ = mailbox
    original = message()
    inbox = OfflineInbox(conn, [original])
    selected, _ = select(inbox)
    receipt = portal_receipts.new_receipt(selected,
        portal_receipts.Submission('https://vendor.com', 'POST', True, time.monotonic()), ADDRESS)
    assert receipt.action_id == selected.action_id
    receipt.proven = True  # Passive identity proof has its separate browser suite.
    fresh = portal_receipts.authorise_consume(inbox, receipt)
    assert fresh is not None and fresh.action_id == selected.action_id
    assert not fresh.has_text and original.action_id is None
    assert inbox.mark_used(fresh, 'Deferred identity proof accepted') is True
    assert portal_receipts.authorise_consume(inbox, receipt) is None


def test_old_unbound_receipt_cannot_authorize_cleanup_or_read_mail(mailbox):
    conn, _ = mailbox
    inbox = OfflineInbox(conn, [message()])
    receipt = portal_receipts.Receipt(uid='1', message_id=message().message_id, uidvalidity='42', folder='INBOX',
        recipient=ADDRESS, origin='https://vendor.com', started=time.monotonic())
    receipt.proven = True
    assert portal_receipts.authorise_consume(inbox, receipt) is None
    assert inbox.header_reads == [] and not receipt.spent
