// ファイル名の確認（提出画面のファイル欄）。どの画面も同じ仕様：違えば、ウィザードをポップアップで出して名前だけ自動で直す
// - data-name-check="progress|thesis|report|trip" の file 欄が対象。ファイルを選んだ時点で、サーバー（POST /filename/check）に確かめる。
//   規則は filename_rule.check_file の1か所（ここに規則のコピーは持たない）。区分Aの対象外の業績（特許・受賞・その他）は、サーバーが「問題なし」と返す。
// - 違えば、理由と「ファイル名を直す」を出す。押すと /readme/naming/wizard?embed=1（質問に答えてファイル名を作る画面）がポップアップで開き、
//   「このファイル名にする」で、選んだファイルを同じ中身で名前だけ変えたものに差し替える（元のファイルは触らない）。
// - 名前が違うままのファイルがあるとき、送信を止める。サーバーも同じ確認で止める（画面を通らない提出のため）。
// - 確認に失敗したとき（通信エラーなど）は止めない（サーバーが確かめる）。
// - 置き場が決まっている欄（data-target か form の data-target：report:<番号>・trip:<番号>・progress:<番号>）は、
//   同じ名前のファイルがもう置いてあれば、版を上げるよう警告だけ出す（送信は止めない）。
(function () {
  const en = document.documentElement.lang === "en";
  const T = en ? { fix: "Fix the file name", close: "Close", use: "Wrong file names must be fixed before submitting.", ok: "File name OK", checking: "Checking…" }
    : { fix: "ファイル名を直す", close: "閉じる", use: "ファイル名がルールと違うファイルがあります。直してから送ってください。", ok: "ファイル名OK", checking: "確認中…" };
  // ウィザードのポップアップ（提出画面のファイル欄と、Zipの確認画面が使う）。
  // openFilenameWizard({kind, year, name, ext, number, conf}, onPick)：onPick(新しい名前) を、「このファイル名にする」が押されたときに呼ぶ
  let dialog;
  window.openFilenameWizard = function (params, onPick) {
    if (!dialog) {
      dialog = document.createElement("dialog");
      dialog.className = "fnc-dialog";
      const frame = document.createElement("iframe");
      frame.title = "ファイル名をつくる";
      const close = document.createElement("button");
      close.type = "button"; close.className = "secondary"; close.textContent = T.close;
      close.addEventListener("click", () => dialog.close());
      dialog.append(frame, close);
      document.body.append(dialog);
      window.addEventListener("message", (e) => {
        if (e.origin !== location.origin || !e.data || e.data.type !== "gyoseki-filename" || !dialog.open) return;
        dialog.close();
        if (dialog.onPick && e.data.name) dialog.onPick(e.data.name);
      });
    }
    dialog.onPick = onPick;
    const q = new URLSearchParams({ embed: "1" });
    Object.entries(params).forEach(([k, v]) => { if (v) q.set(k, v); });
    dialog.querySelector("iframe").src = "/readme/naming/wizard?" + q.toString();
    dialog.showModal();
  };

  const inputs = Array.from(document.querySelectorAll("input[type=file][data-name-check]"));
  if (!inputs.length || !window.fetch) return;
  const canSet = (() => { try { return !!new DataTransfer(); } catch (e) { return false; } })();
  const KIND = { progress: "progress", thesis: "thesis-ms", trip: "trip" };

  function val(form, name) {
    const el = form && form.elements[name];
    if (!el) return "";
    if (el.length !== undefined && !el.tagName) { const c = Array.from(el).find((x) => x.checked); return c ? c.value : ""; }
    return el.value || "";
  }

  // 確認に送る内容（誰の・どの番号・どの学会か）を、画面から集める
  function context(input, file) {
    const form = input.form, scope = input.dataset.nameCheck;
    const p = new URLSearchParams({ name: file.name, scope });
    p.set("member_id", input.dataset.memberId || val(form, "member_id"));
    p.set("member_name", val(form, "member_name"));
    if (scope === "progress") p.set("number", input.dataset.number || val(form, "number"));
    const category = val(form, "category");
    p.set("category", category);
    p.set("field", input.name.replace(/_file$/, ""));
    p.set("word", val(form, category === "A" ? "journal_code" : "conference_code"));
    p.set("words", input.dataset.words || "");
    p.set("target", input.dataset.target || (form && form.dataset.target) || "");
    return p;
  }

  function wizardKind(input) {
    const scope = input.dataset.nameCheck;
    if (scope !== "report") return KIND[scope];
    if (val(input.form, "category") === "I") return "lab";
    return input.name === "file_slides_file" ? "conf-slide" : "conf-ms";
  }

  function replace(input, index, name) {
    const list = Array.from(input.files);
    list[index] = new File([list[index]], name, { type: list[index].type, lastModified: list[index].lastModified });
    input.dispatchEvent(new CustomEvent("dz-set", { detail: { files: list } }));
    if (Array.from(input.files).map((f) => f.name).join() !== list.map((f) => f.name).join() && canSet) {   // 箱が無い欄は、直接入れ替える
      const dt = new DataTransfer();
      list.forEach((f) => dt.items.add(f));
      input.files = dt.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
    }
  }

  function openWizard(input, index, info) {
    const file = input.files[index], ext = (file.name.split(".").pop() || "").toLowerCase();
    const word = val(input.form, val(input.form, "category") === "A" ? "journal_code" : "conference_code");
    window.openFilenameWizard({
      kind: wizardKind(input) || "", year: info.year || "", name: info.name_en || "", ext,
      number: input.dataset.number || val(input.form, "number"), conf: word && word !== "-" ? word : "",
    }, (name) => replace(input, index, name));
  }

  inputs.forEach((input) => {
    const box = document.createElement("div");
    box.className = "name-check";
    box.setAttribute("aria-live", "polite");
    input.closest(".dropzone") ? input.closest(".dropzone").after(box) : input.after(box);
    let last = "", seq = 0;
    input.dataset.nameOk = "1";

    async function run() {
      const files = Array.from(input.files || []);
      const sig = files.map((f) => f.name + "|" + f.size).join("\n");
      if (sig === last) return;
      last = sig;
      const mine = ++seq;
      box.replaceChildren();
      input.dataset.nameOk = files.length ? "0" : "1";
      let bad = 0;
      for (let i = 0; i < files.length; i++) {
        let res;
        try {
          const r = await fetch("/filename/check", { method: "POST", body: context(input, files[i]) });
          res = await r.json();
        } catch (e) { input.dataset.nameOk = "1"; return; }   // 確認できなければ止めない
        if (mine !== seq) return;
        if (res.existing) {   // 同じ名前がもう置いてある：警告だけ（止めない）
          const warn = document.createElement("p");
          warn.className = "name-check-same warn";
          warn.textContent = en ? `${files[i].name}: ${res.existing}` : `「${files[i].name}」：${res.existing}`;
          box.append(warn);
        }
        if (res.ok) continue;
        bad++;
        const row = document.createElement("div");
        row.className = "name-check-bad warn";
        const msg = document.createElement("p");
        msg.textContent = en ? `${files[i].name}: ${res.reason}` : `「${files[i].name}」：${res.reason}`;
        const btn = document.createElement("button");
        btn.type = "button"; btn.className = "secondary small"; btn.textContent = T.fix;
        btn.addEventListener("click", () => openWizard(input, i, { name_en: res.name_en }));
        row.append(msg, btn);
        box.append(row);
      }
      input.dataset.nameOk = bad ? "0" : "1";
      if (!bad && files.length) { const p = document.createElement("p"); p.className = "hint"; p.textContent = T.ok; box.append(p); }
    }

    input.addEventListener("change", run);
    input.addEventListener("dz-change", run);
    // 人・番号・学会を選び直したら、もう一度確かめる
    if (input.form) input.form.addEventListener("change", (e) => { if (e.target !== input && e.target.type !== "file") { last = ""; run(); } });
    run();
  });

  // 直していないファイルがあるときは送らない（precheck.js などより先に止める）
  const forms = new Set(inputs.map((i) => i.form).filter(Boolean));
  forms.forEach((form) => form.addEventListener("submit", (e) => {
    const bad = inputs.find((i) => i.form === form && i.files && i.files.length && i.dataset.nameOk === "0");
    if (!bad) return;
    e.preventDefault(); e.stopImmediatePropagation();
    alert(T.use);
    bad.scrollIntoView({ block: "center", behavior: "smooth" });
  }, true));
})();
