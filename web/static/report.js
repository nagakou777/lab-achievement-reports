// 報告フォーム：選んだ種類の設問だけを出す。
// 隠した部分は fieldset ごと disabled にするので、送信もされず、必須のチェックもかからない。
const REPORT_EN = document.documentElement.lang === "en";   // 画面が英語のとき（base.html の <html lang>）
const LEFT_LABEL = REPORT_EN ? "Graduated / left" : "修了・転出";

(function () {
  const form = document.getElementById("report-form");
  const tripAsked = form.dataset.tripAsked.split(",");
  const tripSwitch = document.getElementById("trip-switch");
  const trip = document.getElementById("trip");
  const commonEnd = document.getElementById("common-end");
  const award = document.getElementById("award");

  function show(el, on) {
    el.hidden = !on;
    el.disabled = !on;
  }

  function update() {
    const cat = (form.querySelector("input[name=category]:checked") || {}).value || "";
    form.querySelectorAll("fieldset[data-cat]").forEach((fs) => show(fs, fs.dataset.cat === cat));
    const asked = tripAsked.includes(cat);
    show(tripSwitch, asked);
    const went = (form.querySelector("input[name=went_on_trip]:checked") || {}).value === "yes";
    const choice = renderTripChoices(asked && went);
    const tripOnly = cat === form.dataset.tripOnly;  // G：出張のみ（発表なし）。出張として保存する
    // 出張の欄は、新しい出張か、今つながっている出張のときだけ出す（ほかの出張に加えるなら、その出張の画面で直す）
    show(trip, tripOnly || (asked && went && (choice === "new" || choice === form.dataset.currentTrip)));
    show(commonEnd, cat !== "" && !tripOnly);  // 出張のみは「その他の備考」を出張の欄の中で聞く
    // 受賞：論文・発表のときだけ聞く。「受賞した」なら賞の欄を出し、必須にする
    if (award) {
      show(award, award.dataset.awardCats.split(",").includes(cat));
      const got = (form.querySelector("input[name=got_award]:checked") || {}).value === "yes";
      const awardBody = document.getElementById("award-body");
      if (awardBody) {
        awardBody.hidden = !got;
        awardBody.querySelectorAll("input, textarea, select").forEach((el) => { el.disabled = !got; });
      }
    }
  }

  // 「この出張に加える」の候補：選んだ人の出張のうち、発表日（会期）に重なるもの。今つながっている出張は必ず出す。
  // 候補が無ければ欄ごと隠し、新しい出張にする。選んだ値（trip_choice）を返す
  const candidates = JSON.parse(document.getElementById("trip-candidates").textContent || "{}");
  const choiceBox = document.getElementById("trip-choice");
  const choiceOptions = document.getElementById("trip-choice-options");
  let lastKey = "";
  function renderTripChoices(on) {
    const fs = [...form.querySelectorAll("fieldset[data-cat]")].find((x) => !x.hidden);
    const get = (name) => ((fs && fs.querySelector(`[name="${name}"]`)) || {}).value || "";
    const start = get("period_start") || get("presented_on"), end = get("period_end") || get("presented_on");
    const member = (form.querySelector("[name=member_name]") || {}).value || "";
    const current = form.dataset.currentTrip;
    const list = on ? (candidates[member] || []).filter((t) => String(t.id) === current
      || (start && end && t.start <= end && start <= t.end)) : [];
    const checked = form.querySelector("input[name=trip_choice]:checked");
    let selected = checked ? checked.value : (form.dataset.tripChoice || current || "new");
    if (selected !== "new" && !list.some((t) => String(t.id) === selected)) selected = "new";
    const key = JSON.stringify([list.map((t) => t.id), selected]);
    if (key !== lastKey) {  // 候補が変わったときだけ作り直す（入力中にちらつかないように）
      lastKey = key;
      choiceOptions.textContent = "";
      const add = (value, text) => {
        const label = document.createElement("label");
        const input = document.createElement("input");
        Object.assign(input, { type: "radio", name: "trip_choice", value, checked: value === selected });
        label.append(input, " " + text);
        choiceOptions.append(label);
      };
      list.forEach((t) => add(String(t.id), (String(t.id) === current ? (REPORT_EN ? "Currently linked trip: " : "今つながっている出張：") : (REPORT_EN ? "Add to this trip: " : "この出張に加える："))
        + `${t.place}（${t.start === t.end ? t.start : t.start + "〜" + t.end}）`));
      add("new", REPORT_EN ? "New trip (enter place and dates below)" : "新しい出張（下に出張先・日程を書く）");
    }
    choiceBox.hidden = list.length === 0;
    // 隠したときも trip_choice=new を送るように、ラジオは残す（隠れた欄も disabled でなければ送られる）
    return selected;
  }

  form.addEventListener("change", update);
  form.addEventListener("input", (ev) => { if (/presented_on|period_/.test(ev.target.name || "")) update(); });
  update();
})();

