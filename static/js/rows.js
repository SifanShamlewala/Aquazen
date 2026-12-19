// Dynamic line-item rows (purchases, adjustments). Totals shown here are a PREVIEW only; the server recalculates everything.
document.addEventListener('DOMContentLoaded', function () {
  var body = document.getElementById('rowsBody'), tpl = document.getElementById('rowTpl');
  if (!body || !tpl) return;
  var num = function (el) { var x = parseFloat(el && el.value); return isNaN(x) ? 0 : x; };
  function recalc() {
    var sub = 0, disc = 0, tax = 0;
    body.querySelectorAll('tr.item-row').forEach(function (tr) {
      var q = num(tr.querySelector('[name=quantity]')), p = num(tr.querySelector('[name=unit_price]')), d = num(tr.querySelector('[name=discount]')), t = num(tr.querySelector('[name=tax_rate]'));
      var gross = q * p, taxable = Math.max(gross - d, 0), tx = taxable * t / 100;
      var cell = tr.querySelector('.line-total'); if (cell) cell.textContent = (taxable + tx).toFixed(2);
      sub += gross; disc += d; tax += tx;
    });
    var chargeRate = parseFloat(body.dataset.chargeTax || '0');
    var charges = 0; document.querySelectorAll('.charge-input').forEach(function (c) { charges += num(c); });
    if (charges) { tax += charges * chargeRate / 100; }
    var set = function (id, val) { var e = document.getElementById(id); if (e) e.textContent = val.toFixed(2); };
    set('sumSub', sub); set('sumDisc', disc); set('sumTax', tax); set('sumGrand', sub - disc + tax + charges);
  }
  function addRow() { body.insertAdjacentHTML('beforeend', tpl.innerHTML); recalc(); }
  document.getElementById('addRow').addEventListener('click', addRow);
  body.addEventListener('click', function (e) {
    var b = e.target.closest('.remove-row'); if (!b) return;
    if (body.querySelectorAll('tr.item-row').length > 1) { b.closest('tr').remove(); } else { b.closest('tr').querySelectorAll('input').forEach(function (i) { i.value = ''; }); }
    recalc();
  });
  body.addEventListener('change', function (e) {
    if (e.target.name === 'product') {
      var o = e.target.selectedOptions[0], tr = e.target.closest('tr');
      var up = tr.querySelector('[name=unit_price]'), tx = tr.querySelector('[name=tax_rate]');
      if (o && o.dataset.price !== undefined && up) {
        if (up.dataset.auto || !up.value) up.value = o.dataset.price;
        if (tx && (tx.dataset.auto || !tx.value)) tx.value = o.dataset.tax;
      }
      var sr = tr.querySelector('[name=serials]'); if (sr && o) sr.readOnly = (o.dataset.serial !== '1'); if (sr && sr.readOnly) sr.value = '';
      var s = tr.querySelector('.stock-note'); if (s && o) s.textContent = o.dataset.stock ? 'Stock: ' + o.dataset.stock : '';
    }
    recalc();
  });
  body.addEventListener('input', recalc);
  document.querySelectorAll('.charge-input').forEach(function (c) { c.addEventListener('input', recalc); });
  body.querySelectorAll('select[name=product]').forEach(function (sel) { sel.dispatchEvent(new Event('change', { bubbles: true })); });
  recalc();
});
