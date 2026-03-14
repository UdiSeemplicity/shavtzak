"""Tests for validations dashboard and settings management."""

import pytest
from app.models.mahlaka_config import get_config, DEFAULTS
from app.models.role import Role


class TestValidationsDashboard:
    def test_dashboard_loads(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            resp = client.get('/validations/')
            assert resp.status_code == 200

    def test_viewer_cannot_access(self, client, logged_in_viewer, db, mahlaka, app):
        with app.app_context():
            resp = client.get('/validations/')
            assert resp.status_code == 403


class TestSettings:
    def test_save_settings(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            resp = client.post('/validations/save-settings', data={
                'minimum_rest_hours': '10',
                'fallback_rest_hours': '5',
                'fairness_window_days': '3',
                'history_window_days': '14',
                'weight_total_shifts': '12.0',
                'weight_type_shifts': '6.0',
                'weight_night_shifts': '9.0',
                'weight_rest_per_hour': '0.7',
                'weight_post_repeat': '10.0',
                'weight_post_concentration': '20.0',
                'weight_restricted_role': '35.0',
                'weight_tired_penalty': '55.0',
                'tiebreaker_max': '0.8',
                'concentration_threshold': '90',
                'imbalance_threshold': '4',
                # Checkboxes present = True
                'standby_counts_as_rest': 'on',
                'enable_driver_reservation': 'on',
                'enable_minimum_coverage': 'on',
            }, follow_redirects=True)
            assert resp.status_code == 200

            cfg = get_config(mahlaka.id)
            assert cfg.minimum_rest_hours == 10
            assert cfg.fallback_rest_hours == 5
            assert cfg.fairness_window_days == 3
            assert cfg.standby_counts_as_rest is True
            assert cfg.enable_driver_reservation is True

    def test_save_settings_unchecked_booleans(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            # Checkboxes NOT present = False
            resp = client.post('/validations/save-settings', data={
                'minimum_rest_hours': '8',
                'fallback_rest_hours': '6',
                'fairness_window_days': '2',
                'history_window_days': '11',
                'weight_total_shifts': '10.0',
                'weight_type_shifts': '5.0',
                'weight_night_shifts': '8.0',
                'weight_rest_per_hour': '0.5',
                'weight_post_repeat': '8.0',
                'weight_post_concentration': '15.0',
                'weight_restricted_role': '30.0',
                'weight_tired_penalty': '50.0',
                'tiebreaker_max': '0.5',
                'concentration_threshold': '85',
                'imbalance_threshold': '3',
                # No checkbox fields = False
            }, follow_redirects=True)
            assert resp.status_code == 200

            cfg = get_config(mahlaka.id)
            assert cfg.standby_counts_as_rest is False
            assert cfg.enable_driver_reservation is False
            assert cfg.enable_minimum_coverage is False

    def test_reset_settings(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            # Modify
            cfg = get_config(mahlaka.id)
            cfg.minimum_rest_hours = 99
            db.session.commit()

            # Reset
            resp = client.post('/validations/reset-settings',
                               follow_redirects=True)
            assert resp.status_code == 200

            cfg2 = get_config(mahlaka.id)
            assert cfg2.minimum_rest_hours == DEFAULTS['minimum_rest_hours']


class TestRoleManagement:
    def test_add_role(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            resp = client.post('/validations/roles/add', data={
                'role_key': 'medic',
                'role_label': 'חובש',
                'requirement_slot': 'soldier',
            }, follow_redirects=True)
            assert resp.status_code == 200
            r = Role.query.filter_by(key='medic', mahlaka_id=mahlaka.id).first()
            assert r is not None
            assert r.label == 'חובש'

    def test_add_duplicate_role_fails(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            # 'soldier' already exists from seed
            resp = client.post('/validations/roles/add', data={
                'role_key': 'soldier',
                'role_label': 'חייל כפול',
                'requirement_slot': 'soldier',
            }, follow_redirects=True)
            assert resp.status_code == 200
            # Should not create a duplicate
            count = Role.query.filter_by(key='soldier', mahlaka_id=mahlaka.id).count()
            assert count == 1

    def test_delete_role_no_soldiers(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            r = Role(key='temp', label='Temp', mahlaka_id=mahlaka.id)
            db.session.add(r)
            db.session.commit()

            resp = client.post(f'/validations/roles/{r.id}/delete',
                               follow_redirects=True)
            assert resp.status_code == 200
            assert Role.query.get(r.id) is None

    def test_delete_role_with_soldiers_blocked(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            from tests.conftest import make_soldier
            # Create a soldier with role 'soldier'
            make_soldier(db, mahlaka, role='soldier')
            db.session.commit()
            r = Role.query.filter_by(key='soldier', mahlaka_id=mahlaka.id).first()

            resp = client.post(f'/validations/roles/{r.id}/delete',
                               follow_redirects=True)
            assert resp.status_code == 200
            # Role should still exist
            assert Role.query.get(r.id) is not None