// 日付の欄に、選べる範囲（min/max）を付けて、矛盾した日付を選びにくくする。
// 最終的なチェックはサーバー側（validate.py）で行う。
(function () {
  const form = document.getElementById("report-form");
  // 帰着日は、会期の最終日（会期の無い発表は発表日）の数日後まで選べる。日数は fields.TRIP_END_AFTER_DAYS（サーバーの検証と同じ）
  const endAfter = Number(form.dataset.tripEndAfter || 0);
  function addDays(day, n) {
    if (!day) return "";
    return new Date(Date.parse(day + "T00:00:00Z") + n * 86400000).toISOString().slice(0, 10);
  }

  function limit() {
    form.querySelectorAll("fieldset[data-cat]").forEach((fs) => {
      const get = (name) => fs.querySelector(`[name="${name}"]`);
      const ps = get("period_start"), pe = get("period_end"), pr = get("presented_on");
      if (ps && pe) pe.min = ps.value || "";
      if (pr && ps) pr.min = ps.value || "";
      if (pr && pe) pr.max = pe.value || "";
    });
    const ts = form.querySelector('[name="trip_start"]'), te = form.querySelector('[name="trip_end"]');
    if (ts && te) {
      const fs = [...form.querySelectorAll("fieldset[data-cat]")].find((x) => !x.hidden);
      const last = fs ? ((fs.querySelector('[name="period_end"]') || {}).value || (fs.querySelector('[name="presented_on"]') || {}).value || "") : "";
      te.min = ts.value || "";
      te.max = addDays(last, endAfter);
      ts.max = te.value || "";
    }
  }

  // 出張の出発日・帰着日が空なら、会期（学内・その他の発表は発表日）を最初の値として入れる。
  // 前泊・後泊は本人が直す。本人が書き換えた日付は上書きしない
  function copyDates() {
    const fs = [...form.querySelectorAll("fieldset[data-cat]")].find((x) => !x.hidden);
    const ts = form.querySelector('[name="trip_start"]'), te = form.querySelector('[name="trip_end"]');
    if (!fs || !ts || !te) return;
    const get = (name) => (fs.querySelector(`[name="${name}"]`) || {}).value || "";
    const start = get("period_start") || get("presented_on"), end = get("period_end") || get("presented_on");
    [[ts, start], [te, end]].forEach(([el, v]) => {
      if (v && (!el.value || el.dataset.auto === "1")) { el.value = v; el.dataset.auto = "1"; }
    });
    // 出張先の欄の例に、開催都市を出す
    const place = form.querySelector('[name="trip_place"]'), city = get("city");
    if (place) place.placeholder = city ? (REPORT_EN ? `e.g. venue or institution in ${city}` : `例: ${city} の会場名・機関名`) : "";
  }
  form.addEventListener("input", (ev) => {
    if (ev.target.name === "trip_start" || ev.target.name === "trip_end") ev.target.dataset.auto = "0";
  });
  form.addEventListener("change", () => { copyDates(); limit(); });

  form.addEventListener("input", limit);
  limit();
})();

// 学会・雑誌の欄：一覧から選んだ行の「区分Aの語」を、隠し欄 <欄>_code に入れる（保存すると、その業績がこの学会に結び付く）。
// 「一覧にない」を自分で選んだら空にする。回・開催地などを書き換える（下の欄）だけでは変えない。下の「[回数]」の処理より先に動く。
(function () {
  const form = document.getElementById("report-form");
  form.addEventListener("change", (ev) => {
    const sel = ev.target;
    if (sel.tagName !== "SELECT") return;
    const code = sel.parentElement.querySelector(`input[type="hidden"][name="${sel.name}_code"]`);
    if (!code) return;
    const opt = sel.options[sel.selectedIndex];
    code.value = opt && opt.dataset.code ? opt.dataset.code : "";
  });
})();

// 一覧の名前に「[回数]」「[都市名]」などが入っているものを選んだら、
// その名前を下の自由記述欄に入れて「一覧にない」に切り替え、本人に書き換えてもらう。
// [西暦] は提出のときに会期・発表日の年で埋めるので、ここでも埋めておく。
(function () {
  const form = document.getElementById("report-form");
  form.addEventListener("change", (ev) => {
    const sel = ev.target;
    if (sel.tagName !== "SELECT" || !/\[[^\]]+\]/.test(sel.value)) return;
    const other = sel.parentElement.querySelector(`input[name="${sel.name}_other"]`);
    if (!other) return;
    const fs = sel.closest("fieldset");
    const day = (fs.querySelector('[name="period_start"]') || fs.querySelector('[name="presented_on"]') || {}).value || "";
    let text = sel.value;
    if (/^\d{4}-\d{2}/.test(day)) {
      const y = Number(day.slice(0, 4)), m = Number(day.slice(5, 7));
      text = text.replace(/\[西暦\]年度/g, `${m >= 4 ? y : y - 1}年度`).replace(/\[西暦\]/g, String(y));
    }
    other.value = text;
    sel.value = "__other__";
    if (/\[[^\]]+\]/.test(text)) {
      other.focus();
      const m = text.match(/\[[^\]]+\]/);
      other.setSelectionRange(m.index, m.index + m[0].length);  // 書き換える所を選んだ状態にする
    }
  });
})();

