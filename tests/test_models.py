"""Tests for data models — properties, defaults, relationships."""

import json
import pytest
from datetime import date, datetime, time, timedelta

from app.models.user import User
from app.models.soldier import Soldier
from app.models.post import Post, PostRoleRequirement
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.models.mahlaka_config import MahlakaConfig, get_config, DEFAULTS
from app.models.role import get_role_labels, get_role_map, get_roles_list

from tests.conftest import (
    make_soldier, make_guard_post, make_patrol_post, make_shift, make_assignment,
)


# ── User model ───────────────────────────────────────────────

class TestUserModel:
    def test_password_hashing(self, db, mahlaka):
        u = User(username='test', mahlaka_id=mahlaka.id)
        u.set_password('secret')
        assert u.password_hash != 'secret'
        assert u.check_password('secret') is True
        assert u.check_password('wrong') is False

    def test_is_admin_property(self, db, mahlaka):
        admin = User(username='a', role='admin', mahlaka_id=mahlaka.id)
        viewer = User(username='v', role='viewer', mahlaka_id=mahlaka.id)
        assert admin.is_admin is True
        assert viewer.is_admin is False

    def test_default_role_is_viewer(self, db, mahlaka):
        u = User(username='x', mahlaka_id=mahlaka.id)
        u.set_password('p')
        db.session.add(u)
        db.session.commit()
        assert u.role == 'viewer'


# ── Soldier model ────────────────────────────────────────────

class TestSoldierModel:
    def test_full_name(self, db, mahlaka):
        s = make_soldier(db, mahlaka, first='Avi', last='Cohen')
        assert s.full_name == 'Avi Cohen'

    def test_defaults(self, db, mahlaka):
        s = make_soldier(db, mahlaka)
        assert s.is_active is True
        assert s.is_available is True
        assert s.is_at_home is False
        assert s.role == 'soldier'

    def test_restricted_to_post(self, db, mahlaka):
        post = make_guard_post(db, mahlaka, name='Restricted Post')
        s = make_soldier(db, mahlaka, restricted_to_post_id=post.id)
        db.session.commit()
        assert s.restricted_to_post_id == post.id
        assert s.restricted_to_post.name == 'Restricted Post'


# ── Post model ───────────────────────────────────────────────

class TestPostModel:
    def test_excluded_roles_property(self, db, mahlaka):
        p = make_guard_post(db, mahlaka, name='Test Post')
        assert p.excluded_roles == []

        p.excluded_roles = ['commander', 'officer']
        db.session.commit()
        assert p.excluded_roles == ['commander', 'officer']
        assert json.loads(p.excluded_roles_json) == ['commander', 'officer']

    def test_total_soldiers_guard(self, db, mahlaka):
        p = make_guard_post(db, mahlaka, soldiers_required=3)
        assert p.total_soldiers_required == 3

    def test_total_soldiers_patrol_with_roles(self, db, mahlaka):
        p = make_patrol_post(db, mahlaka, drivers=1, commanders=1, soldiers=2)
        db.session.commit()
        assert p.total_soldiers_required == 4  # 1+1+2

    def test_post_type_values(self, db, mahlaka):
        g = make_guard_post(db, mahlaka)
        p = make_patrol_post(db, mahlaka)
        assert g.post_type == 'guard'
        assert p.post_type == 'patrol'


# ── Shift model ──────────────────────────────────────────────

class TestShiftModel:
    def test_is_night_shift_late(self, db, mahlaka):
        post = make_guard_post(db, mahlaka)
        d = date.today() + timedelta(days=7)
        s = make_shift(db, post, d, start_hour=22, duration=4)
        assert s.is_night_shift is True

    def test_is_night_shift_early_morning(self, db, mahlaka):
        post = make_guard_post(db, mahlaka)
        d = date.today() + timedelta(days=7)
        s = make_shift(db, post, d, start_hour=2, duration=4)
        assert s.is_night_shift is True

    def test_is_not_night_shift(self, db, mahlaka):
        post = make_guard_post(db, mahlaka)
        d = date.today() + timedelta(days=7)
        s = make_shift(db, post, d, start_hour=10, duration=4)
        assert s.is_night_shift is False

    def test_standby_source_link(self, db, mahlaka):
        post = make_guard_post(db, mahlaka)
        d = date.today() + timedelta(days=7)
        patrol = make_shift(db, post, d, start_hour=6, duration=4,
                            shift_type='patrol')
        standby = make_shift(db, post, d, start_hour=10, duration=4,
                             shift_type='standby', source_shift_id=patrol.id)
        db.session.commit()
        assert standby.source_shift_id == patrol.id
        assert standby.source_shift.id == patrol.id


# ── ShiftAssignment model ───────────────────────────────────

class TestAssignmentModel:
    def test_unique_constraint(self, db, mahlaka):
        post = make_guard_post(db, mahlaka)
        d = date.today() + timedelta(days=7)
        shift = make_shift(db, post, d)
        soldier = make_soldier(db, mahlaka)
        make_assignment(db, shift, soldier)
        db.session.commit()

        # Creating a duplicate should fail
        dup = ShiftAssignment(shift_id=shift.id, soldier_id=soldier.id)
        db.session.add(dup)
        with pytest.raises(Exception):
            db.session.flush()

    def test_default_status(self, db, mahlaka):
        post = make_guard_post(db, mahlaka)
        d = date.today() + timedelta(days=7)
        shift = make_shift(db, post, d)
        soldier = make_soldier(db, mahlaka)
        a = make_assignment(db, shift, soldier)
        assert a.status == 'assigned'
        assert a.assigned_by == 'auto'


# ── MahlakaConfig ────────────────────────────────────────────

class TestMahlakaConfig:
    def test_get_config_auto_creates(self, db, mahlaka):
        # Delete existing config to test auto-creation
        MahlakaConfig.query.filter_by(mahlaka_id=mahlaka.id).delete()
        db.session.commit()

        cfg = get_config(mahlaka.id)
        assert cfg is not None
        assert cfg.minimum_rest_hours == DEFAULTS['minimum_rest_hours']
        assert cfg.enable_driver_reservation == DEFAULTS['enable_driver_reservation']

    def test_defaults_match(self, db, mahlaka):
        cfg = get_config(mahlaka.id)
        for key, val in DEFAULTS.items():
            assert getattr(cfg, key) == val, f"Default mismatch for {key}"

    def test_update_config(self, db, mahlaka):
        cfg = get_config(mahlaka.id)
        cfg.minimum_rest_hours = 10
        cfg.enable_driver_reservation = False
        db.session.commit()

        cfg2 = get_config(mahlaka.id)
        assert cfg2.minimum_rest_hours == 10
        assert cfg2.enable_driver_reservation is False


# ── Roles ────────────────────────────────────────────────────

class TestRoles:
    def test_default_roles_seeded(self, db, mahlaka):
        labels = get_role_labels(mahlaka.id)
        assert 'soldier' in labels
        assert 'commander' in labels
        assert 'driver' in labels
        assert 'officer' in labels

    def test_role_map_soldier_slot_includes_expected(self, db, mahlaka):
        role_map = get_role_map(mahlaka.id)
        soldier_slot_roles = role_map.get('soldier', set())
        assert 'soldier' in soldier_slot_roles
        assert 'driver' in soldier_slot_roles
        assert 'sarsap' in soldier_slot_roles
        # sambatz has requirement_slot='soldier', so it's in the soldier slot
        assert 'sambatz' in soldier_slot_roles
        # commander/officer should NOT be in the soldier slot
        assert 'commander' not in soldier_slot_roles
        assert 'officer' not in soldier_slot_roles

    def test_role_map_commander_slot(self, db, mahlaka):
        role_map = get_role_map(mahlaka.id)
        cmd_roles = role_map.get('commander_officer', set())
        assert 'commander' in cmd_roles
        assert 'officer' in cmd_roles
        assert 'soldier' not in cmd_roles

    def test_role_map_driver_slot(self, db, mahlaka):
        role_map = get_role_map(mahlaka.id)
        driver_roles = role_map.get('driver', set())
        assert 'driver' in driver_roles
        assert len(driver_roles) == 1

    def test_get_roles_list(self, db, mahlaka):
        roles = get_roles_list(mahlaka.id)
        keys = [r.key for r in roles]
        assert 'soldier' in keys
        assert 'sambatz' in keys
