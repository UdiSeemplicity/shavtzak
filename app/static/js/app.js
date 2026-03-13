// ── Mobile: Hamburger Menu ────────────────────────────────────
document.addEventListener('DOMContentLoaded', function() {
    const hamburger = document.querySelector('.nav-hamburger');
    if (hamburger) {
        hamburger.addEventListener('click', function() {
            this.classList.toggle('active');
            document.querySelector('.nav-links').classList.toggle('open');
            var navUser = document.querySelector('.nav-user');
            if (navUser) navUser.classList.toggle('open');
        });
    }

    // Auto-scroll to today's day tab on mobile schedule
    var activeTab = document.querySelector('.day-tab.active');
    if (activeTab) {
        activeTab.scrollIntoView({ inline: 'center', behavior: 'instant' });
    }
});

// ── Mobile: Day Tab Switching ─────────────────────────────────
function showDay(index) {
    document.querySelectorAll('.day-panel').forEach(function(p) { p.style.display = 'none'; });
    document.getElementById('day-panel-' + index).style.display = 'block';
    document.querySelectorAll('.day-tab').forEach(function(t) { t.classList.remove('active'); });
    document.querySelector('[data-day-index="' + index + '"]').classList.add('active');
}

async function toggleAvailability(soldierId, btn) {
    const resp = await fetch('/api/soldiers/' + soldierId + '/availability', {
        method: 'PATCH',
    });
    const data = await resp.json();
    btn.textContent = data.is_available ? 'זמין' : 'לא זמין';
    btn.classList.toggle('active', data.is_available);
}

async function toggleAtHome(soldierId, btn) {
    const resp = await fetch('/api/soldiers/' + soldierId + '/at-home', {
        method: 'PATCH',
    });
    const data = await resp.json();
    btn.textContent = data.is_at_home ? 'בבית' : 'בבסיס';
    btn.classList.toggle('active', data.is_at_home);
    var row = btn.closest('tr');
    if (row) row.classList.toggle('at-home-row', data.is_at_home);
    var card = btn.closest('.soldier-card');
    if (card) card.classList.toggle('at-home-card', data.is_at_home);
}

// Select/deselect all day checkboxes
document.addEventListener('DOMContentLoaded', function() {
    const selectAllLink = document.querySelector('.select-all-days');
    if (selectAllLink) {
        selectAllLink.addEventListener('click', function(e) {
            e.preventDefault();
            const checkboxes = document.querySelectorAll('input[name="days"]');
            const allChecked = Array.from(checkboxes).every(cb => cb.checked);
            checkboxes.forEach(cb => cb.checked = !allChecked);
            this.textContent = allChecked ? 'בחר הכל' : 'בטל הכל';
        });
    }
});

async function toggleLock(shiftId, btn) {
    const resp = await fetch('/api/shifts/' + shiftId + '/lock', {
        method: 'PATCH',
    });
    const data = await resp.json();
    btn.textContent = data.is_locked ? 'נעול' : 'פתוח';
    btn.classList.toggle('active', data.is_locked);
}


// ── Bulk Shift Operations ───────────────────────────────────────

const selectedShifts = new Set();

function toggleShiftSelection(checkbox) {
    const id = parseInt(checkbox.value);
    const block = checkbox.closest('.shift-block') || checkbox.closest('.mobile-shift-block');
    if (checkbox.checked) {
        selectedShifts.add(id);
        if (block) block.classList.add('selected');
    } else {
        selectedShifts.delete(id);
        if (block) block.classList.remove('selected');
    }
    updateBulkToolbar();
}

function updateBulkToolbar() {
    const toolbar = document.getElementById('bulk-toolbar');
    if (!toolbar) return;
    const count = selectedShifts.size;
    if (count > 0) {
        toolbar.classList.add('visible');
        document.getElementById('bulk-count').textContent = 'נבחרו ' + count + ' משמרות';
    } else {
        toolbar.classList.remove('visible');
    }
}

function deselectAll() {
    selectedShifts.clear();
    document.querySelectorAll('.shift-checkbox').forEach(cb => {
        cb.checked = false;
        var block = cb.closest('.shift-block') || cb.closest('.mobile-shift-block');
        if (block) block.classList.remove('selected');
    });
    // Uncheck all "select all" checkboxes
    document.querySelectorAll('.select-all-post input[type="checkbox"]').forEach(cb => cb.checked = false);
    updateBulkToolbar();
}

