// data-once のフォーム（写真・進捗資料・報告）：送信したら、返事が来るまでボタンを押せなくする。
// 写真などは送るのに時間がかかり、続けて押すと2回送られて二重に保存されていた（2026-10-21）。
// サーバー側でも同じ送信は1回しか保存しない（once.py）。これは押した人に「送っている」と見せるため。
document.querySelectorAll("form[data-once]").forEach((form) => {
  form.addEventListener("submit", (event) => {
    if (form.dataset.sending) {
      event.preventDefault();
      return;
    }
    form.dataset.sending = "1";
    form.querySelectorAll("button[type=submit]").forEach((btn) => {
      btn.dataset.label = btn.textContent;
      btn.textContent = document.documentElement.lang === "en" ? "Sending… (please wait)" : "送っています…（このまま待ってください）";
      // その場で disabled にすると送信が止まるブラウザがあるので、送り始めてから
      setTimeout(() => { btn.disabled = true; }, 0);
    });
  });
});
// 「戻る」でこの画面に戻ったとき（ブラウザが前の状態をそのまま出す）、ボタンを元に戻す
window.addEventListener("pageshow", (event) => {
  if (!event.persisted) return;
  document.querySelectorAll("form[data-once]").forEach((form) => {
    delete form.dataset.sending;
    form.querySelectorAll("button[type=submit]").forEach((btn) => {
      btn.disabled = false;
      if (btn.dataset.label) btn.textContent = btn.dataset.label;
    });
  });
});

// 書きかけのまま画面を離れようとしたら（別のリンク・タブを閉じる・再読み込み・戻る）、ブラウザの確認を出す。
// 文はブラウザが決める（「このサイトを離れますか？行った変更が保存されない可能性があります。」など）。
// 対象：data-once のフォーム（報告・出張報告・進捗資料・写真）と data-unsaved のフォーム（進捗資料の修正など）。
// 人が入力・選択したら「書きかけ」にする（画面のJSが自動で入れた値では付けない）。送信するときは聞かない。
// 入力のエラー・警告で戻ってきた画面は、まだ保存されていないので、開いた時点で「書きかけ」にする。
(function () {
  const forms = [...document.querySelectorAll("form[data-once], form[data-unsaved]")];
  if (!forms.length) return;
  let dirty = !!document.querySelector(".errors, .warnings");
  let leaving = false;
  forms.forEach((form) => {
    const mark = (event) => { if (event.isTrusted) dirty = true; };
    form.addEventListener("input", mark);
    form.addEventListener("change", mark);
    form.addEventListener("submit", () => { leaving = true; });
  });
  window.addEventListener("beforeunload", (event) => {
    if (!dirty || leaving) return;
    event.preventDefault();
    event.returnValue = "";  // 古いブラウザ向け（これが無いと確認が出ないものがある）
  });
  // 「戻る」でこの画面に戻ったときは、送信の途中ではない
  window.addEventListener("pageshow", (event) => { if (event.persisted) leaving = false; });
})();
