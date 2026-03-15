"""
Tests for the AI chat assistant — tool functions and endpoint.

Tool function tests use real DB queries (in-memory SQLite).
Endpoint tests mock the Anthropic API to avoid real API calls.
"""

import json
import pytest
from datetime import date, datetime, time, timedelta
from unittest.mock import patch, MagicMock

from app.models.soldier import Soldier, SoldierHomeLeave
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.models.mahlaka_config import get_config
from app.services.ai_chat import (
    get_soldiers_status,
    get_soldier_details,
    get_soldiers_on_leave,
    get_soldier_shift_count,
    get_shifts_for_date,
    get_understaffed_shifts,
    get_posts,
    get_rest_violations,
    get_weekly_summary,
    get_scheduling_config,
    _get_week_start,
)
from tests.conftest import (
    make_soldier, make_guard_post, make_shift, make_assignment, next_sunday,
)


# ── Tool function unit tests ────────────────────────────────

class TestGetSoldiersStatus:
    def test_returns_active_soldiers(self, db, mahlaka, app):
        with app.app_context():
            s1 = make_soldier(db, mahlaka, first='Alice', last='A')
            s2 = make_soldier(db, mahlaka, first='Bob', last='B', is_available=False)
            s3 = make_soldier(db, mahlaka, first='Charlie', last='C', is_active=False)
            db.session.commit()

            result = get_soldiers_status(mahlaka.id)
            names = [r['name'] for r in result]
            assert 'Alice A' in names
            assert 'Bob B' in names
            assert 'Charlie C' not in names  # inactive
            # Check availability flag
            bob = next(r for r in result if r['name'] == 'Bob B')
            assert bob['is_available'] is False


class TestGetSoldierDetails:
    def test_finds_by_partial_name(self, db, mahlaka, app):
        with app.app_context():
            s = make_soldier(db, mahlaka, first='David', last='Cohen')
            post = make_guard_post(db, mahlaka)
            shift = make_shift(db, post, date.today(), start_hour=10, duration=4)
            make_assignment(db, shift, s)
            db.session.commit()

            result = get_soldier_details(mahlaka.id, 'David')
            assert isinstance(result, list)
            assert len(result) == 1
            assert result[0]['name'] == 'David Cohen'
            assert len(result[0]['recent_assignments']) == 1

    def test_not_found(self, db, mahlaka, app):
        with app.app_context():
            result = get_soldier_details(mahlaka.id, 'NonExistent')
            assert 'error' in result


class TestGetSoldiersOnLeave:
    def test_returns_soldiers_on_leave(self, db, mahlaka, app):
        with app.app_context():
            s = make_soldier(db, mahlaka, first='Leave', last='Guy')
            today = date.today()
            leave = SoldierHomeLeave(
                soldier_id=s.id,
                start_time=datetime.combine(today - timedelta(days=1), time(0, 0)),
                end_time=datetime.combine(today + timedelta(days=2), time(0, 0)),
            )
            db.session.add(leave)
            db.session.commit()

            result = get_soldiers_on_leave(mahlaka.id, str(today))
            assert len(result) == 1
            assert result[0]['soldier_name'] == 'Leave Guy'


class TestGetSoldierShiftCount:
    def test_counts_shifts(self, db, mahlaka, app):
        with app.app_context():
            s = make_soldier(db, mahlaka, first='Counter', last='S')
            post = make_guard_post(db, mahlaka)
            today = date.today()
            for i in range(3):
                d = today - timedelta(days=i)
                shift = make_shift(db, post, d, start_hour=10, duration=4)
                make_assignment(db, shift, s)
            db.session.commit()

            result = get_soldier_shift_count(mahlaka.id, days=7)
            counter = next(r for r in result if r['name'] == 'Counter S')
            assert counter['total_shifts'] == 3
            assert counter['guard_shifts'] == 3


class TestGetShiftsForDate:
    def test_returns_shifts_with_assignments(self, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka, name='Gate')
            s = make_soldier(db, mahlaka, first='Guard', last='X')
            today = date.today()
            shift = make_shift(db, post, today, start_hour=14, duration=4)
            make_assignment(db, shift, s)
            db.session.commit()

            result = get_shifts_for_date(mahlaka.id, str(today))
            assert len(result) >= 1
            gate_shift = next(r for r in result if r['post'] == 'Gate')
            assert gate_shift['slots_filled'] == 1
            assert gate_shift['assigned_soldiers'][0]['name'] == 'Guard X'


class TestGetUnderstaffedShifts:
    def test_detects_understaffed(self, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka, name='Short', soldiers_required=2)
            s = make_soldier(db, mahlaka, first='Solo', last='S')
            today = date.today()
            shift = make_shift(db, post, today, start_hour=10, duration=4)
            make_assignment(db, shift, s)  # 1 of 2 required
            db.session.commit()

            result = get_understaffed_shifts(
                mahlaka.id,
                date_from=str(today),
                date_to=str(today),
            )
            assert len(result) == 1
            assert result[0]['missing'] == 1


