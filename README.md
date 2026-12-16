# 单词记录本 Word Notebook


当前版本：**v1.5.3**（2026-12-16）
中文说明 | [English](README.en.md)

一个可以部署在自己 NAS / 服务器上的英语单词本：记单词、查词自动补中文多义项释义和例句、
间隔复习，再加上小游戏和 AI 智能短文，让复习不只是翻卡片。

零依赖后端（Python 标准库 + SQLite），一个 Docker 容器搞定，数据全在自己手里。

**在线演示**：https://whitey901010.github.io/word-notebook/
演示版是纯前端单机模式（数据存在你自己的浏览器里），可以体验查词、复习和趣味游戏；
多用户登录、跨设备同步和 AI 智能短文需要按下面方法部署服务器版。

## 功能

- **多用户**：首个注册账号自动成为管理员（也可用环境变量预置管理员），之后每人注册自己的账号；
  单词、复习进度、AI 设置互不可见。管理员可在页面里开关「允许新用户注册」。
- **内置离线词库**：4.1 万词（ECDICT 精简版），查词秒回中文多义项释义、音标，
  带英文释义、发音朗读和难度参考（A1–C2）；标签栏留给用户自己打。
  例句在线补：词典源里没例句的词（如 coward）会自动从 Tatoeba 例句库补一条带中文翻译的短句。
- **📖 阅读抓词**：粘贴英文短文，点任意生词看释义、一键加入单词本，
  例句自动带原文那一句；已在库里的词标绿。服务器版还可以粘贴文章链接，
  自动抓取正文（自动去掉导航、广告等杂质）再抓词。
- **🧩 浏览器插件**：`extension/` 文件夹，Firefox/Chrome 可用。
  任意网页选中生词右键一键存入（设置页生成令牌），详见 extension/README.md。
- **间隔复习**：简化 SM-2 算法，答「不认识 / 有点模糊 / 认识了」自动安排下次复习。
- **趣味复习**：选择题（英译中/中译英）、例句填空、连连看、生词短文（例句串读，高亮点词看释义）。
  到期词的答题结果会记入复习进度。
- **🤖 AI 智能短文**：每用户可配自己的 AI 接口（OpenAI 兼容格式），
  用自己账号里的生词现编一篇 A2 短文，带中文大意和理解题。
- **防重复**：添加已有的词会被拦下并提示（不分大小写）；设置页有「清理重复单词」，
  把存量重复合并成一条，保留复习进度最高的那条。
- **备份与迁移**：Markdown 导出/导入（人可读，每词一个标题）、
  完整备份 JSON 导出/导入（保留复习进度）、导出到 Anki。导入时已有的词自动跳过不覆盖。
  已存旧词可一键「补例句」「丰富释义」。
- **发音**：设备自带 TTS 朗读。

## 快速部署（Docker Compose）

```bash
git clone https://github.com/whitey901010/word-notebook.git
cd word-notebook
docker compose up -d
```

镜像由 GitHub Actions 自动构建发布（`ghcr.io/whitey901010/word-notebook:latest`，
支持 amd64 / arm64），拉取即可，不用本地构建。更新版本时 `docker compose pull && docker compose up -d`；
装了 Watchtower 的话会自动更新（compose 里已带开启标签）。数据在同目录 `data/`，更新不动数据。

浏览器打开 `http://你的服务器IP:8765`：

1. 第一次打开会让你**创建管理员账号**（就是你本人）。
   也可以在 `docker-compose.yml` 里用 `ADMIN_USERNAME` / `ADMIN_PASSWORD` 预置管理员。
2. 之后家人朋友打开同一地址，各自注册自己的账号使用。
3. 手机浏览器打开同一地址，添加到主屏幕即可当 App 用。

飞牛 fnOS：把项目文件夹上传到 NAS，Docker 应用 → Compose → 新建项目，
选项目文件夹 / `docker-compose.yml`，拉取镜像并启动，然后打开 `http://NAS的IP:8765`。
之后更新不用重建：Watchtower 会自动拉新镜像重启，或手动在 Compose 项目里拉取更新。

## 配置 AI 智能短文

