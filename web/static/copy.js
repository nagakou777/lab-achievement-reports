// 「コピー」ボタン：textarea はその値、それ以外は表示されている文字をコピーする。
// navigator.clipboard は https か localhost でしか使えない（研究室サーバーは http で開く）ので、
// 使えないときは、隠した textarea に入れて選択し、document.execCommand("copy") でコピーする。
function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    return navigator.clipboard.writeText(text);
  }
  return new Promise((resolve, reject) => {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.top = "-1000px";
    document.body.appendChild(area);
    area.select();
    area.setSelectionRange(0, text.length);  // iPhone の Safari 向け
    const ok = document.execCommand("copy");
    document.body.removeChild(area);
    ok ? resolve() : reject(new Error("copy failed"));
  });
}

document.querySelectorAll("button.copy").forEach((btn) => {
  btn.addEventListener("click", () => {
    const el = document.getElementById(btn.dataset.target);
    // 段落（<p>）の間に入る空行は、Word に貼ったときに空の段落になるので1つの改行にする
    const text = el.tagName === "TEXTAREA" ? el.value : el.innerText.replace(/\n{2,}/g, "\n").trim();
    const label = btn.textContent;
    copyText(text).then(
      () => { btn.textContent = document.documentElement.lang === "en" ? "Copied" : "コピーしました"; },
      () => {
        // それでもだめなら、中身を選んだ状態にして、Ctrl+C で写してもらう
        const range = document.createRange();
        range.selectNodeContents(el);
        const sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(range);
        btn.textContent = document.documentElement.lang === "en" ? "Selected. Press Ctrl+C to copy" : "選びました。Ctrl+C でコピー";
      },
    ).finally(() => setTimeout(() => (btn.textContent = label), 2500));
  });
});