// 著者・発明者・受賞者の欄（1行に1人）。
// メンバー表の人を選ぶと、名前の書き方（日本語／英語）に合わせて表記を入れる（手で直してもよい）。
// 修了・転出した人は、前の報告で書いた所属を入れる。印（*、**）と所属の注記は、
// 保存するときにサーバー（authors.py）が作る。ここではその見本を下に出すだけ。
(function () {
  const form = document.getElementById("report-form");
  const members = JSON.parse(document.getElementById("author-members").textContent);
  const byId = Object.fromEntries(members.map((m) => [String(m.id), m]));
  const MARKS = ["*", "**", "***", "****", "*****"];
  const HOME = JSON.parse(document.getElementById("home-affiliations").textContent);   // 自分の大学（lab.json。authors.HOME と同じ）

  function langOf(box) {
    return box.querySelector(`select[name="${box.dataset.key}_lang"]`).value;
  }

  function printed(m, lang) {
    return lang === "en" && m.name_en ? m.name_en : m.name_ja;
  }

  function renumber(box) {
    // 行の並び＝著者の順。name の番号を上から振り直す（サーバーは番号の順に読む）
    box.querySelectorAll(".author-row").forEach((row, i) => {
      row.querySelectorAll("[name]").forEach((el) => {
        el.name = el.name.replace(/_\d+$/, `_${i}`);
      });
    });
  }

  function preview(box) {
    const key = box.dataset.key, affil = box.dataset.affil === "1", lang = langOf(box);
    const marks = {}, names = [];
    box.querySelectorAll(".author-row").forEach((row) => {
      const name = row.querySelector(`[name^="${key}_name_"]`).value.trim();
      const affEl = row.querySelector(`[name^="${key}_aff_"]`);
      let aff = affEl ? affEl.value.trim() : "";
      if (HOME.includes(aff.replace(/\s/g, "").toLowerCase())) aff = "";
      if (!name) return;
      if (affil && aff && !(aff in marks)) marks[aff] = MARKS[Math.min(Object.keys(marks).length, MARKS.length - 1)];
      names.push(name + (affil && aff ? marks[aff] : ""));
    });
    let text = names.join(", ");
    if (lang === "en" && names.length === 2) text = names.join(" and ");
    if (lang === "en" && names.length > 2) text = names.slice(0, -1).join(", ") + ", and " + names[names.length - 1];
    const note = Object.entries(marks).map(([a, m]) => m + a).join(", ");
    if (note) text += lang === "en" ? ` (${note})` : `（${note}）`;
    box.querySelector(".author-preview").textContent = text ? (REPORT_EN ? "In the citation: " : "引用文での書き方：") + text : "";
  }

  function fill(row, box, force) {
    const key = box.dataset.key;
    const sel = row.querySelector("select");
    const nameEl = row.querySelector(`[name^="${key}_name_"]`);
    const affEl = row.querySelector(`[name^="${key}_aff_"]`);
    const m = byId[sel.value];
    if (m) {
      if (force || nameEl.dataset.auto === "1" || !nameEl.value) {
        nameEl.value = printed(m, langOf(box));
        nameEl.dataset.auto = "1";
      }
      if (affEl && !m.active && !affEl.value && m.last_aff) affEl.value = m.last_aff;
    } else if (sel.value === "other" && nameEl.dataset.auto === "1") {
      nameEl.value = "";
      nameEl.dataset.auto = "0";
      nameEl.focus();
    }
  }

  function blankRow(box) {
    const rows = box.querySelectorAll(".author-row");
    const row = rows[rows.length - 1].cloneNode(true);
    row.querySelectorAll("input").forEach((el) => {
      if (el.type === "checkbox") el.checked = false;
      else { el.value = ""; el.dataset.auto = "0"; }
    });
    row.querySelector("select").value = "";
    return row;   // 過去の人を出している間は、コピー元の行の選択肢がそのまま付く
  }

  // 修了・転出した人は、ふだんは選択肢に出さない。「修了・転出した人も選べるようにする」を押したときだけ、全部の行に並べる
  // （DOIから入れたときに過去の人が著者になっていれば、自動で押す）
  function showLeft(box) {
    if (box.dataset.left === "1") return;
    box.dataset.left = "1";
    const left = members.filter((m) => !m.active);
    box.querySelectorAll(".author-row select").forEach((sel) => {
      const have = new Set([...sel.options].map((o) => o.value));
      const group = document.createElement("optgroup");
      group.label = LEFT_LABEL;
      left.filter((m) => !have.has(String(m.id))).forEach((m) => {
        const o = document.createElement("option");
        o.value = String(m.id);
        o.textContent = `${m.name}（${m.status}）`;
        group.appendChild(o);
      });
      sel.insertBefore(group, sel.querySelector('option[value="other"]'));
    });
    const button = box.querySelector('[data-act="show-left"]');
    if (button) button.hidden = true;
  }

  form.querySelectorAll(".authors").forEach((box) => {
    const list = box.querySelector(".author-rows");
    box.addEventListener("change", (ev) => {
      const row = ev.target.closest(".author-row");
      if (ev.target.tagName === "SELECT" && row) fill(row, box, true);
      if (ev.target.name === `${box.dataset.key}_lang`) box.querySelectorAll(".author-row").forEach((r) => fill(r, box, false));
      preview(box);
    });
    box.addEventListener("input", (ev) => {
      if (ev.target.name && /_name_\d+$/.test(ev.target.name)) ev.target.dataset.auto = "0";
      preview(box);
    });
    box.addEventListener("click", (ev) => {
      const act = ev.target.dataset && ev.target.dataset.act;
      if (!act) return;
      const row = ev.target.closest(".author-row");
      if (act === "show-left") showLeft(box);
      if (act === "add") list.appendChild(blankRow(box));
      if (act === "up" && row.previousElementSibling) list.insertBefore(row, row.previousElementSibling);
      if (act === "down" && row.nextElementSibling) list.insertBefore(row.nextElementSibling, row);
      if (act === "del") {
        if (list.children.length > 1) row.remove();
        else row.replaceWith(blankRow(box));
      }
      renumber(box);
      preview(box);
    });
    preview(box);
  });

  // 報告者を選んだら、著者などの欄がまだ空のとき、1人目にその人を入れる。
  // 選んだ人はこのブラウザに覚え、次に新しく報告を出すときは最初からその人を選んでおく
  const reporter = document.getElementById("member_name");
  if (reporter && reporter.tagName === "SELECT") {
    if (location.pathname === "/report" && !reporter.value) {
      let saved = "";
      try { saved = localStorage.getItem("gyoseki.reporter") || ""; } catch (e) { saved = ""; }
      if (saved && [...reporter.options].some((o) => o.value === saved)) {
        reporter.value = saved;
        setTimeout(() => reporter.dispatchEvent(new Event("change", { bubbles: true })), 0);
      }
    }
    reporter.addEventListener("change", () => {
      try { if (reporter.value) localStorage.setItem("gyoseki.reporter", reporter.value); } catch (e) { /* 覚えられなくても困らない */ }
      const m = members.find((x) => x.name === reporter.value);
      if (!m) return;
      form.querySelectorAll(".authors").forEach((box) => {
        const rows = [...box.querySelectorAll(".author-row")];
        if (rows.some((r) => r.querySelector("select").value)) return;
        rows[0].querySelector("select").value = String(m.id);
        fill(rows[0], box, true);
        preview(box);
      });
    });
  }
})();

