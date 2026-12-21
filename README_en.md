<div align="center">
<img src="logo.png" alt="Echoscore" width="160" />
<h1>Echoscore</h1>
<p><strong>Fast Wuthering Waves Echo scoring via the Xiaowei API, supporting screenshots, commands and LLM tool calls; works without a token via the free web endpoint.</strong></p>
<p><sub>Echo Scoring &nbsp;&nbsp; Screenshot Scoring &nbsp;&nbsp; Context Cache &nbsp;&nbsp; Role Aliases &nbsp;&nbsp; LLM Tool</sub></p>
<p><a href="README.md">中文</a> &nbsp;/&nbsp; <strong>English</strong></p>
</div>

## Features

- **Screenshot scoring**: send a screenshot of an Echo's stat panel in Wuthering Waves and get a score result image back in chat.
- **Two ways to score**: use a command to specify the character, Cost, and main stat precisely, or let an LLM with tool calling invoke the `score_wuthering_waves_echo` tool in conversation.
- **Multiple images and quotes**: send several images at once, or score an image quoted (replied to) in chat.
- **Context image cache**: recent images in the conversation are cached, so you can send the image first and the command afterwards.
- **Timed auto-scoring**: start listening with `/监听评分` and every image sent in that conversation within the time limit is scored automatically — handy for sending a batch of screenshots.
- **Character aliases**: optionally maintain aliases right in the plugin config (multi-row list or raw JSON) and map them to canonical character names.

### New features

- **Score image template pool**: choose which score image template(s) to use.
- **Custom weights**: include a `cw_xxxxxxxx` weight ID in a command or LLM tool call to score with that weight (weights at [www.loping151.site](https://www.loping151.site)).
- **Output language**: choose the score image output language in the plugin config (`lang`).
- **Works without a token**: when `xwtoken` is empty, the plugin falls back to the free web scoring endpoint by default — rate-limited per IP per day; a set `xwtoken` always takes priority.

## How to get xwtoken

1. Go to the [Loping151/XutheringWavesUID](https://github.com/Loping151/XutheringWavesUID#%E8%AF%B4%E6%98%8E) project page and follow its instructions to join the group.
2. The group announcement contains a registration link — open it and register.
3. After registering, complete the review as described in the group announcement to get your xwtoken.

## Commands

| Command | Permission | Description |
|---------|------------|-------------|
| `/评分 [角色名] [Cost] [主词条]` | Everyone | Score the Echo in the image. All arguments are optional; `查分` / `声骸` / `生蚝` also trigger it, and no spaces are needed (e.g. `/评分卡提1c`) |
| `/监听评分 [时长] [角色名] [Cost] [主词条] [权重ID]` | Everyone | Turn on timed auto-scoring: images sent in this conversation within the duration are scored automatically. Omit the duration to use the default 5 minutes; accepts `60`, `30秒`, `5分钟`, `1小时` (5 seconds to 1 hour). The other arguments are optional |
| `/停止监听` | Everyone | Stop the timed auto-scoring of the current conversation early |
| `/清空评分缓存` | Everyone | Clear the context image cache of the current conversation |

For example: send an image with `/评分卡提1c`, or send an image first and then `/声骸 吟霖 4c 导电伤害`.

Example: after `/监听评分 5分钟 卡提 1c`, every Echo screenshot sent in that conversation within 5 minutes is scored automatically with "卡提 1c". Sending `/监听评分` alone uses the default duration (5 minutes, configurable); sending it again replaces the current listener.

Custom weight: append a `cw_xxxxxxxx` weight ID to the command, e.g. `/评分卡提1c cw_xxxxxxxx`.

### LLM mode

After enabling the `score_wuthering_waves_echo` tool in the persona settings, you can ask the LLM in natural language to score the Echo in an image, e.g. "帮我看一下这个声骸" or "看看这个 1c 给大贝姐用怎么样？". Context caching and character aliases work the same way here.

## Configuration

### Basic

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| Xiaowei API Token (`xwtoken`) | string | `""` | When set, the token endpoint is used first (see "How to get xwtoken"); when empty, falls back to the free web endpoint below |
| Fall back to free web endpoint when no token (`web_fallback`) | bool | `true` | When `xwtoken` is empty, the web scoring endpoint is used; a set `xwtoken` always takes priority. The web endpoint is rate-limited per IP per day and stops working for the day once the quota is used up |
| API Endpoint (`endpoint`) | string | `https://scoreecho.loping151.site/score` | Full URL of the scoring API; normally no need to change |
| Free web endpoint (`web_endpoint`) | string | `https://scoreecho.loping151.site/web/score` | Only used when the free web endpoint is on and no token is set; normally no need to change |

### Output

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| Output language (`lang`) | string | `chs` | Output language: chs (简体中文), en (English), cht (繁體中文), jp (日本語), kr (한국어) |
| Score image template pool (`templates`) | list | `["all"]` | One or more of `all`, `ribbon`, `porcelain`, `midnight`, `scoreband`, `legacy_dark`; see the examples under "Misc" for the styles; empty or `all` means pick from all templates |

### Data

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| Enable context image cache (`enable_context_cache`) | bool | `true` | Cache recent images from messages |
| Context cache image limit (`context_cache_size`) | int | `2` | Maximum number of images cached per conversation; only applies when the context cache is enabled |
| Default listen duration (`listen_default_seconds`) | int | `300` | Default listen duration (seconds) when `/监听评分` is sent without a duration; 5 to 3600 |

### Advanced

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| Enable custom character aliases (`enable_alias_mapping`) | bool | `false` | Map the aliases configured below to canonical names before scoring |
| Custom character aliases (`alias_list`) | template_list | `[]` | Repeatable rows, each with a canonical character name and aliases (comma-separated) |
| Raw character alias JSON (`alias_json`) | text | empty | Optional WutheringWavesUID-format JSON (`{"canonical": ["alias", ...]}`), merged with the list above |

> Aliases no longer read an external file; set them directly in the two items above and they are saved with the plugin config.

## Misc

### Score image template options

Available score image template styles for `templates`:

![Score image template styles](docs/score_templates.png)

### Credits

This plugin is a derivative work built on the [Loping151/ScoreEcho](https://github.com/Loping151/ScoreEcho) API and adapted for AstrBot. All image recognition and scoring capabilities come from the original author; this repository (XTsat) maintains the upstream AstrBot adaptation and adds features on top of it.

### FAQ

- If scoring fails, first check that a valid `xwtoken` is configured (see "How to get xwtoken") and that an LLM provider is available. When using the free web endpoint, a "daily quota used up" message means you should set `xwtoken` or try again tomorrow.