class TestGetPosts:
    def test_returns_active_posts(self, db, mahlaka, app):
        with app.app_context():
            make_guard_post(db, mahlaka, name='Active Post')
            db.session.commit()

            result = get_posts(mahlaka.id)
            names = [p['name'] for p in result]
            assert 'Active Post' in names


class TestGetRestViolations:
    def test_detects_insufficient_rest(self, db, mahlaka, app):
        """Dynamic rest: 4h shift needs 4h rest. 2h rest is a violation."""
        with app.app_context():
            post = make_guard_post(db, mahlaka)
            s = make_soldier(db, mahlaka, first='Tired', last='S')
            today = date.today()
            # Shift 1: 10:00-14:00 (4h shift)
            s1 = make_shift(db, post, today, start_hour=10, duration=4)
            make_assignment(db, s1, s)
            # Shift 2: 16:00-20:00 (only 2h rest, needs 4h)
            s2 = make_shift(db, post, today, start_hour=16, duration=4)
            make_assignment(db, s2, s)
            db.session.commit()

            ws = _get_week_start(today)
            result = get_rest_violations(mahlaka.id, str(ws))
            assert len(result) >= 1
            violation = next(r for r in result if r['soldier'] == 'Tired S')
            assert violation['rest_hours'] == 2.0
            assert violation['required_rest'] == 4.0

    def test_sufficient_rest_no_violation(self, db, mahlaka, app):
        """4h shift + 5h rest = no violation (5 >= 4)."""
        with app.app_context():
            post = make_guard_post(db, mahlaka)
            s = make_soldier(db, mahlaka, first='Rested', last='S')
            today = date.today()
            # Shift 1: 08:00-12:00 (4h shift)
            s1 = make_shift(db, post, today, start_hour=8, duration=4)
            make_assignment(db, s1, s)
            # Shift 2: 17:00-21:00 (5h rest >= 4h required)
            s2 = make_shift(db, post, today, start_hour=17, duration=4)
            make_assignment(db, s2, s)
            db.session.commit()

            ws = _get_week_start(today)
            result = get_rest_violations(mahlaka.id, str(ws))
            rested_violations = [r for r in result if r['soldier'] == 'Rested S']
            assert len(rested_violations) == 0

    def test_standby_clears_rest_requirement(self, db, mahlaka, app):
        """Standby between shifts resets required rest — no violation."""
        with app.app_context():
            post = make_guard_post(db, mahlaka)
            s = make_soldier(db, mahlaka, first='Standby', last='S')
            today = date.today()
            # Shift 1: 08:00-16:00 (8h guard)
            s1 = make_shift(db, post, today, start_hour=8, duration=8)
            make_assignment(db, s1, s)
            # Standby: 17:00-21:00
            from app.models.post import Post
            from datetime import time as dt_time
            standby_post = Post(name='StandbyP', post_type='standby',
                                mahlaka_id=post.mahlaka_id,
                                is_active=True, soldiers_required=1,
                                shift_duration_hours=4,
                                shift_start_time=dt_time(17, 0))
            db.session.add(standby_post)
            db.session.flush()
            s_standby = make_shift(db, standby_post, today, start_hour=17, duration=4)
            make_assignment(db, s_standby, s)
            # Shift 2: 22:00-02:00 (only 6h after patrol end, but standby resets)
            s2 = make_shift(db, post, today, start_hour=22, duration=4)
            make_assignment(db, s2, s)
            db.session.commit()

            ws = _get_week_start(today)
            result = get_rest_violations(mahlaka.id, str(ws))
            standby_violations = [r for r in result if r['soldier'] == 'Standby S']
            assert len(standby_violations) == 0


