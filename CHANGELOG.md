# Changelog

## [Unreleased]

### 新增
- 自定义权重：在指令或 LLM 工具中带上 `cw_xxxxxxxx` 权重 ID 即可按该权重评分
- 输出语言：可在插件配置中选择评分图的输出语言（`lang`）

### 修复
- 修复上下文图片缓存数量（`context_cache_size`）未配置时的默认值与配置页不一致的问题
