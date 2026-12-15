from datetime import datetime, timedelta, timezone
from dataclasses import replace
from unittest.mock import Mock, patch
import smtplib
import pytest
from lead_engine.controlled_smtp import Approval, _status, _transaction, check


def approval():
    return Approval('mail.example.org', 'sender@example.org', 'recipient@example.org',
                    'fixture-domain-operator', datetime.now(timezone.utc) + timedelta(hours=1))


@pytest.mark.parametrize('code, reply, expected', [
    (250, b'2.1.5 OK', 'accepted_unconfirmed'),
    (251, b'Forwarded', 'accepted_unconfirmed'),
    (252, b'Cannot verify', 'accepted_unconfirmed'),
    (550, b'5.1.1 No such user', 'recipient_rejected'),
    (550, b'5.7.1 Policy', 'policy_or_other_rejection'),
    (550, b'Rejected', 'policy_or_other_rejection'),
    (450, b'4.2.0 Deferred', 'temporary_failure'),
])
def test_conservative_status(code, reply, expected):
    result = _status(code, reply)
    assert result['state'] == expected
    assert result['mailbox_verified'] is False
    assert result['deliverability'] == 'unknown'


def test_no_network_by_default():
    with patch('lead_engine.controlled_smtp.smtplib.SMTP') as smtp:
        with pytest.raises(PermissionError): check(approval())
        smtp.assert_not_called()


@pytest.mark.parametrize('changes', [
    {'permission_ref': ''}, {'host': '127.0.0.1'},
    {'expires_at': datetime(2020, 1, 1, tzinfo=timezone.utc)},
])
def test_rejected_approval_before_connect(changes):
    with patch('lead_engine.controlled_smtp.smtplib.SMTP') as smtp:
        with pytest.raises(PermissionError): check(replace(approval(), **changes), live=True)
        smtp.assert_not_called()


def test_single_recipient_no_data():
    client = Mock(spec=smtplib.SMTP)
    client.mail.return_value = (250, b'OK')
    client.rcpt.return_value = (250, b'OK')
    assert _transaction(client, approval())['state'] == 'accepted_unconfirmed'
    client.rcpt.assert_called_once_with('recipient@example.org')
    client.rset.assert_called_once()
    client.data.assert_not_called()
    client.sendmail.assert_not_called()


def test_sender_rejected_no_recipient():
    client = Mock(spec=smtplib.SMTP)
    client.mail.return_value = (550, b'Policy')
    assert _transaction(client, approval())['state'] == 'sender_not_accepted'
    client.rcpt.assert_not_called()


def test_starttls_required_before_transaction():
    with patch('lead_engine.controlled_smtp.smtplib.SMTP') as factory:
        client = factory.return_value.__enter__.return_value
        client.ehlo.return_value = (250, b'OK')
        client.has_extn.return_value = False
        assert check(approval(), live=True)['state'] == 'tls_unavailable'
        client.mail.assert_not_called()


def test_tls_failure_no_retry():
    with patch('lead_engine.controlled_smtp.smtplib.SMTP') as factory:
        client = factory.return_value.__enter__.return_value
        client.ehlo.return_value = (250, b'OK')
        client.has_extn.return_value = True
        client.starttls.side_effect = OSError('TLS failed')
        assert check(approval(), live=True)['state'] == 'transport_unavailable'
        factory.assert_called_once()
        client.rcpt.assert_not_called()


def test_real_loopback_protocol_never_submits_message():
    import socketserver
    from threading import Thread

    commands = []

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.wfile.write(b'220 fixture.example.org SMTP\r\n')
            while line := self.rfile.readline():
                command = line.strip().decode('ascii')
                commands.append(command)
                verb = command.split(' ', 1)[0].upper()
                if verb == 'QUIT':
                    self.wfile.write(b'221 closing\r\n')
                    return
                if verb == 'RCPT':
                    self.wfile.write(b'550 5.1.1 fixture recipient unavailable\r\n')
                else:
                    self.wfile.write(b'250 OK\r\n')

    with socketserver.TCPServer(('127.0.0.1', 0), Handler) as server:
        worker = Thread(target=server.handle_request, daemon=True)
        worker.start()
        with smtplib.SMTP('127.0.0.1', server.server_address[1], timeout=3) as client:
            client.ehlo()
            assert _transaction(client, approval())['state'] == 'recipient_rejected'
        worker.join(timeout=3)
    assert [cmd.split(' ', 1)[0].upper() for cmd in commands] == ['EHLO', 'MAIL', 'RCPT', 'RSET', 'QUIT']