class TestGetWeeklySummary:
    def test_returns_summary(self, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            s = make_soldier(db, mahlaka, first='Sum', last='S')
            today = date.today()
            shift = make_shift(db, post, today, start_hour=10, duration=4)
            make_assignment(db, shift, s)
            db.session.commit()

            ws = _get_week_start(today)
            result = get_weekly_summary(mahlaka.id, str(ws))
            assert result['total_shifts'] >= 1
            assert result['total_assigned'] >= 1
            assert result['active_soldiers'] >= 1


class TestGetSchedulingConfig:
    def test_returns_config(self, db, mahlaka, app):
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.night_start_hour = 23
            cfg.night_end_hour = 5
            db.session.commit()

            result = get_scheduling_config(mahlaka.id)
            assert result['night_start_hour'] == 23
            assert result['night_end_hour'] == 5
            assert 'rest_rule' in result
            assert result['standby_is_rest'] is True


# ── Endpoint tests ───────────────────────────────────────────

class TestChatEndpoint:
    def test_unauthenticated_redirects(self, client, app):
        with app.app_context():
            resp = client.post('/chat/message',
                               json={'message': 'hello'},
                               content_type='application/json')
            # Flask-Login redirects to login page
            assert resp.status_code == 302

    def test_non_udi_gets_403(self, client, logged_in_admin, app):
        """Only אודי סמואל can use the chat."""
        with app.app_context():
            app.config['ANTHROPIC_API_KEY'] = 'test-key'
            # logged_in_admin has display_name='Admin', should be blocked
            resp = client.post('/chat/message',
                               json={'message': 'test'},
                               content_type='application/json')
            assert resp.status_code == 403

    def _grant_chat_access(self, logged_in_admin, db):
        """Set display_name to אודי סמואל so chat access is granted."""
        from app.models.user import User
        User.query.filter_by(id=logged_in_admin.id).update(
            {'display_name': 'אודי סמואל'}
        )
        db.session.commit()

    def test_empty_message_returns_400(self, client, logged_in_admin, db, app):
        with app.app_context():
            app.config['ANTHROPIC_API_KEY'] = 'test-key'
            self._grant_chat_access(logged_in_admin, db)
            resp = client.post('/chat/message',
                               json={'message': ''},
                               content_type='application/json')
            assert resp.status_code == 400

    def test_no_api_key_returns_503(self, client, logged_in_admin, db, app):
        with app.app_context():
            # Ensure no API key
            app.config['ANTHROPIC_API_KEY'] = None
            self._grant_chat_access(logged_in_admin, db)
            resp = client.post('/chat/message',
                               json={'message': 'test'},
                               content_type='application/json')
            assert resp.status_code == 503

    @patch('app.services.ai_chat._get_client')
    def test_simple_message_returns_reply(self, mock_get_client, client, logged_in_admin, db, app):
        with app.app_context():
            app.config['ANTHROPIC_API_KEY'] = 'test-key'
            self._grant_chat_access(logged_in_admin, db)

            # Mock Claude response — simple text, no tool use
            mock_client = MagicMock()
            mock_get_client.return_value = mock_client

            mock_text_block = MagicMock()
            mock_text_block.type = 'text'
            mock_text_block.text = 'שלום! אני כאן לעזור.'

            mock_response = MagicMock()
            mock_response.stop_reason = 'end_turn'
            mock_response.content = [mock_text_block]

            mock_client.messages.create.return_value = mock_response

            resp = client.post('/chat/message',
                               json={'message': 'שלום'},
                               content_type='application/json')
            assert resp.status_code == 200
            data = resp.get_json()
            assert 'reply' in data
            assert data['reply'] == 'שלום! אני כאן לעזור.'

    @patch('app.services.ai_chat._get_client')
    def test_tool_use_flow(self, mock_get_client, client, logged_in_admin, db, mahlaka, app):
        """Test that tool calls are executed and results returned to Claude."""
        with app.app_context():
            app.config['ANTHROPIC_API_KEY'] = 'test-key'
            self._grant_chat_access(logged_in_admin, db)

            # Create test data
            make_soldier(db, mahlaka, first='Test', last='Soldier')
            db.session.commit()

            mock_client = MagicMock()
            mock_get_client.return_value = mock_client

            # First response: Claude requests a tool call
            mock_tool_block = MagicMock()
            mock_tool_block.type = 'tool_use'
            mock_tool_block.id = 'tool_123'
            mock_tool_block.name = 'get_soldiers_status'
            mock_tool_block.input = {}
            mock_tool_block.model_dump.return_value = {
                'type': 'tool_use', 'id': 'tool_123',
                'name': 'get_soldiers_status', 'input': {},
            }

            mock_response_1 = MagicMock()
            mock_response_1.stop_reason = 'tool_use'
            mock_response_1.content = [mock_tool_block]

            # Second response: Claude returns text after seeing tool result
            mock_text_block = MagicMock()
            mock_text_block.type = 'text'
            mock_text_block.text = 'יש חייל אחד פעיל: Test Soldier'

            mock_response_2 = MagicMock()
            mock_response_2.stop_reason = 'end_turn'
            mock_response_2.content = [mock_text_block]

            mock_client.messages.create.side_effect = [mock_response_1, mock_response_2]

            resp = client.post('/chat/message',
                               json={'message': 'מי החיילים?'},
                               content_type='application/json')
            assert resp.status_code == 200
            data = resp.get_json()
            assert 'Test Soldier' in data['reply']
            # Verify Claude was called twice (initial + after tool result)
            assert mock_client.messages.create.call_count == 2

    def test_viewer_gets_403(self, client, logged_in_viewer, app):
        """Viewer (not אודי סמואל) is blocked."""
        with app.app_context():
            app.config['ANTHROPIC_API_KEY'] = 'test-key'
            resp = client.post('/chat/message',
                               json={'message': 'test'},
                               content_type='application/json')
            assert resp.status_code == 403

    def test_clear_history(self, client, logged_in_admin, app):
        with app.app_context():
            resp = client.post('/chat/clear',
                               content_type='application/json')
            assert resp.status_code == 200
            assert resp.get_json()['ok'] is True
