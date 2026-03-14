"""
Multi-tenancy support via automatic query filtering by mahlaka_id.

Models with a `mahlaka_id` column are automatically filtered on SELECT
and auto-assigned on INSERT based on the current user's mahlaka.
"""
from sqlalchemy import event
from sqlalchemy.orm import Session


# Models that have mahlaka_id and should be auto-filtered
_TENANT_MODELS = set()


def _register_tenant_model(model_class):
    """Register a model class for automatic tenant filtering."""
    _TENANT_MODELS.add(model_class)


def _get_current_mahlaka_id():
    """
    Get the current mahlaka_id from Flask context.
    Returns None when outside app context (CLI without app, migrations).
    """
    try:
        from flask import g, has_app_context
        if not has_app_context():
            return None
        # Allow explicit override (for testing, admin CLI operations)
        if hasattr(g, '_mahlaka_id_override'):
            return g._mahlaka_id_override
        from flask_login import current_user
        if current_user and current_user.is_authenticated:
            return current_user.mahlaka_id
    except (RuntimeError, AttributeError):
        pass
    return None


def _get_tenant_models_in_statement(statement):
    """Find which tenant models are referenced in a SELECT statement."""
    models_found = []
    try:
        # Check the column descriptions for entity info
        for col_desc in statement.column_descriptions:
            entity = col_desc.get('entity')
            if entity and entity in _TENANT_MODELS:
                models_found.append(entity)
    except Exception:
        pass
    return models_found


def init_tenant_listeners(db):
    """
    Register SQLAlchemy event listeners for automatic tenant filtering.
    Call this in the app factory after db.init_app(app).
    """
    # Discover all tenant models after all models are imported
    from app.models.user import User
    from app.models.soldier import Soldier
    from app.models.post import Post
    from app.models.snapshot import WeekSnapshot, DbSnapshot
    from app.models.audit_log import AuditLog

    for model in [User, Soldier, Post, WeekSnapshot, DbSnapshot, AuditLog]:
        _register_tenant_model(model)

    @event.listens_for(Session, "do_orm_execute")
    def _add_tenant_filter(execute_state):
        """Automatically add WHERE mahlaka_id = X to SELECT queries."""
        if not execute_state.is_select:
            return
        # Skip if explicitly opted out
        if execute_state.execution_options.get("skip_tenant_filter", False):
            return
        # Don't filter lazy-loads / relationship loads (they follow FKs correctly)
        if execute_state.is_column_load or execute_state.is_relationship_load:
            return

        mahlaka_id = _get_current_mahlaka_id()
        if mahlaka_id is None:
            return

        # Find which tenant models are in this query and add WHERE clause
        models = _get_tenant_models_in_statement(execute_state.statement)
        if models:
            conditions = [m.mahlaka_id == mahlaka_id for m in models]
            execute_state.statement = execute_state.statement.where(*conditions)

    @event.listens_for(Session, "before_flush")
    def _set_tenant_on_new(session, flush_context, instances):
        """Automatically set mahlaka_id on new objects that have the column."""
        mahlaka_id = _get_current_mahlaka_id()
        if mahlaka_id is None:
            return

        for obj in session.new:
            if (
                hasattr(obj, 'mahlaka_id')
                and obj.__class__ in _TENANT_MODELS
                and not obj.mahlaka_id
            ):
                obj.mahlaka_id = mahlaka_id
