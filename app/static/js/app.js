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
