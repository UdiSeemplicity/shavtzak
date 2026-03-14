"""Tests for the audit log system."""

import pytest
from app.models.audit_log import AuditLog
from tests.conftest import make_soldier


class TestAuditService:
    def test_log_action_creates_record(self, client, logged_in_admin, db, mahlaka, app):
        """log_action should create an AuditLog record when called inside a request."""
        # Use a real route to trigger log_action — soldier create logs 'soldier.create'
        resp = client.post('/soldiers/new', data={
            'first_name': 'Service',
            'last_name': 'Test',
            'role': 'soldier',
        }, follow_redirects=True)
        assert resp.status_code == 200

        with app.app_context():
            entries = AuditLog.query.all()
            assert len(entries) == 1
            entry = entries[0]
            assert entry.action == 'soldier.create'
            assert entry.entity_type == 'soldier'
            assert entry.entity_id is not None
            assert entry.user_id == logged_in_admin.id
            assert entry.mahlaka_id == mahlaka.id
            assert entry.created_at is not None


class TestAuditPage:
    def test_audit_page_loads_for_admin(self, client, logged_in_admin, app):
        resp = client.get('/audit/')
        assert resp.status_code == 200
        assert 'יומן פעולות' in resp.data.decode()

    def test_audit_page_blocked_for_viewer(self, client, logged_in_viewer, app):
        resp = client.get('/audit/')
        assert resp.status_code == 403

    def test_audit_page_shows_entries(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            entry = AuditLog(
                user_id=logged_in_admin.id,
                mahlaka_id=mahlaka.id,
                action='test.show',
                entity_type='test',
                details='visible entry',
            )
            db.session.add(entry)
            db.session.commit()

        resp = client.get('/audit/')
        assert resp.status_code == 200
        assert 'visible entry' in resp.data.decode()


class TestAuditIntegration:
    def test_soldier_create_logs_audit(self, client, logged_in_admin, db, mahlaka, app):
        """Creating a soldier should produce an audit log entry."""
        resp = client.post('/soldiers/new', data={
            'first_name': 'Audit',
            'last_name': 'Test',
            'role': 'soldier',
        }, follow_redirects=True)
        assert resp.status_code == 200

        with app.app_context():
            entries = AuditLog.query.filter_by(action='soldier.create').all()
            assert len(entries) == 1
            assert 'Audit Test' in entries[0].details

    def test_soldier_delete_logs_audit(self, client, logged_in_admin, db, mahlaka, app):
        """Deleting a soldier should produce an audit log entry."""
        with app.app_context():
            soldier = make_soldier(db, mahlaka, first='Del', last='Audit')
            db.session.commit()
            soldier_id = soldier.id

        resp = client.post(f'/soldiers/{soldier_id}/delete', follow_redirects=True)
        assert resp.status_code == 200

        with app.app_context():
            entries = AuditLog.query.filter_by(action='soldier.delete').all()
            assert len(entries) == 1

    def test_invite_user_logs_audit(self, client, logged_in_admin, db, mahlaka, app):
        """Inviting a user should produce an audit log entry."""
        with app.app_context():
            soldier = make_soldier(db, mahlaka, first='Invite', last='Audit')
            db.session.commit()
            soldier_id = soldier.id

        resp = client.post('/mahlakas/users/invite', data={
            'soldier_id': soldier_id,
            'username': 'inviteaudit',
            'role': 'viewer',
        })
        assert resp.status_code == 200

        with app.app_context():
            entries = AuditLog.query.filter_by(action='user.invite').all()
            assert len(entries) == 1
            assert 'inviteaudit' in entries[0].details


class TestResetPassword:
    def test_reset_password_generates_link(self, client, logged_in_admin, db, mahlaka, app):
        """Admin can reset another user's password and get an invitation link."""
        from app.models.user import User
        with app.app_context():
            u = User(username='resetme', role='viewer', display_name='Reset Me',
                     mahlaka_id=mahlaka.id, invitation_accepted=True)
            u.set_password('oldpass')
            db.session.add(u)
            db.session.commit()
            uid = u.id

        resp = client.post(f'/mahlakas/users/{uid}/reset-password')
        assert resp.status_code == 200
        assert 'קישור הזמנה' in resp.data.decode() or 'invite' in resp.data.decode().lower()

        with app.app_context():
            u = User.query.get(uid)
            assert u.invitation_accepted is False

            entries = AuditLog.query.filter_by(action='user.reset_password').all()
            assert len(entries) == 1

    def test_cannot_reset_own_password(self, client, logged_in_admin, app):
        """Admin cannot reset their own password."""
        resp = client.post(f'/mahlakas/users/{logged_in_admin.id}/reset-password',
                           follow_redirects=True)
        assert resp.status_code == 200
        assert 'לא ניתן' in resp.data.decode()