// 英語版HP用の箱と、引用文の箱
// - 英語版HP用の箱（英語の著者名・題目・誌名）は、A の題目に日本語が入ったときだけ、雑誌名のすぐ下に出す。
//   出たときは少しの間、色を付けて目立たせる（サーバーも、題目が日本語でなければ保存しない）
// - 「研究室の人の英語名から作る」：著者の欄の行から、メンバー表の英語名で英語の著者名を作る（その他の人は書いた表記のまま）
// - 引用文の箱（種類ごとの欄のいちばん上）：入力が止まって少したったら、POST /report/cite で引用文を作り直して出す。
//   ファイルは送らない。「自動の引用文を写す」で、手で直す欄に写せる
(function () {
  const form = document.getElementById("report-form");
  if (!form) return;
  const JA = /[\u3040-\u30ff\u4e00-\u9fff]/;
  const sectionA = form.querySelector('fieldset[data-cat="A"]');
  const titleA = sectionA && sectionA.querySelector('[name="title"]');
  let members = [];
  try { members = JSON.parse(document.getElementById("author-members").textContent); } catch (e) { members = []; }

  function currentSection() {
    const cat = (form.querySelector("input[name=category]:checked") || {}).value || "";
    return form.querySelector(`fieldset[data-cat="${cat}"]`);
  }

  // 英語版HP用の箱
  function showEnglish() {
    const ja = Boolean(titleA && JA.test(titleA.value));
    form.querySelectorAll("[data-ja-paper]").forEach((el) => {
      if (ja && el.hidden) {
        el.classList.remove("just-shown");
        void el.offsetWidth;  // アニメーションをやり直す
        el.classList.add("just-shown");
      }
      el.hidden = !ja;
    });
  }
  if (titleA) titleA.addEventListener("input", showEnglish);
  showEnglish();

  const fill = form.querySelector("[data-fill-authors-en]");
  if (fill && sectionA) {
    fill.addEventListener("click", () => {
      const names = [];
      sectionA.querySelectorAll(".authors[data-key=authors] .author-row").forEach((row) => {
        const id = row.querySelector("select").value;
        const written = row.querySelector('input[name^="authors_name_"]').value.trim();
        const m = members.find((x) => String(x.id) === id);
        const name = (m && m.name_en) || written;
        if (name) names.push(name);
      });
      const text = names.length <= 2 ? names.join(" and ") : names.slice(0, -1).join(", ") + ", and " + names[names.length - 1];
      sectionA.querySelector('[name="authors_en"]').value = text;
      refreshCite();
    });
  }

  // 引用文の箱
  let timer = null;
  let asked = 0;
  async function refreshCite() {
    const section = currentSection();
    const box = section && section.querySelector("[data-cite-box]");
    if (!box) return;
    const body = new FormData(form);  // 隠した種類の欄（disabled）は入らない
    for (const [key, value] of [...body.entries()]) {
      if (value instanceof File) body.delete(key);
    }
    const mine = ++asked;
    let result;
    try {
      const res = await fetch("/report/cite", { method: "POST", body });
      if (!res.ok) return;
      result = await res.json();
    } catch (e) {
      return;  // 作れなくても入力には困らない
    }
    if (mine !== asked) return;  // 後から頼んだ分を優先する
    const live = box.querySelector("[data-cite-live]");
    live.textContent = result.cite || live.dataset.empty;
    const enWrap = box.querySelector("[data-cite-en-wrap]");
    enWrap.hidden = !result.needs_english;
    box.querySelector("[data-cite-en]").textContent = result.cite_en || (REPORT_EN ? "(Appears here once you enter the English title)" : "（英語の題目を書くと、ここにできます）");
    showOverride(box);
  }
  function showOverride(box) {
    const text = box.querySelector('[name="citation_override"]');
    box.querySelector("[data-override-used]").hidden = !(text && text.value.trim());
  }
  function later() {
    clearTimeout(timer);
    timer = setTimeout(refreshCite, 500);
  }
  form.addEventListener("input", later);
  form.addEventListener("change", later);
  refreshCite();

  form.querySelectorAll("[data-copy-cite]").forEach((button) => {
    button.addEventListener("click", () => {
      const box = button.closest("[data-cite-box]");
      const text = box.querySelector('[name="citation_override"]');
      const live = box.querySelector("[data-cite-live]");
      if (live.textContent !== live.dataset.empty) text.value = live.textContent.trim();
      showOverride(box);
      text.focus();
    });
  });
})();

