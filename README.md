<div align="center">
<img src="logo.png" alt="鸣潮声骸评分" width="160" />
<h1>鸣潮声骸评分</h1>
<p><strong>通过小维 API 提供快速的鸣潮声骸评分，支持截图评分、指令与 LLM 工具调用，未填 Token 时也可使用网页免费接口。</strong></p>
<p><sub>声骸评分 &nbsp;&nbsp; 截图评分 &nbsp;&nbsp; 上下文缓存 &nbsp;&nbsp; 角色别名 &nbsp;&nbsp; LLM 工具</sub></p>
<p><strong>中文</strong> &nbsp;/&nbsp; <a href="README_en.md">English</a></p>
</div>

## 功能

- **截图评分**：发送游戏内声骸面板的截图，插件会把评分结果图发回聊天。
- **两种评分方式**：用指令精确指定角色名、COST 与主词条；或让支持工具调用的 LLM 在对话里直接调用 `score_wuthering_waves_echo` 工具评分。
- **多图与引用**：支持一次发送多张图片，也支持对聊天中回复（引用）的图片进行评分。
- **上下文图片缓存**：插件会缓存对话中最近的图片，先发图再发指令也能评分。
- **角色别名**：可选开启自定义角色别名，在插件配置里直接维护别名（多行列表或原始 JSON），把输入的角色别名映射为标准角色名。

### 新增功能

- **评分图模板池**：可指定评分图使用的模板。
- **自定义权重**：在指令或 LLM 工具里带上 `cw_xxxxxxxx` 权重 ID，即可按该权重评分（权重见 [www.loping151.site](https://www.loping151.site)）。
- **输出语言**：可在插件配置里选择评分图输出语言（`lang`）。
- **无需 Token 也能用**：未填 `xwtoken` 时默认改用网页免费接口评分，该接口按 IP 每日限次；填了 `xwtoken` 优先走 Token 接口。

## 如何获取 xwtoken

1. 先去原始项目 [Loping151/XutheringWavesUID](https://github.com/Loping151/XutheringWavesUID#%E8%AF%B4%E6%98%8E) 的「说明」页，按说明加入群。
2. 群公告里有注册链接，打开链接注册。
3. 注册完成后按群公告方式通过审核即可获取。

## 指令

| 指令 | 权限 | 说明 |
|------|------|------|
| `/评分 [角色名] [Cost] [主词条]` | 全部 | 对声骸截图评分，参数均可省略；也可用 `查分` / `声骸` / `生蚝` 触发，参数不用空格（如 `/评分卡提1c`） |
| `/清空评分缓存` | 全部 | 清空当前会话的上下文图片缓存，避免评分到错误的图片 |

例：发送图片并附 `/评分卡提1c`，或先发图再发 `/声骸 吟霖 4c 导电伤害`。

自定义权重：在指令里带上 `cw_xxxxxxxx` 权重 ID，如 `/评分卡提1c cw_xxxxxxxx`。

### LLM 模式

在人格设置中启用 `score_wuthering_waves_echo` 工具后，可以直接用自然语言让 LLM 为图片中的声骸评分，例如「帮我看一下这个声骸」「看看这个 1c 给大贝姐用怎么样？」。上下文缓存和角色别名同样生效。

## 配置

### 基础

| 配置项 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| 小维API Token（`xwtoken`） | string | `""` | 填写后优先走 Token 接口，获取方式见「如何获取 xwtoken」；未填时回退到下方网页免费接口 |
| 无 Token 时回退网页免费接口（`web_fallback`） | bool | `true` | `xwtoken` 为空时使用网页版评分接口；填了 `xwtoken` 优先走 Token 接口。该接口按 IP 每日限次，用完后当天无法再评分 |
| API Endpoint（`endpoint`） | string | `https://scoreecho.loping151.site/score` | 评分 API 的完整 URL，通常无需修改 |
| 网页免费接口地址（`web_endpoint`） | string | `https://scoreecho.loping151.site/web/score` | 仅未填 Token 时使用，通常无需修改 |

### 输出

| 配置项 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| 输出语言（`lang`） | string | `chs` | 输出语言：chs（简体中文）、en（English）、cht（繁體中文）、jp（日本語）、kr（한국어） |
| 评分图模板池（`templates`） | list | `["all"]` | 可选 `all`、`ribbon`、`porcelain`、`midnight`、`scoreband`、`legacy_dark`；各模板样式见「其它」中的示意图，留空或包含 `all` 时按全部模板随机 |

### 数据

| 配置项 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| 是否开启上下文图片缓存（`enable_context_cache`） | bool | `true` | 开启后会缓存近期消息中的图片 |
| 上下文缓存图片数量（`context_cache_size`） | int | `2` | 每个会话最多缓存的图片数量，仅在开启上下文图片缓存时生效 |

### 高级

| 配置项 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| 是否启用自定义角色别名（`enable_alias_mapping`） | bool | `false` | 开启后把下方设置的别名映射为标准角色名再进行评分 |
| 自定义角色别名（`alias_list`） | template_list | `[]` | 可重复添加多条，每条填「角色名」与「别名」（多个别名用逗号分隔） |
| 角色别名原始 JSON（`alias_json`） | text | 空 | 可选，WutheringWavesUID 原始格式 JSON（`{"标准角色名": ["别名", ...]}`），与上方列表合并生效 |

> 别名不会再读取外部文件；直接在这两项里配置，随插件配置保存在 AstrBot 配置中。

## 其它

### 评分图模板选项

`templates` 可选的评分图模板样式：

![评分图模板样式](docs/score_templates.png)

### 致谢

本插件基于 [Loping151/ScoreEcho](https://github.com/Loping151/ScoreEcho) 的 API 进行二次开发并适配 AstrBot，核心的图像识别与评分能力由原作者提供；本仓库（XTsat）在上游 AstrBot 适配版基础上维护并新增功能。

### 常见问题

- 无法评分时，先检查是否配置了有效的 `xwtoken`（获取方式见「如何获取 xwtoken」），以及 LLM 模型提供商是否可用。使用网页免费接口时若提示今日次数已用完，请填写 `xwtoken` 或次日再试。