function togglePostSelection(postId, masterCheckbox) {
    var checked = masterCheckbox.checked;
    document.querySelectorAll('.shift-checkbox[data-post-id="' + postId + '"]').forEach(function(cb) {
        if (cb.checked !== checked) {
            cb.checked = checked;
            var id = parseInt(cb.value);
            var block = cb.closest('.shift-block') || cb.closest('.mobile-shift-block');
            if (checked) {
                selectedShifts.add(id);
                if (block) block.classList.add('selected');
            } else {
                selectedShifts.delete(id);
                if (block) block.classList.remove('selected');
            }
        }
    });
    updateBulkToolbar();
}

function getSelectedIds() {
    return Array.from(selectedShifts);
}

async function bulkDelete() {
    const ids = getSelectedIds();
    if (!confirm('למחוק ' + ids.length + ' משמרות? (כולל כוננויות מקושרות)')) return;
    await fetch('/api/shifts/bulk', {
        method: 'DELETE',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({shift_ids: ids})
    });
    location.reload();
}

async function bulkLock(locked) {
    const ids = getSelectedIds();
    const msg = locked ? 'לנעול' : 'לשחרר';
    if (!confirm(msg + ' ' + ids.length + ' משמרות?')) return;
    await fetch('/api/shifts/bulk/lock', {
        method: 'PATCH',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({shift_ids: ids, is_locked: locked})
    });
    location.reload();
}

function showTimeModal() {
    document.getElementById('time-modal').style.display = 'flex';
}

function hideTimeModal() {
    document.getElementById('time-modal').style.display = 'none';
}

function showAssignModal() {
    document.getElementById('assign-modal').style.display = 'flex';
}

function hideAssignModal() {
    document.getElementById('assign-modal').style.display = 'none';
}

function showGenerateModal() {
    document.getElementById('generate-modal').style.display = 'flex';
}

function hideGenerateModal() {
    document.getElementById('generate-modal').style.display = 'none';
}

async function bulkChangeTimes() {
    const ids = getSelectedIds();
    const startTime = document.getElementById('bulk-start-time').value;
    const endTime = document.getElementById('bulk-end-time').value;
    if (!startTime || !endTime) {
        alert('יש להזין שעת התחלה וסיום');
        return;
    }
    if (!confirm('לשנות שעות ל-' + ids.length + ' משמרות?')) return;
    await fetch('/api/shifts/bulk/times', {
        method: 'PATCH',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({shift_ids: ids, start_time: startTime, end_time: endTime})
    });
    location.reload();
}

async function bulkClearAssignments() {
    const ids = getSelectedIds();
    if (!confirm('להסיר את כל השיבוצים מ-' + ids.length + ' משמרות?')) return;
    await fetch('/api/shifts/bulk/assignments', {
        method: 'DELETE',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({shift_ids: ids})
    });
    location.reload();
}


// ── Explain Assignment Modal ──────────────────────────────────

document.addEventListener('DOMContentLoaded', function() {
    document.addEventListener('click', function(e) {
        var trigger = e.target.closest('.explain-trigger');
        if (!trigger) return;
        e.preventDefault();
        e.stopPropagation();
        var shiftId = trigger.dataset.shiftId;
        var soldierId = trigger.dataset.soldierId;
        if (shiftId && soldierId) {
            showExplainModal(shiftId, soldierId);
        }
    });
});

function showExplainModal(shiftId, soldierId) {
    var modal = document.getElementById('explain-modal');
    if (!modal) return;
    var loading = document.getElementById('explain-loading');
    var content = document.getElementById('explain-content');

    modal.style.display = 'flex';
    loading.style.display = 'block';
    loading.textContent = 'טוען...';
    content.style.display = 'none';

    fetch('/api/shifts/' + shiftId + '/assignments/' + soldierId + '/explain')
        .then(function(r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.json();
        })
        .then(function(data) {
            loading.style.display = 'none';
            content.style.display = 'block';
            renderExplanation(data);
        })
        .catch(function() {
            loading.textContent = 'שגיאה בטעינת הנתונים';
        });
}

