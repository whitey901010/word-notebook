const api = typeof browser !== "undefined" ? browser : chrome;
const $ = (id) => document.getElementById(id);

api.storage.local.get(["server", "token"]).then((cfg) => {
  $("server").value = cfg.server || "";
  $("token").value = cfg.token || "";
});

$("saveBtn").addEventListener("click", async () => {
  await api.storage.local.set({
    server: $("server").value.trim().replace(/\/+$/, ""),
    token: $("token").value.trim()
  });
  $("msg").textContent = "设置已保存 ✓";
});

let selectedExample = "";
// 打开插件时自动把网页上选中的词填进单词框，并带上所在整句作例句
(async () => {
  try {
    const tabs = await api.tabs.query({ active: true, currentWindow: true });
    if (!tabs[0] || !tabs[0].id) return;
    const results = await api.scripting.executeScript({
      target: { tabId: tabs[0].id },
      func: () => {
        const sel = window.getSelection();
        const text = sel ? sel.toString().trim() : "";
        if (!text) return { word: "", example: "" };
        const word = text.split(/\s+/)[0].replace(/^[^A-Za-z]+|[^A-Za-z\-']+$/g, "");
        let node = sel.anchorNode;
        while (node && node.nodeType !== 1) node = node.parentNode;
        const block = ((node && (node.innerText || node.textContent)) || "").replace(/\s+/g, " ").trim();
        const sentences = block.match(/[^.!?]+[.!?]+|[^.!?]+$/g) || [];
        const re = new RegExp("\\b" + word.replace(/[-']/g, "\\$&") + "\\b", "i");
        let example = "";
        for (const s of sentences) if (re.test(s)) { example = s.trim().slice(0, 300); break; }
        return { word: word, example: example };
      }
    });
    const r = results && results[0] && results[0].result;
    if (r && r.word) {
      $("word").value = r.word;
      selectedExample = r.example || "";
      $("msg").textContent = "已自动填入选中的词，点「加入单词本」保存";
    }
  } catch (e) { /* 当前页面不允许注入脚本时静默 */ }
})();

$("captureBtn").addEventListener("click", () => {
  const word = $("word").value.trim();
  if (!word) { $("msg").textContent = "先输入单词"; return; }
  $("msg").textContent = "保存中…";
  api.runtime.sendMessage({ type: "capture", word: word, example: selectedExample }, (resp) => {
    if (api.runtime.lastError) { $("msg").textContent = "失败：" + api.runtime.lastError.message; return; }
    if (!resp || !resp.ok) { $("msg").textContent = "失败：" + ((resp && resp.error) || "未知错误"); return; }
    $("msg").textContent = resp.data.exists
      ? word + " 已经在单词本里了"
      : "已加入 ✓ " + ((resp.data.word && resp.data.word.meaning) || "");
    $("word").value = ""; selectedExample = "";
  });
});
