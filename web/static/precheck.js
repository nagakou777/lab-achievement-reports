// 報告フォーム：送る前に、サーバーでエラー・警告を確かめる（保存はしない）。
// 画面を作り直さないので、選んだファイルが消えない（ブラウザはファイルの選択を入れ直せないため、
// 以前は警告が出るたびにファイルを選び直す必要があった）。
// 流れ：「提出する」→ 同じ内容をファイル抜きで precheck=1 で送る → エラーなら箱に出して止める
//   → 警告なら箱に出し、チェックを入れて、もう一度押すと送る → どちらも無ければそのまま送る。
// 確かめに失敗したとき（通信エラーなど）は、今まで通りそのまま送る（サーバーが同じ確認をする）。
// 箱の中身は textContent で入れる（サーバーの文を HTML として解釈しない）。
(function () {
  const form = document.getElementById("report-form");
  const box = document.getElementById("precheck-box");
  if (!form || !box || !window.fetch || !window.FormData) return;

  function section(kind, title, items) {
    const wrap = document.createElement("div");
    wrap.className = kind;
    const p = document.createElement("p");
    p.textContent = title;
    wrap.appendChild(p);
    const ul = document.createElement("ul");
    items.forEach((t) => { const li = document.createElement("li"); li.textContent = t; ul.appendChild(li); });
    wrap.appendChild(ul);
    return wrap;
  }

  function show(node) {
    box.replaceChildren(node);
    node.scrollIntoView({ block: "center", behavior: "smooth" });
  }

  // ファイルの中身は送らない（確かめるだけなので）。選んでいるかどうかだけ印にする
  function payload() {
    const data = new FormData(form);
    let hasFile = false;
    form.querySelectorAll('input[type="file"]').forEach((input) => {
      data.delete(input.name);
      if (input.files && input.files.length) hasFile = true;
    });
    data.set("precheck", "1");
    if (hasFile) data.set("precheck_files", "1");
    return data;
  }

  function proceed(event, key) {
    let hidden = form.querySelector('input[name="confirm_warnings"][type="hidden"]');
    if (key && !form.querySelector('#precheck-box input[name="confirm_warnings"]')) {
      if (!hidden) { hidden = document.createElement("input"); hidden.type = "hidden"; hidden.name = "confirm_warnings"; form.appendChild(hidden); }
      hidden.value = key;
    }
    form.dataset.prechecked = "1";
    form.requestSubmit(event.submitter || undefined);
  }

  // submit.js（送信中の表示）より先に受けるため、document の捕捉段階で処理する
  document.addEventListener("submit", async (event) => {
    if (event.target !== form) return;
    if (form.dataset.prechecked === "1") { delete form.dataset.prechecked; return; }
    if (form.dataset.checking) { event.preventDefault(); event.stopPropagation(); return; }
    event.preventDefault();
    event.stopPropagation();
    form.dataset.checking = "1";
    let result = null;
    try {
      const res = await fetch(form.action || location.href, { method: "POST", body: payload() });
      result = await res.json();
    } catch (err) {
      result = null;
    }
    delete form.dataset.checking;
    if (!result) return proceed(event, "");
    if (result.loaded_updated_at) {
      const loaded = form.querySelector('[name="loaded_updated_at"]');
      if (loaded) loaded.value = result.loaded_updated_at;
    }
    if (result.errors && result.errors.length) {
      return show(section("errors", box.dataset.titleErrors, result.errors));
    }
    if (result.warnings && result.warnings.length) {
      const checked = box.querySelector('input[name="confirm_warnings"]');
      if (checked && checked.checked && checked.value === result.warnings_key) return proceed(event, result.warnings_key);
      const node = section("warnings", box.dataset.titleWarnings, result.warnings);
      const label = document.createElement("label");
      const cb = document.createElement("input");
      cb.type = "checkbox"; cb.name = "confirm_warnings"; cb.value = result.warnings_key;
      label.append(cb, " " + box.dataset.confirmed);
      const note = document.createElement("p");
      note.className = "hint";
      note.textContent = box.dataset.pressAgain;
      node.append(label, note);
      return show(node);
    }
    box.replaceChildren();
    proceed(event, "");
  }, true);
})();
