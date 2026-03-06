import json
from flask import render_template, request, redirect, url_for, flash, Response
from flask_login import login_required
from app.auth_utils import admin_required
from app.blueprints.snapshots import snapshots_bp
from app.extensions import db
from app.models.snapshot import DbSnapshot


@snapshots_bp.before_request
@login_required
def require_login():
    pass


@snapshots_bp.route('/')
@admin_required
def list_snapshots():
    snapshots = DbSnapshot.query.order_by(DbSnapshot.created_at.desc()).all()
    return render_template('snapshots/list.html', snapshots=snapshots)


@snapshots_bp.route('/create', methods=['POST'])
@admin_required
def create_snapshot():
    name = request.form.get('name', '').strip()
    description = request.form.get('description', '').strip()

    if not name:
        flash('יש לתת שם לגיבוי', 'error')
        return redirect(url_for('snapshots.list_snapshots'))

    snapshot = DbSnapshot.create_snapshot(name, description)
    counts = snapshot.get_counts()
    total = sum(counts.values())
    flash(f'גיבוי "{name}" נוצר בהצלחה ({total} רשומות)', 'success')
    return redirect(url_for('snapshots.list_snapshots'))


@snapshots_bp.route('/<int:snapshot_id>/restore', methods=['POST'])
@admin_required
def restore_snapshot(snapshot_id):
    snapshot = DbSnapshot.query.get_or_404(snapshot_id)
    counts = DbSnapshot.restore_snapshot(snapshot_id)
    if counts:
        total = sum(counts.values())
        flash(f'שוחזר מגיבוי "{snapshot.name}" ({total} רשומות)', 'success')
    else:
        flash('שגיאה בשחזור', 'error')
    return redirect(url_for('snapshots.list_snapshots'))


@snapshots_bp.route('/<int:snapshot_id>/delete', methods=['POST'])
@admin_required
def delete_snapshot(snapshot_id):
    snapshot = DbSnapshot.query.get_or_404(snapshot_id)
    name = snapshot.name
    db.session.delete(snapshot)
    db.session.commit()
    flash(f'גיבוי "{name}" נמחק', 'success')
    return redirect(url_for('snapshots.list_snapshots'))


@snapshots_bp.route('/<int:snapshot_id>/download')
@admin_required
def download_snapshot(snapshot_id):
    snapshot = DbSnapshot.query.get_or_404(snapshot_id)
    # Pretty-print the JSON for readability
    data = json.loads(snapshot.data)
    json_str = json.dumps(data, ensure_ascii=False, indent=2)

    filename = f'snapshot_{snapshot.id}_{snapshot.name}.json'
    return Response(
        json_str,
        mimetype='application/json',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )
