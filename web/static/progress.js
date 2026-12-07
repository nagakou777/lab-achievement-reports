// 進捗資料のフォーム（/progress/new）。
// - 最終版を選ぶと、ファイル名（[年]_[名前]-[苗字]_[資料番号]([修正回数])）から資料番号を選び、合わないところを知らせる
// - PPTXなら1枚目のタイトルを読み、ポップアップで「題目をこれにしますか」と確かめてから入れる（勝手には入れない）
// - 元データを選んだら「後で足す」を外し、「後で足す」なら元データの欄を必須にしない
// - 選んだ人をこのブラウザに覚える（人を選ぶ画面に「前回この端末で選んだ人」を出す）
(function () {
  const en = document.documentElement.lang === "en";
  const pptx = document.getElementById("pptx");
  if (!pptx) return;
  const number = document.getElementById("number");
  const check = document.getElementById("pptx-check");
  const title = document.getElementById("title");
  const example = document.getElementById("suggested");
  const RULE = /^(\d{4})_([A-Za-z]+)-([A-Za-z]+)_(\d{3})\((\d+)\)/;
  let lastName = "";

  // 資料番号を選び直したら、ファイル名の例の番号も合わせる
  function syncExample() {
    if (number && example) {
      example.textContent = example.textContent.replace(/_\d{3}\(/, "_" + String(number.value).padStart(3, "0") + "(");
    }
  }
  if (number) number.addEventListener("change", syncExample);

  function checkName(name) {
    const m = name.match(RULE);
    const notes = [];
    if (!m) return notes;   // ルールの形でないときは、filename-check.js が知らせて直す道を出す
    if (pptx.dataset.fy && m[1] !== pptx.dataset.fy) notes.push(en ? `The year in the file name (${m[1]}) differs from FY${pptx.dataset.fy}.` : `ファイル名の年（${m[1]}）が、${pptx.dataset.fy}年度と違います。`);
    const expected = (pptx.dataset.name || "").toLowerCase();   // 名前の照合は小文字にそろえて比べる（例の「Taro-Tanaka」も小文字にする）
    const who = `${m[2]}-${m[3]}`.toLowerCase();
    const swapped = `${m[3]}-${m[2]}`.toLowerCase();  // 名前と苗字が逆でもOK
    if (expected && who !== expected && swapped !== expected) notes.push(en ? `The name in the file name (${m[2]}-${m[3]}) differs from this person (${pptx.dataset.name}).` : `ファイル名の名前（${m[2]}-${m[3]}）が、この人（${pptx.dataset.name}）と違います。`);
    if (number) {
      const n = String(Number(m[4]));
      const opt = [...number.options].find((o) => o.value === n);
      if (opt) {
        if (number.value !== n) {
          number.value = n;
          syncExample();
          notes.push(en ? `Selected material number ${opt.textContent.split("（")[0]} from the file name.` : `ファイル名から、資料番号 ${opt.textContent.split("（")[0]} を選びました。`);
        }
      } else if ((pptx.dataset.used || "").split(",").includes(n)) {
        notes.push(en ? `Material number ${m[4]} in the file name is already used. For a fixed version, use “Re-upload a fixed version” on that material’s page.` : `ファイル名の資料番号（${m[4]}）は、もう使っています。直した版なら、その資料の画面の「直した版を上げ直す」から上げてください。`);
      } else {
        const last = number.options[number.options.length - 1];
        notes.push(en ? `Material number ${m[4]} in the file name cannot be chosen (up to ${last ? last.textContent.split("（")[0] : ""}). Check the number in the file name.` : `ファイル名の資料番号（${m[4]}）は選べません（選べるのは ${last ? last.textContent.split("（")[0] : ""} まで）。ファイル名の番号を確かめてください。`);
      }
    }
    return notes;
  }

  // 題目の確認。dialog が使えないブラウザでは confirm で聞く
  function ask(question, proposed) {
    const dlg = document.getElementById("title-dialog");
    if (!dlg || typeof dlg.showModal !== "function") return Promise.resolve(window.confirm(`${question}\n\n${proposed}`));
    document.getElementById("title-dialog-q").textContent = question;
    document.getElementById("title-dialog-text").textContent = proposed;
    return new Promise((resolve) => {
      const done = (ok) => { dlg.close(); resolve(ok); };
      dlg.querySelector('[value="use"]').onclick = () => done(true);
      dlg.querySelector('[value="keep"]').onclick = () => done(false);
      dlg.oncancel = () => resolve(false);
      dlg.showModal();
    });
  }

  async function proposeTitle(file) {
    if (!/\.pptx$/i.test(file.name)) return;
    const body = new FormData();
    body.append("pptx", file);
    let found = "";
    try {
      const res = await fetch("/progress/title", { method: "POST", body });
      found = res.ok ? (await res.json()).title || "" : "";
    } catch (e) {
      return;  // 読めなければ何も聞かない（題目は本人が書く）
    }
    const now = title.value.trim();
    if (!found || found === now) return;
    const question = en ? (now ? `Replace the title with the first slide’s title? (now: “${now}”)` : "Use the first slide’s title as the title?")
      : (now ? `題目を、1枚目のタイトルに置き換えますか？（今は「${now}」）` : "題目を、1枚目のタイトルにしますか？");
    if (await ask(question, found)) {
      title.value = found;
      title.dispatchEvent(new Event("input", { bubbles: true }));
    }
    title.focus();
  }

  function onPick() {
    const file = pptx.files && pptx.files[0];
    if (!file || file.name === lastName) return;
    lastName = file.name;
    check.textContent = checkName(file.name).join(" ");
    proposeTitle(file);
  }
  pptx.addEventListener("dz-change", onPick);
  pptx.addEventListener("change", onPick);

  // 元データと「後で足す」
  const source = document.getElementById("source_data"), later = document.getElementById("source_later");
  if (source && later) {
    const sync = () => {
      const has = source.files && source.files.length > 0;
      if (has) later.checked = false;
      source.required = !later.checked;
    };
    source.addEventListener("dz-change", sync);
    source.addEventListener("change", sync);
    later.addEventListener("change", sync);
    sync();
  }

  // この人を、このブラウザに覚える
  try {
    const me = JSON.parse(document.getElementById("progress-member").textContent);
    localStorage.setItem("gyoseki.progressMember", JSON.stringify(me));
  } catch (e) { /* 覚えられなくても困らない */ }
})();

// 人を選ぶ画面（/progress/new）：前回この端末で選んだ人を、一覧の上に出す
(function () {
  const box = document.getElementById("remembered-member");
  if (!box) return;
  let me = null;
  try { me = JSON.parse(localStorage.getItem("gyoseki.progressMember") || "null"); } catch (e) { me = null; }
  if (!me || !me.id) return;
  const link = document.querySelector(`.choice-list a[href="/progress/new?member=${Number(me.id)}"]`);
  if (!link) return;  // 一覧にいない（修了した・別の人の端末）
  box.querySelector("a").href = link.getAttribute("href");
  box.querySelector("a").textContent = link.textContent;
  box.hidden = false;
})();
