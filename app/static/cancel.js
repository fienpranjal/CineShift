// Cancellation popup, countdown timer and loading states for My Bookings.
(() => {
  const dlg = document.getElementById('cancelDialog');
  if (!dlg) return;
  const csrf = document.querySelector('meta[name=csrf-token]').content;
  const body = document.getElementById('cdBody'), err = document.getElementById('cdError');
  const confirmBtn = document.getElementById('cdConfirm'), keepBtn = document.getElementById('cdKeep');
  const reason = document.getElementById('cdReason');
  let current = null, expected = null;
  const esc = s => String(s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const row = (k, v, cls = '') => `<tr class="${cls}"><td>${esc(k)}</td><td class="text-end">${esc(v)}</td></tr>`;
  const showErr = m => { err.textContent = m; err.classList.remove('d-none'); };

  function render(q) {
    expected = q.refund_paise;
    if (!q.allowed) {
      body.innerHTML = `<div class="alert alert-warning mb-0">${esc(q.reason)}</div>`;
      confirmBtn.disabled = true;
      return;
    }
    body.innerHTML = `<div class="text-light mb-2"><b>${esc(q.movie)}</b><br>${esc(q.theatre)} · Audi ${esc(q.audi)}<br>${esc(q.starts)} · Seats ${esc(q.seats)}</div>
      <table class="refund-table">${row('Ticket price', q.ticket)}${row('Cancellation charge (' + (100 - q.percent) + '%)', '− ' + q.charge)}
      ${q.has_fee ? row('Convenience fee (non-refundable)', q.fee + ' kept') : ''}${row('Final refund (' + q.percent + '%)', q.refund, 'total')}</table>
      <div class="small mt-2">Refunds go back to your original payment method.</div>`;
    confirmBtn.disabled = false;
  }

  document.querySelectorAll('.js-cancel').forEach(btn => btn.addEventListener('click', async () => {
    current = btn; expected = null; reason.value = '';
    err.classList.add('d-none'); confirmBtn.disabled = true; body.textContent = 'Loading…';
    dlg.showModal();
    try {
      const r = await fetch(btn.dataset.quoteUrl, {headers: {Accept: 'application/json'}});
      if (!r.ok) throw new Error('Could not load the cancellation details.');
      render(await r.json());
    } catch (e) { body.textContent = ''; showErr(e.message || 'Network error. Please try again.'); }
  }));

  keepBtn.addEventListener('click', () => dlg.close());
  confirmBtn.addEventListener('click', async () => {
    err.classList.add('d-none');
    confirmBtn.disabled = keepBtn.disabled = true;
    confirmBtn.innerHTML = '<span class="spinner-border spinner-border-sm"></span> Cancelling…';
    try {
      const r = await fetch(current.dataset.cancelUrl, {
        method: 'POST',
        headers: {'Content-Type': 'application/json', Accept: 'application/json', 'X-CSRFToken': csrf},
        body: JSON.stringify({expected_refund: expected, reason: reason.value})
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok && d.ok) { confirmBtn.textContent = 'Cancelled ✓'; location.reload(); return; }
      if (d.quote) render(d.quote);
      showErr(d.message || 'Cancellation failed. Nothing was changed.');
    } catch (e) { showErr('Network error. Nothing was changed; please try again.'); }
    confirmBtn.textContent = 'Confirm cancellation';
    confirmBtn.disabled = body.querySelector('.alert-warning') !== null;
    keepBtn.disabled = false;
  });

  // Countdown to the cancellation deadline. Uses the server clock so a wrong PC clock cannot mislead.
  const fmt = ms => {
    let s = Math.max(0, Math.floor(ms / 1000));
    const d = Math.floor(s / 86400); s -= d * 86400;
    const h = Math.floor(s / 3600); s -= h * 3600;
    const m = Math.floor(s / 60); s -= m * 60;
    return (d ? d + 'd ' : '') + (d || h ? h + 'h ' : '') + m + 'm ' + String(s).padStart(2, '0') + 's';
  };
  document.querySelectorAll('.cd[data-allowed="1"]').forEach(el => {
    const deadline = Date.parse(el.dataset.deadline), fullUntil = Date.parse(el.dataset.fullUntil);
    const skew = Date.parse(el.dataset.serverNow) - Date.now();
    const btn = el.closest('.card-body').querySelector('.js-cancel');
    const tick = () => {
      const t = Date.now() + skew, left = deadline - t;
      if (left <= 0) {
        el.className = 'cd small mt-2 text-danger';
        el.textContent = 'Cancellation window closed';
        if (btn) btn.disabled = true;
        clearInterval(timer);
        return;
      }
      const full = t <= fullUntil;
      el.innerHTML = `⏱ Cancel within <b>${fmt(left)}</b> · refund now <b>${full ? el.dataset.full : el.dataset.partial}%</b>` +
        (full ? ` <span class="text-secondary">(drops to ${el.dataset.partial}% in ${fmt(fullUntil - t)})</span>` : '');
    };
    const timer = setInterval(tick, 1000);
    tick();
  });
})();
