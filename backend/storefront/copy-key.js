// The Copy button on a customer's Mac download page. A file of its own because
// the page may run no inline script. Without it the key can be selected by hand.
(function () {
  'use strict';
  document.querySelectorAll('button[data-copy]').forEach(function (btn) {
    var box = document.getElementById(btn.getAttribute('data-copy'));
    if (!box) return;
    var label = btn.textContent;
    function done(ok) {
      btn.textContent = ok ? 'Copied' : 'Select the key and copy it';
      setTimeout(function () { btn.textContent = label; }, 2500);
    }
    function oldWay() {
      box.focus();
      box.select();
      try { done(document.execCommand('copy')); } catch (e) { done(false); }
    }
    btn.addEventListener('click', function () {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(box.value).then(function () { done(true); }, oldWay);
      } else {
        oldWay();
      }
    });
    box.addEventListener('focus', function () { box.select(); });
  });
})();
