// Zip一括登録の確認：チェックの入った行だけ、日付とタイトルを必須にする
// （チェックを外した行の空欄で、ブラウザが「入力してください」と止めないように）
(function () {
  const form = document.getElementById("zip-rows");
  if (!form) return;
  form.querySelectorAll("fieldset").forEach((box) => {
    const check = box.querySelector('input[type="checkbox"]');
    const sync = () => box.querySelectorAll("[data-need]").forEach((el) => { el.required = check.checked; });
    check.addEventListener("change", sync);
    sync();
  });
})();
