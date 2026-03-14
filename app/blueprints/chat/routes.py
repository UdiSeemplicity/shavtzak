import time as _time
from collections import defaultdict

from flask import request, jsonify, session
from flask_login import login_required, current_user

from app.blueprints.chat import chat_bp

# Simple in-memory rate limiter: {user_id: [timestamps]}
_rate_limits = defaultdict(list)
_RATE_LIMIT = 20  # max messages per minute
_RATE_WINDOW = 60  # seconds


def _check_rate_limit(user_id):
    """Return True if within rate limit, False if exceeded."""
    now = _time.time()
    timestamps = _rate_limits[user_id]
    # Remove old entries
    _rate_limits[user_id] = [t for t in timestamps if now - t < _RATE_WINDOW]
    if len(_rate_limits[user_id]) >= _RATE_LIMIT:
        return False
    _rate_limits[user_id].append(now)
    return True


@chat_bp.before_request
@login_required
def require_login():
    pass


@chat_bp.route('/message', methods=['POST'])
def chat_message():
    """Process a chat message through the AI assistant."""
    from flask import current_app

    # Only אודי סמואל can use the chat
    if current_user.display_name != 'אודי סמואל':
        return jsonify({'error': 'אין גישה'}), 403

    # Check API key is configured
    if not current_app.config.get('ANTHROPIC_API_KEY'):
        return jsonify({'error': 'AI assistant is not configured'}), 503

    data = request.get_json()
    if not data or not data.get('message', '').strip():
        return jsonify({'error': 'Message is required'}), 400

    # Rate limit
    if not _check_rate_limit(current_user.id):
        return jsonify({'error': 'יותר מדי הודעות. נסה שוב בעוד דקה.'}), 429

    user_message = data['message'].strip()

    # Load conversation history from session (max 20 messages)
    history = session.get('chat_history', [])

    try:
        from app.services.ai_chat import handle_chat_message

        reply, updated_history = handle_chat_message(
            user_message, history, current_user.mahlaka_id
        )

        # Keep only last 20 messages to control token usage
        if len(updated_history) > 20:
            updated_history = updated_history[-20:]
        session['chat_history'] = updated_history

        return jsonify({'reply': reply})

    except ValueError as e:
        # API key not configured
        return jsonify({'error': str(e)}), 503
    except Exception as e:
        current_app.logger.error(f'Chat error: {e}')
        return jsonify({'error': 'שגיאה בעיבוד ההודעה. נסה שוב.'}), 500


@chat_bp.route('/clear', methods=['POST'])
def clear_history():
    """Clear conversation history."""
    session.pop('chat_history', None)
    return jsonify({'ok': True})
