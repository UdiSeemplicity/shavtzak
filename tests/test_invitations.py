"""Tests for the soldier invitation system."""

import pytest
from datetime import datetime, timezone

from app.models.user import User
from app.models.soldier import Soldier
from app.services.invitation import generate_invitation_token, verify_invitation_token
from tests.conftest import make_soldier


class TestInviteForm:
    def test_invite_form_loads(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            resp = client.get('/mahlakas/users/invite')
            assert resp.status_code == 200

    def test_invite_form_blocked_for_viewer(self, client, logged_in_viewer, db, mahlaka, app):
        with app.app_context():
            resp = client.get('/mahlakas/users/invite')
            assert resp.status_code == 403

    def test_invite_creates_user_links_soldier(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            soldier = make_soldier(db, mahlaka, first='Yossi', last='Cohen')
            db.session.commit()

            resp = client.post('/mahlakas/users/invite', data={
                'soldier_id': soldier.id,
                'username': 'yossi',
                'role': 'viewer',
            })
            assert resp.status_code == 200  # Shows invite_success template

            # User created with invitation_accepted=False
            user = User.query.filter_by(username='yossi').first()
            assert user is not None
            assert user.invitation_accepted is False
            assert user.invited_at is not None
            assert user.display_name == 'Yossi Cohen'
            assert user.role == 'viewer'

            # Soldier linked to user
            db.session.refresh(soldier)
            assert soldier.user_id == user.id

    def test_invite_auto_generates_username(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            soldier = make_soldier(db, mahlaka, first='Avi', last='Levi')
            db.session.commit()

            resp = client.post('/mahlakas/users/invite', data={
                'soldier_id': soldier.id,
                'username': '',  # empty — should auto-generate
                'role': 'viewer',
            })
            assert resp.status_code == 200

            user = User.query.filter_by(username='avi').first()
            assert user is not None

    def test_invite_duplicate_username_rejected(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            s1 = make_soldier(db, mahlaka, first='Dan', last='A')
            s2 = make_soldier(db, mahlaka, first='Dan', last='B')
            db.session.commit()

            # First invite succeeds
            client.post('/mahlakas/users/invite', data={
                'soldier_id': s1.id,
                'username': 'dan',
                'role': 'viewer',
            })
            # Second with same username fails
            resp = client.post('/mahlakas/users/invite', data={
                'soldier_id': s2.id,
                'username': 'dan',
                'role': 'viewer',
            }, follow_redirects=True)
            assert resp.status_code == 200
            # Only one user with that username
            assert User.query.filter_by(username='dan').count() == 1

    def test_invite_only_shows_unlinked_soldiers(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            s1 = make_soldier(db, mahlaka, first='Linked', last='One')
            s2 = make_soldier(db, mahlaka, first='Free', last='Two')
            db.session.commit()

            # Invite s1 first
            client.post('/mahlakas/users/invite', data={
                'soldier_id': s1.id,
                'username': 'linked',
                'role': 'viewer',
            })

            # The form should now only show s2
            resp = client.get('/mahlakas/users/invite')
            html = resp.data.decode('utf-8')
            assert 'Free' in html
            assert 'Linked' not in html


class TestAcceptInvite:
    def _create_invited_user(self, db, mahlaka, app):
        """Helper: create a soldier + invited user, return (user, soldier, token)."""
        soldier = make_soldier(db, mahlaka, first='Test', last='Invite')
        user = User(
            username='testinvite',
            role='viewer',
            display_name='Test Invite',
            mahlaka_id=mahlaka.id,
            invitation_accepted=False,
            invited_at=datetime.now(timezone.utc),
        )
        user.password_hash = ''
        db.session.add(user)
        db.session.flush()
        soldier.user_id = user.id
        db.session.commit()
        token = generate_invitation_token(user.id)
        return user, soldier, token

    def test_accept_invite_page_loads(self, client, db, mahlaka, app):
        with app.app_context():
            user, soldier, token = self._create_invited_user(db, mahlaka, app)
            resp = client.get(f'/auth/accept-invite/{token}')
            assert resp.status_code == 200
            html = resp.data.decode('utf-8')
            assert 'Test Invite' in html

    def test_accept_invite_sets_password(self, client, db, mahlaka, app):
        with app.app_context():
            user, soldier, token = self._create_invited_user(db, mahlaka, app)

            resp = client.post(f'/auth/accept-invite/{token}', data={
                'password': 'mypassword123',
                'confirm_password': 'mypassword123',
            }, follow_redirects=True)
            assert resp.status_code == 200

            db.session.refresh(user)
            assert user.invitation_accepted is True
            assert user.check_password('mypassword123')

    def test_accept_invite_password_mismatch(self, client, db, mahlaka, app):
        with app.app_context():
            user, soldier, token = self._create_invited_user(db, mahlaka, app)

            resp = client.post(f'/auth/accept-invite/{token}', data={
                'password': 'password1',
                'confirm_password': 'password2',
            })
            assert resp.status_code == 200
            db.session.refresh(user)
            assert user.invitation_accepted is False  # Still pending

    def test_accept_invite_password_too_short(self, client, db, mahlaka, app):
        with app.app_context():
            user, soldier, token = self._create_invited_user(db, mahlaka, app)

            resp = client.post(f'/auth/accept-invite/{token}', data={
                'password': '123',
                'confirm_password': '123',
            })
            assert resp.status_code == 200
            db.session.refresh(user)
            assert user.invitation_accepted is False

    def test_accept_invite_already_accepted(self, client, db, mahlaka, app):
        with app.app_context():
            user, soldier, token = self._create_invited_user(db, mahlaka, app)
            user.invitation_accepted = True
            user.set_password('existing')
            db.session.commit()

            resp = client.get(f'/auth/accept-invite/{token}', follow_redirects=True)
            assert resp.status_code == 200
            # Should redirect to login with error

    def test_accept_invite_invalid_token(self, client, db, mahlaka, app):
        with app.app_context():
            resp = client.get('/auth/accept-invite/invalid-token-here', follow_redirects=True)
            assert resp.status_code == 200
            # Should redirect to login with error


class TestPendingUserLogin:
    def test_pending_user_cannot_login(self, client, db, mahlaka, app):
        with app.app_context():
            soldier = make_soldier(db, mahlaka, first='Blocked', last='User')
            user = User(
                username='blocked',
                role='viewer',
                display_name='Blocked User',
                mahlaka_id=mahlaka.id,
                invitation_accepted=False,
            )
            user.password_hash = ''
            db.session.add(user)
            db.session.flush()
            soldier.user_id = user.id
            db.session.commit()

            resp = client.post('/auth/login', data={
                'username': 'blocked',
                'password': 'whatever',
                'mahlaka_id': str(mahlaka.id),
            }, follow_redirects=True)
            assert resp.status_code == 200
            html = resp.data.decode('utf-8')
            assert 'להפעיל' in html  # Flash message about activating account


class TestResendInvitation:
    def test_resend_generates_link(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            soldier = make_soldier(db, mahlaka, first='Resend', last='Test')
            user = User(
                username='resend',
                role='viewer',
                display_name='Resend Test',
                mahlaka_id=mahlaka.id,
                invitation_accepted=False,
                invited_at=datetime.now(timezone.utc),
            )
            user.password_hash = ''
            db.session.add(user)
            db.session.flush()
            soldier.user_id = user.id
            db.session.commit()

            resp = client.post(f'/mahlakas/users/{user.id}/resend')
            assert resp.status_code == 200
            html = resp.data.decode('utf-8')
            assert 'accept-invite' in html  # Shows the invite URL

    def test_resend_blocked_for_accepted(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            # The admin_user is already accepted
            resp = client.post(f'/mahlakas/users/{logged_in_admin.id}/resend',
                               follow_redirects=True)
            assert resp.status_code == 200


class TestDeleteUserUnlinks:
    def test_delete_unlinks_soldier(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            soldier = make_soldier(db, mahlaka, first='Del', last='Test')
            user = User(
                username='deltest',
                role='viewer',
                display_name='Del Test',
                mahlaka_id=mahlaka.id,
                invitation_accepted=False,
            )
            user.password_hash = ''
            db.session.add(user)
            db.session.flush()
            soldier.user_id = user.id
            db.session.commit()
            user_id = user.id

            resp = client.post(f'/mahlakas/users/{user_id}/delete', follow_redirects=True)
            assert resp.status_code == 200

            # User deleted
            assert User.query.filter_by(username='deltest').first() is None
            # Soldier still exists but unlinked
            db.session.refresh(soldier)
            assert soldier.user_id is None


class TestLinkSoldier:
    def test_link_soldier_to_existing_user(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            soldier = make_soldier(db, mahlaka, first='Link', last='Me')
            # Create a user without a soldier (like the admin)
            user = User(
                username='nolink',
                role='viewer',
                display_name='No Link',
                mahlaka_id=mahlaka.id,
            )
            user.set_password('pass123')
            db.session.add(user)
            db.session.commit()

            resp = client.post(f'/mahlakas/users/{user.id}/link-soldier', data={
                'soldier_id': soldier.id,
            }, follow_redirects=True)
            assert resp.status_code == 200

            db.session.refresh(soldier)
            assert soldier.user_id == user.id

    def test_link_soldier_already_linked(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            soldier = make_soldier(db, mahlaka, first='Taken', last='Soldier')
            user1 = User(username='u1', role='viewer', display_name='U1', mahlaka_id=mahlaka.id)
            user1.set_password('pass123')
            user2 = User(username='u2', role='viewer', display_name='U2', mahlaka_id=mahlaka.id)
            user2.set_password('pass123')
            db.session.add_all([user1, user2])
            db.session.flush()
            soldier.user_id = user1.id
            db.session.commit()

            # Try to link the same soldier to user2
            resp = client.post(f'/mahlakas/users/{user2.id}/link-soldier', data={
                'soldier_id': soldier.id,
            }, follow_redirects=True)
            assert resp.status_code == 200
            # Soldier still linked to user1
            db.session.refresh(soldier)
            assert soldier.user_id == user1.id

    def test_link_user_already_has_soldier(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            s1 = make_soldier(db, mahlaka, first='First', last='Soldier')
            s2 = make_soldier(db, mahlaka, first='Second', last='Soldier')
            user = User(username='linked', role='viewer', display_name='Linked', mahlaka_id=mahlaka.id)
            user.set_password('pass123')
            db.session.add(user)
            db.session.flush()
            s1.user_id = user.id
            db.session.commit()

            # Try to link a second soldier
            resp = client.post(f'/mahlakas/users/{user.id}/link-soldier', data={
                'soldier_id': s2.id,
            }, follow_redirects=True)
            assert resp.status_code == 200
            # User still linked to s1 only
            db.session.refresh(s2)
            assert s2.user_id is None


class TestUnlinkSoldier:
    def test_unlink_soldier(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            soldier = make_soldier(db, mahlaka, first='Unlink', last='Me')
            user = User(username='unlink', role='viewer', display_name='Unlink', mahlaka_id=mahlaka.id)
            user.set_password('pass123')
            db.session.add(user)
            db.session.flush()
            soldier.user_id = user.id
            db.session.commit()

            resp = client.post(f'/mahlakas/users/{user.id}/unlink-soldier', follow_redirects=True)
            assert resp.status_code == 200

            db.session.refresh(soldier)
            assert soldier.user_id is None

    def test_unlink_when_no_soldier(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            user = User(username='nosoldier', role='viewer', display_name='No Soldier', mahlaka_id=mahlaka.id)
            user.set_password('pass123')
            db.session.add(user)
            db.session.commit()

            resp = client.post(f'/mahlakas/users/{user.id}/unlink-soldier', follow_redirects=True)
            assert resp.status_code == 200  # Redirected with flash


class TestTokenService:
    def test_generate_and_verify(self, app):
        with app.app_context():
            token = generate_invitation_token(42)
            result = verify_invitation_token(token)
            assert result == 42

    def test_invalid_token_returns_none(self, app):
        with app.app_context():
            result = verify_invitation_token('completely-invalid')
            assert result is None
