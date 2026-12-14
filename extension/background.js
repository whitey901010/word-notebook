// 单词记录本抓词：右键菜单 / 快捷键把选中生词存进自托管单词本
const api = typeof browser !== "undefined" ? browser : chrome;

api.runtime.onInstalled.addListener(() => {
  api.contextMenus.create({
    id: "wn-capture",
    title: "加入单词记录本：%s",
    contexts: ["selection"]
  });
});

async function getConfig() {
  const cfg = await api.storage.local.get(["server", "token"]);
  return { server: (cfg.server || "").replace(/\/+$/, ""), token: cfg.token || "" };
}

async function capture(word, example) {
  const { server, token } = await getConfig();
  if (!server || !token) {
    throw new Error("还没配置服务器地址和令牌，点插件图标先设置");
  }
  const r = await fetch(server + "/api/capture", {
    method: "POST",
    headers: { "Content-Type": "application/json", "Authorization": "Bearer " + token },
    body: JSON.stringify({ word: word, example: example || "" })
  });
  const data = await r.json().catch(() => null);
  if (!r.ok) throw new Error((data && data.error) || ("请求失败 " + r.status));
  return data;
}

function notify(title, message) {
  if (api.notifications) {
    api.notifications.create({
      type: "basic",
      iconUrl: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII=",
      title: title,
      message: message
    });
  }
}

// 从当前页面取选中词所在的整句，作为例句
async function sentenceFromTab(tabId, word) {
  try {
    const results = await api.scripting.executeScript({
      target: { tabId: tabId },
      func: (w) => {
        const sel = window.getSelection();
        let text = "";
        if (sel && sel.anchorNode) {
          let node = sel.anchorNode;
          while (node && node.nodeType !== 1) node = node.parentNode;
          text = (node && (node.innerText || node.textContent)) || "";
        }
        text = text.replace(/\s+/g, " ").trim();
        const sentences = text.match(/[^.!?]+[.!?]+|[^.!?]+$/g) || [];
        const re = new RegExp("\\b" + w.replace(/[-']/g, "\\$&") + "\\b", "i");
        for (const s of sentences) if (re.test(s)) return s.trim().slice(0, 300);
        return "";
      },
      args: [word]
    });
    return (results && results[0] && results[0].result) || "";
  } catch (e) {
    return "";
  }
}

api.contextMenus.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId !== "wn-capture") return;
  const word = (info.selectionText || "").trim().split(/\s+/)[0].replace(/^[^A-Za-z]+|[^A-Za-z\-']+$/g, "");
  if (!word) return;
  try {
    const example = tab && tab.id ? await sentenceFromTab(tab.id, word) : "";
    const data = await capture(word, example);
    if (data.exists) notify("单词记录本", word + " 已经在单词本里了");
    else notify("单词记录本", "已加入 " + word + (data.word && data.word.meaning ? "：" + data.word.meaning : ""));
  } catch (e) {
    notify("单词记录本抓词失败", e.message);
  }
});

// popup 手动抓词走消息
api.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg && msg.type === "capture") {
    capture(msg.word, msg.example)
      .then((data) => sendResponse({ ok: true, data: data }))
      .catch((e) => sendResponse({ ok: false, error: e.message }));
    return true;
  }
});
