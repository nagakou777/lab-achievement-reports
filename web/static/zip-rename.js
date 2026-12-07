// Zipの確認画面：規則外のファイルの「ファイル名を直す」。
// ウィザードのポップアップ（filename-check.js の window.openFilenameWizard）で名前を作り、サーバー（POST /zip/rename）が
// 規則を確かめ直して、その行の名前を仮に差し替える。通ったら確認画面を開き直す（本人が一覧に入れた値はサーバーが引き継ぐ）。
// 差し替えは登録の確定までの仮（一時フォルダの記録だけ）。通らなければ、理由をその行に出して、そのまま残す。
(function () {
  const form = document.getElementById("zip-rows");
  if (!form || !window.fetch) return;   // openFilenameWizard（filename-check.js）はあとから読み込まれるので、押したときに使う
  document.querySelectorAll(".zip-fix").forEach((btn) => {
    btn.addEventListener("click", () => {
      const msg = btn.closest(".zip-row").querySelector(".zip-fix-msg");
      if (!window.openFilenameWizard) return;
      window.openFilenameWizard({ kind: "", year: btn.dataset.year, name: btn.dataset.name, ext: btn.dataset.ext }, async (newName) => {
        const data = new FormData(form);
        data.set("file_id", btn.dataset.file);
        data.set("new_name", newName);
        msg.hidden = true;
        try {
          const res = await fetch("/zip/rename", { method: "POST", body: data });
          const body = await res.json();
          if (body.ok) { location.href = body.url; return; }
          msg.textContent = `「${newName}」にはできません：${body.reason}`;
        } catch (e) {
          msg.textContent = "通信に失敗しました。もう一度試してください。";
        }
        msg.hidden = false;
      });
    });
  });
})();
