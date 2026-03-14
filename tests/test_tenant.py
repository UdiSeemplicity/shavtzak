"""Tests for multi-tenancy isolation."""

import pytest
from app.models.mahlaka import Mahlaka
from app.models.mahlaka_config import MahlakaConfig
from app.models.soldier import Soldier
from app.models.post import Post
from app.models.user import User
from app.models.role import seed_default_roles
from app.extensions import db as _db


class TestTenantIsolation:
    def test_soldiers_isolated_between_mahlakas(self, db, mahlaka, admin_user, client, app):
        """Admin of mahlaka A should not see mahlaka B soldiers."""
        with app.app_context():
            # Create mahlaka B with a soldier
            m_b = Mahlaka(name='unit_b')
            db.session.add(m_b)
            db.session.flush()
            cfg_b = MahlakaConfig(mahlaka_id=m_b.id)
            db.session.add(cfg_b)
            seed_default_roles(m_b.id)

            s_b = Soldier(
                first_name='Enemy', last_name='Soldier',
                mahlaka_id=m_b.id, is_active=True, is_available=True,
            )
            db.session.add(s_b)

            # Create mahlaka A soldier
            s_a = Soldier(
                first_name='Our', last_name='Soldier',
                mahlaka_id=mahlaka.id, is_active=True, is_available=True,
            )
            db.session.add(s_a)
            db.session.commit()

            # Login as admin of mahlaka A
            client.post('/auth/login', data={
                'username': 'admin',
                'password': 'password123',
                'mahlaka_id': str(mahlaka.id),
            })

            # API should only show mahlaka A soldiers
            resp = client.get('/api/soldiers')
            data = resp.get_json()
            names = [s['full_name'] for s in data]
            assert 'Our Soldier' in names
            assert 'Enemy Soldier' not in names

    def test_posts_isolated_between_mahlakas(self, db, mahlaka, admin_user, client, app):
        with app.app_context():
            m_b = Mahlaka(name='unit_b')
            db.session.add(m_b)
            db.session.flush()
            cfg_b = MahlakaConfig(mahlaka_id=m_b.id)
            db.session.add(cfg_b)

            # Post in mahlaka B
            p_b = Post(
                name='Enemy Post', post_type='guard',
                mahlaka_id=m_b.id, is_active=True,
            )
            db.session.add(p_b)

            # Post in mahlaka A
            p_a = Post(
                name='Our Post', post_type='guard',
                mahlaka_id=mahlaka.id, is_active=True,
            )
            db.session.add(p_a)
            db.session.commit()

            client.post('/auth/login', data={
                'username': 'admin',
                'password': 'password123',
                'mahlaka_id': str(mahlaka.id),
            })

            resp = client.get('/posts/')
            page = resp.data.decode()
            assert 'Our Post' in page
            assert 'Enemy Post' not in page
