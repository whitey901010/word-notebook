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

$("captureBtn").addEventListener("click", () => {
  const word = $("word").value.trim();
  if (!word) { $("msg").textContent = "先输入单词"; return; }
  $("msg").textContent = "保存中…";
  api.runtime.sendMessage({ type: "capture", word: word, example: "" }, (resp) => {
    if (api.runtime.lastError) { $("msg").textContent = "失败：" + api.runtime.lastError.message; return; }
    if (!resp || !resp.ok) { $("msg").textContent = "失败：" + ((resp && resp.error) || "未知错误"); return; }
    $("msg").textContent = resp.data.exists
      ? word + " 已经在单词本里了"
      : "已加入 ✓ " + ((resp.data.word && resp.data.word.meaning) || "");
    $("word").value = "";
  });
});