登录后在页面下方「🤖 智能短文设置」填写，支持一切 OpenAI 兼容接口，页面里有一键预设。每个预设独立保存自己的地址、模型和 Key，切换预设不会互相覆盖；保存过一次的预设点一下就直接切换，生成短文用当前「·使用中」的预设：

| 服务 | API 地址 | 模型名示例 |
| --- | --- | --- |
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` |
| OpenRouter | `https://openrouter.ai/api/v1` | `openai/gpt-4o-mini` |
| Gemini | `https://generativelanguage.googleapis.com/v1beta/openai/` | `gemini-2.5-flash` |
| Ollama（本地） | `http://host.docker.internal:11434/v1` | `llama3.1` |
| Cloudflare Workers AI（免费） | `https://api.cloudflare.com/client/v4/accounts/{Account ID}/ai/v1` | `@cf/zai-org/glm-4.7-flash` |

**Cloudflare 免费预设**：点设置里的「Cloudflare 免费」，填 Account ID 和 API Token、选模型，
一键填入地址/模型/Key。Workers AI 免费额度每天 10,000 Neurons（00:00 UTC 重置），
超额直接报错、不会自动扣费，不用绑卡；GLM-4.7-Flash 约够 310 篇短文/天，
Llama-3.3-70B 约 56 篇/天。Account ID 和 Token 在 Cloudflare 后台 →
AI → Workers AI → Use REST API 页面获取（Create a Workers AI API Token 创建，
只显示一次；同一页有 Account ID）。

填好后先点「测试连接」：由服务器直连接口发一个最小请求，明确告诉你是
连接成功、鉴权失败（网络通但 Key 不对或已失效），还是网络不通（NAS 直连不了外网）。
没保存的填写内容也能测，保存后才生效，不会覆盖现有配置。

API Key 只存在服务器数据库里，页面永不回显。配好后点「🤖 AI 智能短文」，
会优先用你到期/学习中的生词生成短文。生成费用由你自己的 API 账号承担
（Cloudflare 免费额度内不收费）。

## 数据与备份

所有数据（账号、单词、复习进度、AI 设置）都在 `data/words.db` 一个文件里。
备份就是停掉容器后拷走整个 `data` 文件夹；恢复时放回原处再启动。
也可以在页面里定期导出「完整备份」JSON。

> ⚠️ `data/words.db` 里包含密码哈希和 AI API Key，请像保护密码一样保护这个文件，
> 不要把它提交到 Git 或发给别人（`.gitignore` 已默认排除）。

## 安全说明

- 为局域网 / 自托管设计。**不要直接把 8765 端口暴露到公网**；
  需要外网访问请走 Tailscale 等组网工具，或在前面加 HTTPS 反向代理并设置 `COOKIE_SECURE=1`。
- 密码用 PBKDF2-HMAC-SHA256 加盐哈希存储；会话 Cookie 为 HttpOnly；
  登录失败 10 次锁定 5 分钟。
- 查词补全需要联网访问免费词典/翻译/例句接口；离线时可手动填写，记词和复习不受影响。

## 本地开发

不需要 Docker 也能跑（Python 3.10+，零依赖）：

```bash
DATA_DIR=./data PORT=8765 python3 app/server.py
# 打开 http://127.0.0.1:8765
```

项目结构：

```
app/server.py          后端：多用户、单词 API、AI 短文接口（标准库 + SQLite）
app/dict.json.gz       内置离线词库（ECDICT 精简，4.1 万词）
extension/             浏览器抓词插件（Firefox / Chrome）
app/public/index.html  前端：单文件页面（查词、复习、游戏、设置）
index.html             GitHub Pages 在线演示（与前端同一文件，单机模式运行）
docker-compose.yml     一键部署
Dockerfile             python:3.12-alpine 镜像
```

## 路线图

- [ ] AI 短文难度/长度可选，生成历史保存
- [ ] 单词发音音频、例句朗读
- [ ] 复习统计与打卡日历
- [ ] 管理员用户管理（重置密码、删除用户）
- [ ] PWA 离线支持
- [ ] 2.0 国际版：支持学习中文 / 德语 / 法语等，界面语言切换

欢迎提 Issue 和 PR，一起改进。

## 许可证

[MIT](LICENSE)

词库数据来自 [ECDICT](https://github.com/skywind3000/ECDICT)（MIT 许可证），精简方法见 `tools/build_dict.py`。