// 1行の入力欄（題目など）に貼り付けた改行は、空白にする（PDFからコピーすると行末の改行が入る。ブラウザによっては
// 単語がくっついたり、先頭の行だけになったりする）。サーバー側でも同じ置き換えをする（fields.one_line）
(function () {
  const form = document.getElementById("report-form");
  if (!form) return;
  form.addEventListener("paste", (event) => {
    const el = event.target;
    if (!(el instanceof HTMLInputElement) || el.type !== "text" || !event.clipboardData) return;
    const text = event.clipboardData.getData("text/plain");
    if (!/[\r\n]/.test(text)) return;
    event.preventDefault();
    el.setRangeText(text.replace(/\s*[\r\n]+\s*/g, " "), el.selectionStart, el.selectionEnd, "end");
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
})();

// DOIから入れる（論文A・国際会議B。doi.py の POST /doi/lookup）
// - 空の欄にだけ入れる。書いてある欄は変えず、その名前を知らせる。
// - 雑誌名は一覧の名前と合えばそれを選び、合わなければ「一覧にない」にして下の欄に書く。
// - 著者は、著者の欄が空（報告者が1人目に入っているだけ）のときだけ入れる。研究室の人はメンバー表から選んだ状態にする
(function () {
  const form = document.getElementById("report-form");
  if (!form) return;
  const flat = (s) => (s || "").replace(/\s+/g, "").toLowerCase();

  function labelOf(section, key) {
    const label = section.querySelector(`label[for="f_${key}"]`);
    return label ? label.childNodes[0].textContent.trim() : key;
  }

  function setValue(el, value) {
    el.value = value;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }

  // 戻り値：入れた（true）・書いてあったので変えなかった（false）・同じだった（null）
  function fillField(section, key, value) {
    const el = section.querySelector(`[name="${key}"]`);
    if (!el) return null;
    if (el.tagName === "SELECT") {
      const other = section.querySelector(`[name="${key}_other"]`);
      const current = el.value === "__other__" && other ? other.value : el.value;
      if (current) return flat(current) === flat(value) ? null : false;
      const hit = [...el.options].find((o) => o.value && o.value !== "__other__" && flat(o.value) === flat(value));
      if (hit) { setValue(el, hit.value); return true; }
      if (!other) return false;
      setValue(el, "__other__");
      setValue(other, value);
      return true;
    }
    if (el.value.trim()) return flat(el.value) === flat(value) ? null : false;
    setValue(el, value);
    return true;
  }

  function authorsEmpty(box) {
    const rows = [...box.querySelectorAll(".author-row")];
    return rows.slice(1).every((r) => !r.querySelector("select").value && !r.querySelector('[name*="_name_"]').value.trim());
  }

  function fillAuthors(box, list) {
    const add = box.querySelector('[data-act="add"]');
    while (box.querySelectorAll(".author-row").length < list.length) add.click();
    const rows = box.querySelectorAll(".author-row");
    const everyone = JSON.parse(document.getElementById("author-members").textContent);
    list.forEach((a) => {   // 過去の人が入るときは、先に選択肢を出す
      const m = a.member == null ? null : everyone.find((x) => String(x.id) === String(a.member));
      if (m && !m.active) { const b = box.querySelector('[data-act="show-left"]'); if (b && !b.hidden) b.click(); }
    });
    list.forEach((a, i) => {
      const sel = rows[i].querySelector("select");
      const nameEl = rows[i].querySelector('[name*="_name_"]');
      const id = a.member == null ? "" : String(a.member);
      if (id && [...sel.options].some((o) => o.value === id)) {
        setValue(sel, id);
      } else {
        setValue(sel, "other");
        setValue(nameEl, a.name);
      }
    });
  }

  form.querySelectorAll("[data-doi-box]").forEach((box) => {
    const section = box.closest("fieldset[data-cat]");
    const input = box.querySelector("[data-doi-input]");
    const result = box.querySelector("[data-doi-result]");
    const button = box.querySelector("[data-doi-fill]");
    button.addEventListener("click", async () => {
      result.textContent = box.dataset.filling;
      button.disabled = true;
      const body = new FormData();
      body.append("doi", input.value);
      body.append("category", section.dataset.cat);
      let data;
      try {
        const res = await fetch("/doi/lookup", { method: "POST", body });
        data = await res.json();
      } catch (e) {
        data = { ok: false, message: REPORT_EN ? "Could not reach the server." : "サーバーにつながりませんでした。" };
      }
      button.disabled = false;
      if (!data.ok) { result.textContent = data.message; return; }
      input.value = data.doi;
      const filled = [], kept = [];
      const doiDone = fillField(section, "doi", data.doi);
      if (doiDone === true) filled.push(labelOf(section, "doi"));
      if (doiDone === false) kept.push(labelOf(section, "doi"));
      Object.entries(data.values).forEach(([key, value]) => {
        const done = fillField(section, key, value);
        if (done === true) filled.push(labelOf(section, key));
        if (done === false) kept.push(labelOf(section, key));
      });
      const lines = [];
      if (filled.length) lines.push(box.dataset.filled.replace("{keys}", filled.join(REPORT_EN ? ", " : "、")));
      if (kept.length) lines.push(box.dataset.kept.replace("{keys}", kept.join(REPORT_EN ? ", " : "、")));
      const authorBox = section.querySelector('.authors[data-key="authors"]');
      if (authorBox && data.authors.length && authorsEmpty(authorBox)) {
        fillAuthors(authorBox, data.authors);
        const m = data.authors.filter((a) => a.member != null).length;
        lines.push(box.dataset.authors.replace("{n}", data.authors.length).replace("{m}", m));
      }
      result.textContent = lines.join("\n") || box.dataset.nothing;
    });
  });
})();
