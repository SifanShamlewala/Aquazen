document.addEventListener('DOMContentLoaded', function () {
  var modalEl = document.getElementById('confirmModal');
  if (!modalEl) return;
  var modal = new bootstrap.Modal(modalEl), pending = null, pendingBtn = null;

  document.addEventListener('submit', function (e) {
    var f = e.target, msg = f.getAttribute('data-confirm');
    if (msg && !f.dataset.confirmed) {
      e.preventDefault();
      pending = f;
      pendingBtn = e.submitter || null;          // remember the clicked button
      document.getElementById('confirmMessage').textContent = msg;
      modal.show();
    }
  });

  document.getElementById('confirmYes').addEventListener('click', function () {
    if (!pending) return;
    var f = pending, btn = pendingBtn;
    f.dataset.confirmed = '1';
    pending = pendingBtn = null;
    modal.hide();
    if (f.requestSubmit) f.requestSubmit(btn || undefined);  // keeps button name/value
    else {                                                   // old-browser fallback
      if (btn && btn.name) {
        var h = document.createElement('input');
        h.type = 'hidden'; h.name = btn.name; h.value = btn.value;
        f.appendChild(h);
      }
      f.submit();
    }
  });
});