function hideExplainModal() {
    var modal = document.getElementById('explain-modal');
    if (modal) modal.style.display = 'none';
}

function renderExplanation(data) {
    // Title
    document.getElementById('explain-title').textContent =
        'למה ' + data.soldier_name + ' שובץ?';

    // Shift info section
    var si = data.shift_info;
    var infoHtml = '<div class="explain-detail-row">' +
        '<strong>עמדה:</strong> ' + si.post_name + '</div>' +
        '<div class="explain-detail-row"><strong>זמן:</strong> ' +
        si.date + ' ' + si.time + '</div>' +
        '<div class="explain-detail-row"><strong>סוג:</strong> ' + si.type + '</div>' +
        '<div class="explain-detail-row"><strong>שובץ:</strong> ' + data.assigned_by +
        (data.assigned_at ? ' ב-' + data.assigned_at : '') + '</div>';
    document.getElementById('explain-shift-info').innerHTML = infoHtml;

    // Assigned soldier explanation
    var exp = data.explanation;
    var soldierHtml = '<h4>למה נבחר</h4>';

    if (exp.summary) {
        // Simple explanation (manual / standby)
        soldierHtml += '<p>' + exp.summary + '</p>';
    } else {
        // Auto-assign details
        if (exp.was_restricted) {
            soldierHtml += '<div class="explain-tag restricted">מוגבל לעמדה זו — עדיפות גבוהה</div>';
        }
        if (exp.rest_hours !== null && exp.rest_hours !== undefined) {
            soldierHtml += '<div class="explain-detail-row">מנוחה לפני המשמרת: <strong>' +
                exp.rest_hours + ' שעות</strong></div>';
        } else {
            soldierHtml += '<div class="explain-detail-row">אין משמרת קודמת — נח לחלוטין</div>';
        }
        if (exp.recent_shifts_count !== null && exp.recent_shifts_count !== undefined) {
            soldierHtml += '<div class="explain-detail-row">משמרות ב-2 ימים אחרונים: <strong>' +
                exp.recent_shifts_count + '</strong></div>';
        }
    }
    document.getElementById('explain-soldier-info').innerHTML = soldierHtml;

    // Other candidates section
    var others = data.other_candidates;
    if (!others || others.length === 0) {
        document.getElementById('explain-others').innerHTML = '';
        return;
    }

    var STATUS_ORDER = [
        'eligible',
        'blocked_rest', 'blocked_overlap',
        'blocked_home_leave', 'blocked_constraint',
        'blocked_role', 'blocked_restriction', 'blocked_post_exclusion'
    ];
    var STATUS_LABELS = {
        'eligible': 'זמינים (דירוג נמוך יותר)',
        'blocked_role': 'תפקיד לא מתאים',
        'blocked_restriction': 'מוגבל לעמדה אחרת',
        'blocked_post_exclusion': 'תפקיד חסום בעמדה',
        'blocked_constraint': 'אילוץ אי-זמינות',
        'blocked_home_leave': 'בחופשת בית',
        'blocked_overlap': 'חפיפה עם משמרת',
        'blocked_rest': 'מנוחה לא מספיקה'
    };

    var grouped = {};
    others.forEach(function(c) {
        if (!grouped[c.status]) grouped[c.status] = [];
        grouped[c.status].push(c);
    });

    var othersHtml = '<h4>חיילים אחרים (' + others.length + ')</h4>';
    STATUS_ORDER.forEach(function(status) {
        if (!grouped[status]) return;
        var label = STATUS_LABELS[status] || status;
        var cls = status === 'eligible' ? 'eligible' : 'blocked';
        othersHtml += '<div class="explain-group ' + cls + '">';
        othersHtml += '<div class="explain-group-label">' + label +
            ' (' + grouped[status].length + ')</div>';
        othersHtml += '<div class="explain-group-names">';
        grouped[status].forEach(function(c) {
            othersHtml += '<span class="explain-candidate" title="' +
                c.detail.replace(/"/g, '&quot;') + '">' +
                c.soldier_name + '</span>';
        });
        othersHtml += '</div></div>';
    });

    document.getElementById('explain-others').innerHTML = othersHtml;
}
