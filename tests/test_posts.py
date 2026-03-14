"""Tests for post CRUD and role requirements."""

import pytest
from app.models.post import Post, PostRoleRequirement
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from tests.conftest import (
    make_guard_post, make_patrol_post, make_shift, make_soldier,
    make_assignment, future_date,
)


class TestPostList:
    def test_list_posts(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            make_guard_post(db, mahlaka, name='Post Alpha')
            db.session.commit()
            resp = client.get('/posts/')
            assert resp.status_code == 200


class TestPostCreate:
    def test_create_guard_post(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            resp = client.post('/posts/new', data={
                'name': 'New Guard',
                'post_type': 'guard',
                'soldiers_required': '2',
                'shift_duration_hours': '6',
                'shift_start_time': '08:00',
            }, follow_redirects=True)
            assert resp.status_code == 200
            p = Post.query.filter_by(name='New Guard').first()
            assert p is not None
            assert p.post_type == 'guard'
            assert p.soldiers_required == 2
            assert p.shift_duration_hours == 6

    def test_create_post_with_excluded_roles(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            resp = client.post('/posts/new', data={
                'name': 'Restricted Post',
                'post_type': 'guard',
                'soldiers_required': '1',
                'shift_duration_hours': '4',
                'shift_start_time': '06:00',
                'excluded_roles': ['commander', 'officer'],
            }, follow_redirects=True)
            assert resp.status_code == 200
            p = Post.query.filter_by(name='Restricted Post').first()
            assert p is not None
            assert 'commander' in p.excluded_roles
            assert 'officer' in p.excluded_roles


class TestPostEdit:
    def test_edit_post(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            p = make_guard_post(db, mahlaka, name='Edit Me')
            db.session.commit()
            resp = client.post(f'/posts/{p.id}/edit', data={
                'name': 'Edited',
                'post_type': 'guard',
                'soldiers_required': '5',
                'shift_duration_hours': '8',
                'shift_start_time': '10:00',
            }, follow_redirects=True)
            assert resp.status_code == 200
            p2 = Post.query.get(p.id)
            assert p2.name == 'Edited'
            assert p2.soldiers_required == 5


class TestPostDelete:
    def test_delete_post_marks_inactive(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            p = make_guard_post(db, mahlaka, name='Del Post')
            db.session.commit()
            resp = client.post(f'/posts/{p.id}/delete', follow_redirects=True)
            assert resp.status_code == 200
            p2 = db.session.get(Post, p.id)
            assert p2.is_active is False

    def test_delete_post_removes_shifts_and_assignments(
        self, client, logged_in_admin, db, mahlaka, app
    ):
        with app.app_context():
            p = make_guard_post(db, mahlaka)
            s = make_soldier(db, mahlaka)
            d = future_date(7)
            shift = make_shift(db, p, d)
            make_assignment(db, shift, s)
            db.session.commit()
            assert Shift.query.count() >= 1
            assert ShiftAssignment.query.count() >= 1

            client.post(f'/posts/{p.id}/delete', follow_redirects=True)
            # Shifts and assignments for this post should be cleaned
            remaining_shifts = Shift.query.filter_by(post_id=p.id).all()
            assert len(remaining_shifts) == 0


class TestPostRoleRequirements:
    def test_patrol_post_role_requirements(self, db, mahlaka):
        p = make_patrol_post(db, mahlaka, drivers=2, commanders=1, soldiers=3)
        db.session.commit()
        reqs = PostRoleRequirement.query.filter_by(post_id=p.id).all()
        req_dict = {r.role: r.count for r in reqs}
        assert req_dict['driver'] == 2
        assert req_dict['commander_officer'] == 1
        assert req_dict['soldier'] == 3
        assert p.total_soldiers_required == 6
