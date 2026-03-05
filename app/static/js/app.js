async function toggleAvailability(soldierId, btn) {
    const resp = await fetch('/api/soldiers/' + soldierId + '/availability', {
        method: 'PATCH',
    });
    const data = await resp.json();
    btn.textContent = data.is_available ? 'זמין' : 'לא זמין';
    btn.classList.toggle('active', data.is_available);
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
