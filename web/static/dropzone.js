// ファイルを選ぶ欄（input type=file）を「ここにファイルを入れる」箱にする。
// - 箱にドラッグ＆ドロップできる。落としたファイル・選び直したファイルは、前に選んだものに足す（multiple の欄）
// - 選んだファイルを名前と大きさで並べ、1つずつ外せる
// - 箱の外に落としても、ブラウザがファイルを開いて画面を離れない（書きかけの入力が消えないように）
// - data-folders の欄（進捗資料の元データ）は、フォルダごと落とす・選ぶこともできる。中のファイルを全部入れ、
//   フォルダの中での位置（例：測定/0925/a.csv）を <name>_paths に送る。サーバーは data/ の下に同じ形で置く
// スマホにはドロップが無いので、ふつうの「ファイルを選ぶ」として動く。
(function () {
  const en = document.documentElement.lang === "en";
  const T = en ? {
    drop: "Drag and drop files here, or",
    dropOne: "Drag and drop a file here, or",
    remove: "Remove",
    outside: "Drop files inside a dashed box.",
    rejected: "This file type cannot be used here: ",
    dropFolder: "Drag and drop files or folders here, or",
    pickFolder: "Choose a folder",
    tooMany: (n, max) => `${n} files are selected; up to ${max} can be uploaded at once. Zip them, or copy them to the NAS folder after submitting.`,
  } : {
    drop: "ここにファイルをドラッグ＆ドロップ、または",
    dropOne: "ここにファイルを1つドラッグ＆ドロップ、または",
    remove: "外す",
    outside: "ファイルは点線の枠の中に落としてください。",
    rejected: "この欄には使えない種類のファイルです：",
    dropFolder: "ここにファイル・フォルダをドラッグ＆ドロップ、または",
    pickFolder: "フォルダを選ぶ",
    tooMany: (n, max) => `${n}個のファイルを選んでいます。一度に上げられるのは${max}個までです。ZIPにまとめるか、提出後にNASのフォルダへコピーしてください。`,
  };
  // フォルダの中にある、要らないファイル（OSが作るもの・Officeの一時ファイル）は入れない
  const JUNK = /^(\.DS_Store|Thumbs\.db|desktop\.ini)$|^~\$/i;
  const canSet = (() => { try { return !!new DataTransfer(); } catch (e) { return false; } })();

  function size(n) {
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(0) + " KB";
    return (n / 1024 / 1024).toFixed(1) + " MB";
  }

  function accepts(input, file) {
    const rules = (input.accept || "").split(",").map((s) => s.trim().toLowerCase()).filter(Boolean);
    if (!rules.length) return true;
    const name = file.name.toLowerCase(), type = (file.type || "").toLowerCase();
    return rules.some((r) => r.startsWith(".") ? name.endsWith(r)
      : r.endsWith("/*") ? type.startsWith(r.slice(0, -1)) : type === r);
  }

  // 落としたフォルダの中を全部読む（readEntries は少しずつ返すので、空になるまで読む）
  function readAll(dir) {
    const reader = dir.createReader();
    let out = [];
    return new Promise((resolve, reject) => {
      const next = () => reader.readEntries((batch) => {
        if (!batch.length) return resolve(out);
        out = out.concat(batch);
        next();
      }, reject);
      next();
    });
  }

  async function walk(entry, paths) {
    if (entry.isFile) {
      const f = await new Promise((resolve, reject) => entry.file(resolve, reject));
      paths.set(f, entry.fullPath.replace(/^\//, ""));
      return [f];
    }
    if (!entry.isDirectory) return [];
    let files = [];
    for (const e of await readAll(entry)) files = files.concat(await walk(e, paths));
    return files;
  }

  function setup(input) {
    if (input.closest(".dropzone") || input.hasAttribute("data-dz-skip")) return;
    const folders = input.hasAttribute("data-folders") && canSet;
    const paths = new Map();  // ファイル → フォルダの中での位置
    const rel = (f) => paths.get(f) || f.webkitRelativePath || f.name;
    const zone = document.createElement("div");
    zone.className = "dropzone";
    const text = document.createElement("p");
    text.className = "dz-text";
    text.textContent = folders ? T.dropFolder : input.multiple ? T.drop : T.dropOne;
    const list = document.createElement("ul");
    list.className = "dz-files";
    const msg = document.createElement("p");
    msg.className = "dz-msg warn";
    msg.setAttribute("role", "alert");
    input.parentNode.insertBefore(zone, input);
    zone.append(text, input, list, msg);
    let pathsField = null;
    if (folders) {
      // フォルダを選ぶ：別の（送らない）欄で選び、中のファイルをこの欄に足す
      const picker = document.createElement("input");
      picker.type = "file";
      picker.multiple = true;
      picker.webkitdirectory = true;
      picker.hidden = true;
      picker.setAttribute("data-dz-skip", "");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "secondary small";
      button.textContent = T.pickFolder;
      button.addEventListener("click", () => picker.click());
      picker.addEventListener("change", () => { add(Array.from(picker.files)); picker.value = ""; });
      pathsField = document.createElement("input");
      pathsField.type = "hidden";
      pathsField.name = `${input.name}_paths`;
      text.after(button);
      zone.append(picker, pathsField);
    }
    let files = Array.from(input.files);

    function show() {
      list.replaceChildren(...files.map((f, i) => {
        const li = document.createElement("li");
        li.append(`${folders ? rel(f) : f.name}（${size(f.size)}）`);
        if (canSet) {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "secondary small";
          b.textContent = T.remove;
          b.addEventListener("click", () => { files.splice(i, 1); apply(); });
          li.append(" ", b);
        }
        return li;
      }));
      zone.classList.toggle("has-files", files.length > 0);
      const max = Number(input.dataset.maxFiles || 0);
      if (max && files.length > max) { msg.textContent = T.tooMany(files.length, max); msg.dataset.many = "1"; }
      else if (msg.dataset.many) { msg.textContent = ""; delete msg.dataset.many; }
      // 落としたときは change が起きないので、選んだファイルが変わったことを画面の他の処理に知らせる
      input.dispatchEvent(new CustomEvent("dz-change", { bubbles: true }));
    }

    function apply() {
      if (canSet) {
        const dt = new DataTransfer();
        files.forEach((f) => dt.items.add(f));
        input.files = dt.files;
        if (pathsField) pathsField.value = JSON.stringify(files.map(rel));
      }
      show();
    }

    function add(newFiles) {
      newFiles = newFiles.filter((f) => !JUNK.test(f.name));
      const bad = newFiles.filter((f) => !accepts(input, f));
      msg.textContent = bad.length ? T.rejected + bad.map((f) => f.name).join(en ? ", " : "、") : "";
      const ok = newFiles.filter((f) => accepts(input, f));
      if (!input.multiple) {
        files = ok.slice(0, 1).length ? ok.slice(0, 1) : files;
      } else {
        const key = (f) => `${rel(f)}|${f.size}|${f.lastModified}`;
        const seen = new Set(files.map(key));
        files = files.concat(ok.filter((f) => !seen.has(key(f))));
      }
      apply();
    }

    // 別の部品（filename-check.js）が、選んだファイルを入れ替える（名前を直した同じ中身のファイル）
    input.addEventListener("dz-set", (e) => { files = Array.from(e.detail.files); apply(); });
    input.addEventListener("change", () => {
      if (!canSet) { files = Array.from(input.files); show(); return; }
      add(Array.from(input.files));
    });
    zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("over"); });
    zone.addEventListener("dragleave", (e) => { if (!zone.contains(e.relatedTarget)) zone.classList.remove("over"); });
    zone.addEventListener("drop", (e) => {
      e.preventDefault();
      e.stopPropagation();
      zone.classList.remove("over");
      document.body.classList.remove("dragging");
      if (!canSet) { input.files = e.dataTransfer.files; files = Array.from(input.files); show(); return; }
      // フォルダが入っていれば中を読む（items は待つと読めなくなるので、先に entry を取っておく）
      const entries = folders ? Array.from(e.dataTransfer.items || []).map((i) => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean) : [];
      if (entries.some((x) => x.isDirectory)) {
        Promise.all(entries.map((x) => walk(x, paths))).then((lists) => add(lists.flat()));
        return;
      }
      add(Array.from(e.dataTransfer.files));
    });
    show();
  }

  const inputs = document.querySelectorAll('input[type="file"]');
  inputs.forEach(setup);
  if (!inputs.length) return;

  // 枠の外に落としたとき：ブラウザがファイルを開かないように止め、どこに落とすかを知らせる
  let leaveTimer;
  window.addEventListener("dragover", (e) => {
    if (!e.dataTransfer || !Array.from(e.dataTransfer.types || []).includes("Files")) return;
    e.preventDefault();
    document.body.classList.add("dragging");
    clearTimeout(leaveTimer);
    leaveTimer = setTimeout(() => document.body.classList.remove("dragging"), 300);
  });
  window.addEventListener("drop", (e) => {
    if (e.target.closest && e.target.closest(".dropzone")) return;
    e.preventDefault();
    document.body.classList.remove("dragging");
    let toast = document.querySelector(".dz-toast");
    if (!toast) {
      toast = document.createElement("p");
      toast.className = "dz-toast";
      toast.setAttribute("role", "alert");
      document.body.append(toast);
    }
    toast.textContent = T.outside;
    toast.hidden = false;
    setTimeout(() => { toast.hidden = true; }, 4000);
  });
})();
