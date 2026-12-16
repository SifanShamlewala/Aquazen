// Confirmation dialog for any <form data-confirm="..."> and <button data-confirm> inside forms.
document.addEventListener('DOMContentLoaded', function () {
  var modalEl = document.getElementById('confirmModal');
  if (!modalEl) return;
  var modal = new bootstrap.Modal(modalEl), pending = null;
  document.addEventListener('submit', function (e) {
    var f = e.target, msg = f.getAttribute('data-confirm');
    if (msg && !f.dataset.confirmed) {
      e.preventDefault(); pending = f;
      document.getElementById('confirmMessage').textContent = msg;
      modal.show();
    }
  });
  document.getElementById('confirmYes').addEventListener('click', function () {
    if (pending) { pending.dataset.confirmed = '1'; modal.hide(); pending.submit(); }
  });
});
