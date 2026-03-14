"""Tests for authentication and authorization."""

import pytest


class TestLogin:
    def test_login_page_loads(self, client, admin_user, db, app):
        with app.app_context():
            resp = client.get('/auth/login')
            assert resp.status_code == 200

    def test_login_success_redirects(self, client, admin_user, mahlaka, app):
        with app.app_context():
            resp = client.post('/auth/login', data={
                'username': 'admin',
                'password': 'password123',
                'mahlaka_id': str(mahlaka.id),
            }, follow_redirects=False)
            assert resp.status_code == 302
            assert '/schedule' in resp.headers['Location']

    def test_login_wrong_password(self, client, admin_user, mahlaka, app):
        with app.app_context():
            resp = client.post('/auth/login', data={
                'username': 'admin',
                'password': 'wrong',
                'mahlaka_id': str(mahlaka.id),
            }, follow_redirects=True)
            assert resp.status_code == 200
            # Should stay on login page (not redirect to schedule)

    def test_login_nonexistent_user(self, client, mahlaka, db, app):
        with app.app_context():
            resp = client.post('/auth/login', data={
                'username': 'ghost',
                'password': 'password123',
                'mahlaka_id': str(mahlaka.id),
            }, follow_redirects=True)
            assert resp.status_code == 200


class TestLogout:
    def test_logout(self, client, logged_in_admin, app):
        with app.app_context():
            resp = client.get('/auth/logout', follow_redirects=False)
            assert resp.status_code == 302

            # After logout, accessing protected page should redirect to login
            resp2 = client.get('/soldiers/', follow_redirects=False)
            assert resp2.status_code == 302
            assert '/auth/login' in resp2.headers['Location']


class TestAuthorization:
    def test_unauthenticated_redirects_to_login(self, client, db, mahlaka, app):
        with app.app_context():
            resp = client.get('/soldiers/', follow_redirects=False)
            assert resp.status_code == 302
            assert '/auth/login' in resp.headers['Location']

    def test_viewer_cannot_access_admin_routes(self, client, logged_in_viewer, app):
        with app.app_context():
            # Admin-only routes should return 403
            admin_routes = [
                '/soldiers/',
                '/posts/',
                '/validations/',
            ]
            for route in admin_routes:
                resp = client.get(route)
                assert resp.status_code == 403, f"Viewer accessed {route}"

    def test_admin_can_access_admin_routes(self, client, logged_in_admin, app):
        with app.app_context():
            resp = client.get('/soldiers/')
            assert resp.status_code == 200

    def test_viewer_can_access_schedule(self, client, logged_in_viewer, app):
        with app.app_context():
            resp = client.get('/schedule/')
            assert resp.status_code == 200

    def test_viewer_can_access_analytics(self, client, logged_in_viewer, app):
        with app.app_context():
            resp = client.get('/analytics/')
            assert resp.status_code == 200
