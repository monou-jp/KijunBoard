// SPDX-License-Identifier: AGPL-3.0-only
// KijunBoard 共通スクリプト（外部ライブラリ不要。Bootstrap同梱分のみ使用）
// Content-Security-Policy でインラインスクリプトを禁止しているため、画面の動作はここに集約する
document.addEventListener("DOMContentLoaded", function () {
  // 削除などの確認
  document.querySelectorAll("form[data-confirm]").forEach(function (f) {
    f.addEventListener("submit", function (e) {
      if (!confirm(f.dataset.confirm)) e.preventDefault();
    });
  });
  // 要件種別ごとに判定パラメータ欄を出し分け
  var kindSel = document.getElementById("req-kind");
  if (kindSel) {
    var sync = function () {
      var k = kindSel.value;
      document.querySelectorAll("[data-kinds]").forEach(function (el) {
        el.style.display = el.dataset.kinds.split(" ").indexOf(k) >= 0 ? "" : "none";
      });
    };
    kindSel.addEventListener("change", sync);
    sync();
  }
  // 選択したら送信（onchange 属性の代わり）
  document.querySelectorAll("select[data-autosubmit]").forEach(function (el) {
    el.addEventListener("change", function () { el.form.submit(); });
  });
  // 印刷ボタン・戻るボタン
  document.querySelectorAll("[data-print]").forEach(function (el) {
    el.addEventListener("click", function () { window.print(); });
  });
  document.querySelectorAll("[data-back]").forEach(function (el) {
    el.addEventListener("click", function () { history.back(); });
  });
  // 一覧の行クリック
  document.querySelectorAll("tr[data-href]").forEach(function (tr) {
    tr.style.cursor = "pointer";
    tr.addEventListener("click", function (e) {
      if (e.target.closest("a,button,input,select,form")) return;
      location.href = tr.dataset.href;
    });
  });
});
