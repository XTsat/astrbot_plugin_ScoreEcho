import asyncio
import base64
import json
import math
import re
import time
import weakref
from collections.abc import AsyncGenerator, Mapping
from io import BytesIO

import httpx
from PIL import Image

import astrbot.api.message_components as Comp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageEventResult, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star, register

PLUGIN_NAME = "astrbot_plugin_ScoreEcho"
WEIGHT_ID_RE = re.compile(r"[cC][wW]_[0-9a-zA-Z]{8}")
MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_IMAGE_PIXELS = 3840 * 2160
MAX_DOWNLOAD_BYTES = 16 * 1024 * 1024
IMAGE_FETCH_CONCURRENCY = 4
API_TIMEOUT_SECONDS = 60.0
LISTEN_MIN_SECONDS = 5
LISTEN_MAX_SECONDS = 3600


def _split_weight_id(text: str) -> tuple[str, str | None]:
    """从指令文本中拆出自定义权重 ID（cw_xxxxxxxx），返回清理后的文本与 ID。"""
    match = WEIGHT_ID_RE.search(text)
    if not match:
        return text, None
    weight_id = match.group(0).lower()
    return re.sub(r"\s+", " ", WEIGHT_ID_RE.sub(" ", text)).strip(), weight_id


def _parse_duration_seconds(token: str) -> int | None:
    """解析监听时长参数（如 60、30秒、5分钟、1小时），不带单位按秒计；格式不合法返回 None。"""
    match = re.fullmatch(
        r"(\d+)\s*(秒钟|秒|sec|s|分钟|分|min|m|小时|时|h)?",
        token.strip(),
        re.IGNORECASE,
    )
    if not match:
        return None
    value = int(match.group(1))
    unit = (match.group(2) or "s").lower()
    if unit in ("分钟", "分", "min", "m"):
        return value * 60
    if unit in ("小时", "时", "h"):
        return value * 3600
    return value


def _format_duration_text(seconds: int) -> str:
    """把秒数转成「1 小时 30 分钟」这类用户可读的时长。"""
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    parts: list[str] = []
    if hours:
        parts.append(f"{hours} 小时")
    if minutes:
        parts.append(f"{minutes} 分钟")
    if secs or not parts:
        parts.append(f"{secs} 秒")
    return " ".join(parts)


async def get_image_from_direct_event(event: AstrMessageEvent) -> list[Comp.Image]:
    """从当前事件中提取所有图片组件，这是最高优先级的图片来源。"""
    images = []
    try:
        # 尝试直接访问 event.message_obj.message
        for component in event.message_obj.message:
            if isinstance(component, Comp.Image):
                images.append(component)
            elif isinstance(component, Comp.Reply):
                replied_chain = getattr(component, "chain", None)
                if replied_chain:
                    for reply_comp in replied_chain:
                        if isinstance(reply_comp, Comp.Image):
                            images.append(reply_comp)
    except AttributeError:
        # 事件对象没有 message_obj.message 结构时，视为没有直接图片
        pass

    unique_images = []
    seen = set()
    for img in images:
        identifier = img.url or img.file
        if identifier and identifier not in seen:
            unique_images.append(img)
            seen.add(identifier)
        elif not identifier:
            unique_images.append(img)
    return unique_images


@register(
    PLUGIN_NAME,
    "XTsat",
    "通过小维 API 提供快速的鸣潮声骸评分，支持图文、引用、LLM 工具调用。",
    "4.2.0",
    "https://github.com/XTsat/astrbot_plugin_ScoreEcho",
)
class ScoreEchoPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig) -> None:
        super().__init__(context)
        self.config = config
        self.http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(API_TIMEOUT_SECONDS, connect=10.0),
            limits=httpx.Limits(max_keepalive_connections=10, keepalive_expiry=30.0),
            trust_env=False,
        )
        self._image_client = httpx.AsyncClient(
            timeout=httpx.Timeout(20.0, connect=10.0),
            follow_redirects=True,
            limits=httpx.Limits(max_connections=10, keepalive_expiry=30.0),
            trust_env=False,
        )
        self._image_fetch_semaphore = asyncio.Semaphore(IMAGE_FETCH_CONCURRENCY)

        # --- 从配置初始化缓存和别名设置 ---
        self.enable_context_cache = bool(self._get_conf("data", "enable_context_cache", True))
        self.context_cache_size = int(self._get_conf("data", "context_cache_size", 2))
        self.enable_alias_mapping = bool(self._get_conf("advanced", "enable_alias_mapping", False))
        self.alias_map: dict[str, str] = {}

        self.submission_window_seconds = 60
        self.context_image_cache: dict[str, tuple[list[Comp.Image], float]] = {}
        self.listen_windows: dict[str, tuple[float, str, str | None]] = {}
        self._listen_score_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )

        logger.info(f"[{PLUGIN_NAME}] 鸣潮声骸评分插件加载成功")
        logger.info(
            f"[{PLUGIN_NAME}] 上下文图片缓存: {'已开启' if self.enable_context_cache else '已关闭'}, 缓存数量: {self.context_cache_size}"
        )
        logger.info(
            f"[{PLUGIN_NAME}] 角色别名映射: {'已开启' if self.enable_alias_mapping else '已关闭'}"
        )

        # --- 从配置构建别名映射，不再依赖外部别名文件 ---
        if self.enable_alias_mapping:
            self.alias_map = self._build_alias_map()
            if self.alias_map:
                logger.info(
                    f"[{PLUGIN_NAME}] 已加载角色别名，共构建 {len(self.alias_map)} 条别名映射。"
                )
            else:
                logger.warning(f"[{PLUGIN_NAME}] 已启用角色别名映射，但未配置任何别名。")

    def _get_conf(self, group: str, key: str, default: object = None) -> object:
        """读取分组后的配置，并兼容旧版扁平配置。"""
        section = self.config.get(group)
        if isinstance(section, Mapping) and key in section:
            return section.get(key, default)
        return self.config.get(key, default)

    def _build_alias_map(self) -> dict[str, str]:
        """从 alias_json（原始 JSON）与 alias_list（多条 角色/别名）构建别名映射。"""
        alias_map: dict[str, str] = {}

        def add(canonical: object, alias: object) -> None:
            name = str(canonical or "").strip()
            text = str(alias or "").strip().lower()
            if not name or not text:
                return
            if name.lower() != text:
                alias_map[text] = name

        raw_json = self._get_conf("advanced", "alias_json", "")
        if isinstance(raw_json, str) and raw_json.strip():
            try:
                data = json.loads(raw_json)
            except json.JSONDecodeError as e:
                logger.error(f"[{PLUGIN_NAME}] 角色别名 JSON 格式错误: {e}")
                data = None
            if isinstance(data, Mapping):
                for canonical, aliases in data.items():
                    if isinstance(aliases, str):
                        add(canonical, aliases)
                    elif isinstance(aliases, (list, tuple)):
                        for alias in aliases:
                            add(canonical, alias)

        rows = self._get_conf("advanced", "alias_list", [])
        if isinstance(rows, Mapping):
            rows = list(rows.values())
        if isinstance(rows, (list, tuple)):
            for row in rows:
                if not isinstance(row, Mapping):
                    continue
                role = row.get("role", "")
                aliases = row.get("aliases", "")
                alias_items = (
                    aliases
                    if isinstance(aliases, (list, tuple))
                    else [p.strip() for p in str(aliases).split(",")]
                )
                for alias in alias_items:
                    add(role, alias)
        return alias_map

    @filter.event_message_type(filter.EventMessageType.ALL, priority=-1)
    async def on_any_message_for_image_cache(self, event: AstrMessageEvent) -> None:
        """缓存消息中的图片，并为处于自动评分监听窗口的会话自动评分。"""
        self._prune_expired_listen_windows()
        images_in_message = [
            comp for comp in event.message_obj.message if isinstance(comp, Comp.Image)
        ]
        if not images_in_message:
            return

        if self.enable_context_cache:
            self._cache_context_images(event.unified_msg_origin, images_in_message)

        await self._auto_score_listened_images(event, images_in_message)

    def _cache_context_images(self, umo: str, images: list[Comp.Image]) -> None:
        """把图片写入会话的上下文缓存，超出提交窗口的旧图片会被丢弃。"""
        now = time.time()
        cached_images, last_update_time = self.context_image_cache.get(umo, ([], 0))
        if now - last_update_time > self.submission_window_seconds:
            cached_images = []
        cached_images.extend(images)
        if self.context_cache_size > 0:
            cached_images = cached_images[-self.context_cache_size :]
        else:
            cached_images = []

        self.context_image_cache[umo] = (cached_images, now)
        if cached_images:
            logger.info(
                f"[{PLUGIN_NAME}] 已更新会话 {umo} 的上下文缓存，当前共 {len(cached_images)} 张图片。"
            )

    def _prune_expired_listen_windows(self) -> None:
        """清理已到期的自动评分监听窗口，避免过期记录长期留在内存中。"""
        now = time.monotonic()
        expired = [
            umo
            for umo, (expires_at, _, _) in self.listen_windows.items()
            if now >= expires_at
        ]
        for umo in expired:
            self.listen_windows.pop(umo, None)
            logger.info(f"[{PLUGIN_NAME}] 会话 {umo} 的自动评分监听已到期。")

    async def _auto_score_listened_images(
        self, event: AstrMessageEvent, images: list[Comp.Image]
    ) -> None:
        """会话处于监听窗口时自动评分消息里的图片，并阻止消息继续交给 LLM。"""
        umo = event.unified_msg_origin
        window = self.listen_windows.get(umo)
        if not window:
            return
        if time.monotonic() >= window[0]:
            self.listen_windows.pop(umo, None)
            logger.info(f"[{PLUGIN_NAME}] 会话 {umo} 的自动评分监听已到期。")
            return
        # 消息本身带评分指令时交给指令入口处理，避免同一张图评分两次
        if re.match(r"^(评分|查分|声骸|生蚝)", event.message_str.strip(), re.IGNORECASE):
            return

        # 同一会话的图片逐张依次评分，避免连续发图时同时请求评分接口
        lock = self._listen_score_locks.get(umo)
        if lock is None:
            lock = asyncio.Lock()
            self._listen_score_locks[umo] = lock
        async with lock:
            # 排队等待期间监听可能已到期或被手动停止，需要重新确认
            window = self.listen_windows.get(umo)
            if not window:
                return
            expires_at, command_str, weight_id = window
            if time.monotonic() >= expires_at:
                self.listen_windows.pop(umo, None)
                logger.info(f"[{PLUGIN_NAME}] 会话 {umo} 的自动评分监听已到期。")
                return
            logger.info(
                f"[{PLUGIN_NAME}] 会话 {umo} 处于自动评分监听中，开始为该消息的 {len(images)} 张图片评分。"
            )
            if umo in self.context_image_cache:
                del self.context_image_cache[umo]
            result = await self._perform_scoring(command_str, images, weight_id)
            if result["success"]:
                await event.send(
                    event.chain_result(
                        [Comp.Image(file=f"base64://{result['image_base64']}")]
                    )
                )
            else:
                await event.send(event.plain_result(f"评分失败了：\n{result['error']}"))
            event.stop_event()

    async def _get_images_from_context(
        self, event: AstrMessageEvent
    ) -> list[Comp.Image]:
        images = await get_image_from_direct_event(event)
        if images:
            logger.info(f"[{PLUGIN_NAME}] 图片获取：从直接消息/引用中找到 {len(images)} 张图片。")
            return images

        if not images and self.enable_context_cache:
            umo = event.unified_msg_origin
            cached_data = self.context_image_cache.get(umo)
            if cached_data:
                cached_images, cached_at = cached_data
                if time.time() - cached_at > self.submission_window_seconds:
                    self.context_image_cache.pop(umo, None)
                    logger.info(
                        f"[{PLUGIN_NAME}] 会话 {umo} 的上下文图片缓存已过期，已丢弃。"
                    )
                else:
                    images = cached_images
                    logger.info(
                        f"[{PLUGIN_NAME}] 图片获取：从上下文缓存为会话 {umo} 找到了 {len(images)} 张图片。"
                    )

        return images

    @staticmethod
    def _process_image(image_bytes: bytes) -> bytes:
        """转换 RGB 并压缩；由调用方放进线程池执行，不阻塞事件循环。"""
        with Image.open(BytesIO(image_bytes)) as img:
            source_format = img.format
            if img.mode != "RGB":
                img = img.convert("RGB")
            scale = min(1.0, math.sqrt(MAX_IMAGE_PIXELS / (img.width * img.height)))
            quality = 85
            while True:
                resized = img
                if scale < 1.0:
                    size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
                    resized = img.resize(size, Image.Resampling.LANCZOS)
                output_buffer = BytesIO()
                # JPEG 源不缩放时直接重编码为 JPEG，省掉 WebP 的高耗时编码
                if source_format == "JPEG" and scale >= 1.0:
                    resized.save(output_buffer, format="JPEG", quality=quality, optimize=False)
                else:
                    # method=0 是最快编码档
                    resized.save(output_buffer, format="WEBP", quality=quality, method=0)
                size_bytes = output_buffer.tell()
                if size_bytes <= MAX_IMAGE_BYTES:
                    return output_buffer.getvalue()
                # 超限时按比例缩小分辨率重试，而不是无限降低质量
                scale *= 0.85
                quality = max(70, quality - 5)

    @staticmethod
    def _encode_processed_image(image_bytes: bytes) -> str:
        """把压缩后的字节做 base64 编码；纯 CPU 工作，随压缩一起进线程池。"""
        return base64.b64encode(image_bytes).decode("utf-8")

    async def _fetch_image_bytes(self, image_url: str) -> bytes:
        """直接下载图片，失败时抛出异常交给上层兜底。"""
        async with self._image_fetch_semaphore:
            async with self._image_client.stream("GET", image_url) as response:
                response.raise_for_status()
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_DOWNLOAD_BYTES:
                        raise ValueError(f"图片超过最大下载大小 {MAX_DOWNLOAD_BYTES} 字节")
                    chunks.append(chunk)
        return b"".join(chunks)

    async def _prepare_image_base64(self, image: Comp.Image) -> str | None:
        """把一张图片变成 API 需要的 base64；优先直连下载，失败回退 AstrBot 解码。"""
        image_url = image.url or ""
        image_bytes: bytes | None = None
        if image_url.startswith(("http://", "https://")):
            try:
                image_bytes = await self._fetch_image_bytes(image_url)
            except Exception as e:
                logger.warning(
                    f"[{PLUGIN_NAME}] 直连下载图片失败，回退消息组件解码: {e}"
                )
                image_bytes = None

        if image_bytes is None:
            image_b64_str = await image.convert_to_base64()
            if not image_b64_str:
                return None
            if image_b64_str.startswith("data:"):
                image_b64_str = image_b64_str.split(",", 1)[-1]
            elif image_b64_str.startswith("base64://"):
                image_b64_str = image_b64_str.removeprefix("base64://")
            image_bytes = base64.b64decode(image_b64_str)

        if not image_bytes:
            return None
        compressed = await asyncio.to_thread(self._process_image, image_bytes)
        return await asyncio.to_thread(self._encode_processed_image, compressed)

    def _get_score_templates(self) -> list[str] | None:
        """获取评分图模板池配置；为空或包含 all 时返回 None（按全部模板随机）。"""
        raw_templates = self._get_conf("output", "templates", []) or []
        if isinstance(raw_templates, str):
            raw_templates = [raw_templates]
        if not isinstance(raw_templates, (list, tuple)):
            return None

        templates = [str(name).strip() for name in raw_templates if str(name).strip()]
        if not templates or any(name.lower() == "all" for name in templates):
            return None
        return templates

    async def _perform_scoring(
        self,
        command_str: str,
        images: list[Comp.Image],
        weight_id: str | None = None,
    ) -> dict[str, object]:
        started = time.perf_counter()
        try:
            results = await asyncio.gather(
                *(self._prepare_image_base64(img) for img in images),
                return_exceptions=True,
            )
            images_b64: list[str] = []
            for result in results:
                if isinstance(result, str) and result:
                    images_b64.append(result)
                elif isinstance(result, Exception):
                    logger.warning(f"[{PLUGIN_NAME}] 部分图片处理失败，已跳过: {result}")
            if not images_b64:
                return {"success": False, "error": "未能成功获取任何有效图片。"}

        except Exception as e:
            logger.error(f"[{PLUGIN_NAME}] 图片处理失败: {e}")
            return {"success": False, "error": f"图片处理失败: {e}"}

        if not images_b64:
            return {"success": False, "error": "图片处理后为空，无法评分。"}

        api_token = str(self._get_conf("basic", "xwtoken", "") or "").strip()
        has_token = bool(api_token) and api_token != "your_token_here"
        use_web_fallback = bool(self._get_conf("basic", "web_fallback", True))

        # 没有有效 token 时：开启回退才走网页免费接口，否则明确报错
        if not has_token and not use_web_fallback:
            return {
                "success": False,
                "error": "未配置有效的 xwtoken。请在插件配置中填写有效的 Token，或开启「无 Token 时回退网页免费接口」。",
            }

        if has_token:
            api_endpoint = str(
                self._get_conf("basic", "endpoint", "https://scoreecho.loping151.site/score")
                or "https://scoreecho.loping151.site/score"
            )
            headers = {
                "Authorization": f"Bearer {api_token}",
                "Content-Type": "application/json",
            }
        else:
            api_endpoint = str(
                self._get_conf("basic", "web_endpoint", "https://scoreecho.loping151.site/web/score")
                or "https://scoreecho.loping151.site/web/score"
            )
            headers = {
                "Content-Type": "application/json",
                "X-Web-Request": "true",
            }

        payload = {"command_str": command_str, "images_base64": images_b64}
        templates = self._get_score_templates()
        if templates:
            payload["templates"] = templates
        if weight_id:
            payload["weight_id"] = weight_id
        lang = str(self._get_conf("output", "lang", "") or "").strip()
        if lang:
            payload["lang"] = lang

        if not has_token:
            payload["user_data"] = None

        try:
            prepared_ms = round((time.perf_counter() - started) * 1000)
            t_api = time.perf_counter()
            response = await self.http_client.post(
                api_endpoint, headers=headers, json=payload
            )
            response.raise_for_status()
            data = response.json()
            api_ms = round((time.perf_counter() - t_api) * 1000)
            if data.get("result_image_base64"):
                logger.info(
                    f"[{PLUGIN_NAME}] 评分请求完成：图片 {len(images_b64)} 张，预处理 {prepared_ms}ms，API {api_ms}ms。"
                )
                return {"success": True, "image_base64": data["result_image_base64"]}
            else:
                message = str(data.get("message") or "")
                return {
                    "success": False,
                    "error": message or "API未能生成图片。",
                }
        except httpx.HTTPStatusError as e:
            status_code = e.response.status_code
            detail = self._extract_error_detail(e.response)
            if status_code == 429 and not has_token:
                # 网页接口的 429 detail 在响应体 detail 字段，不是 message
                logger.warning(f"[{PLUGIN_NAME}] 网页免费接口达到每日次数上限（429）")
                return {
                    "success": False,
                    "error": detail
                    or "网页免费接口请求过于频繁或今日次数已用完，请稍后再试或填写 xwtoken。",
                }
            if status_code in (401, 403):
                logger.error(
                    f"[{PLUGIN_NAME}] 评分 API 鉴权失败（{status_code}）: {e}"
                )
                message = "xwtoken 无效或没有访问权限，请检查插件配置中的 Token 后重试。"
                return {
                    "success": False,
                    "error": f"{message}（{detail}）" if detail else message,
                }
            if status_code == 429:
                logger.warning(f"[{PLUGIN_NAME}] 评分 API 请求过于频繁（429）: {e}")
                return {
                    "success": False,
                    "error": detail or "评分接口请求过于频繁或额度已用完，请稍后再试。",
                }
            if status_code >= 500:
                logger.error(f"[{PLUGIN_NAME}] 评分 API 服务异常（{status_code}）: {e}")
                return {
                    "success": False,
                    "error": f"评分服务暂时不可用（HTTP {status_code}），请稍后再试。",
                }
            logger.error(
                f"[{PLUGIN_NAME}] 评分 API 返回错误状态码 {status_code}: {e}"
            )
            return {
                "success": False,
                "error": detail or f"评分请求失败（HTTP {status_code}），请稍后再试。",
            }
        except httpx.TimeoutException as e:
            logger.error(f"[{PLUGIN_NAME}] 评分 API 请求超时: {e}")
            return {"success": False, "error": "评分请求超时，请稍后再试。"}
        except httpx.RequestError as e:
            logger.error(f"[{PLUGIN_NAME}] 评分 API 网络请求失败: {e}")
            return {"success": False, "error": "无法连接评分接口，请检查网络后重试。"}
        except Exception as e:
            logger.error(f"[{PLUGIN_NAME}] 评分 API 请求或处理失败: {e}")
            return {"success": False, "error": f"API请求或处理时发生错误: {e}"}

    @staticmethod
    def _extract_error_detail(response: httpx.Response) -> str:
        """从错误的接口响应里取出可读的 detail/message 文本，取不到时返回空串。"""
        try:
            data = response.json()
        except Exception as exc:
            logger.error(f"[{PLUGIN_NAME}] 解析评分接口错误响应失败: {exc}")
            return ""
        if isinstance(data, Mapping):
            for key in ("detail", "message", "error"):
                value = data.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        return ""

    @filter.command("清空评分缓存")
    async def clear_score_cache_command(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        umo = event.unified_msg_origin
        if umo in self.context_image_cache:
            del self.context_image_cache[umo]
            yield event.plain_result("当前会话的声骸评分图片缓存已清空！")
        else:
            yield event.plain_result("当前会话没有需要清空的缓存哦~")

    @filter.command("监听评分")
    async def cmd_listen_score(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """开启限时自动评分：窗口内本会话发出的图片都会自动评分，不带时长按配置的默认时长。"""
        umo = event.unified_msg_origin
        text = event.message_str.strip()
        if text.startswith("监听评分"):
            text = text[len("监听评分") :].strip()

        default_seconds = self._get_listen_default_seconds()
        duration_token, _, rest = text.partition(" ")
        if duration_token:
            seconds = _parse_duration_seconds(duration_token)
            if seconds is None:
                # 首段带数字说明是写错的时长，直接报错；否则当成省略时长的评分参数
                if any(ch.isdigit() for ch in duration_token):
                    yield event.plain_result(
                        f"❌ 监听时长格式不对，例如 /监听评分 5分钟 或 /监听评分 60秒；不带时长按默认 {_format_duration_text(default_seconds)}监听。"
                    )
                    return
                rest = text
                seconds = default_seconds
        else:
            seconds = default_seconds
        if seconds < LISTEN_MIN_SECONDS or seconds > LISTEN_MAX_SECONDS:
            yield event.plain_result(
                f"❌ 监听时长需在 {LISTEN_MIN_SECONDS} 秒到 {_format_duration_text(LISTEN_MAX_SECONDS)}之间。"
            )
            return

        role, cost, main_stat, weight_id = self._parse_score_args(rest.strip())
        resolved_role = self._resolve_role_alias(role)
        command_str = " ".join(p for p in [resolved_role, cost, main_stat] if p)
        self.listen_windows[umo] = (
            time.monotonic() + seconds,
            command_str,
            weight_id,
        )
        logger.info(
            f"[{PLUGIN_NAME}] 会话 {umo} 开启自动评分监听：{seconds} 秒，参数 '{command_str}'，权重 {weight_id or '默认'}。"
        )

        lines = [
            f"✅ 已开启自动评分监听：接下来 {_format_duration_text(seconds)}内，本会话发送的图片都会自动评分。"
        ]
        if command_str:
            lines.append(f"评分参数：{command_str}")
        if weight_id:
            lines.append(f"权重：{weight_id}")
        lines.append("发送 /停止监听 可提前结束。")
        yield event.plain_result("\n".join(lines))

    @filter.command("停止监听")
    async def cmd_stop_listen(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        umo = event.unified_msg_origin
        if self.listen_windows.pop(umo, None):
            logger.info(f"[{PLUGIN_NAME}] 会话 {umo} 已手动停止自动评分监听。")
            yield event.plain_result("🛑 已停止自动评分监听。")
        else:
            yield event.plain_result("当前没有在监听自动评分。")

    def _get_listen_default_seconds(self) -> int:
        """读取默认监听时长（秒）；配置无效时回落 5 分钟，并夹在允许时长范围内。"""
        raw = self._get_conf("data", "listen_default_seconds", 300)
        try:
            seconds = int(raw)
        except (TypeError, ValueError):
            logger.warning(
                f"[{PLUGIN_NAME}] 默认监听时长配置无效（{raw!r}），按 300 秒处理。"
            )
            return 300
        clamped = max(LISTEN_MIN_SECONDS, min(LISTEN_MAX_SECONDS, seconds))
        if clamped != seconds:
            logger.warning(
                f"[{PLUGIN_NAME}] 默认监听时长 {seconds} 秒超出 {LISTEN_MIN_SECONDS}~{LISTEN_MAX_SECONDS} 秒范围，按 {clamped} 秒处理。"
            )
        return clamped

    # --- 辅助函数，用于解析角色别名 ---
    def _resolve_role_alias(self, role_input: str | None) -> str | None:
        """根据加载的别名表解析角色名"""
        if not self.enable_alias_mapping or not role_input:
            return role_input  # 如果功能关闭或输入为空，直接返回原值

        # 使用.get()方法，如果找不到别名，则返回原输入值
        resolved_name = self.alias_map.get(role_input.lower(), role_input)
        if resolved_name != role_input:
            logger.info(f"[{PLUGIN_NAME}] 角色别名解析: '{role_input}' -> '{resolved_name}'")
        return resolved_name

    # --- 辅助函数，用于解析评分参数 ---
    def _parse_score_args(
        self, text: str
    ) -> tuple[str | None, str | None, str | None, str | None]:
        """解析评分参数文本，返回（角色名、COST、主词条、自定义权重 ID）。"""
        remainder, weight_id = _split_weight_id(text)
        cost = None
        cost_match = re.search(r"([134]c|c[134])", remainder, re.IGNORECASE)
        if cost_match:
            cost = cost_match.group(1)
            remainder = remainder.replace(cost, "").strip()

        role = None
        main_stat = None
        if remainder:
            parts = remainder.split(maxsplit=1)
            role = parts[0]
            if len(parts) > 1:
                main_stat = parts[1]
        return role, cost, main_stat, weight_id

    # --- LLM 钩子 (实现无空格指令解析) ---
    @filter.on_llm_request(priority=1919810)  # 设置一个高优先级，确保拦截 hook
    async def on_llm_request_handler(
        self, event: AstrMessageEvent, req: ProviderRequest
    ) -> None:
        """
        监听 LLM 请求，拦截评分命令（如 /评分千咲, @bot 声骸4c 等）。
        如果匹配到命令，则停止 LLM 请求并自行处理评分。
        """
        text = event.message_str.strip()

        # 正则匹配
        pattern = r"^(评分|查分|声骸|生蚝)\s*(.*)$"
        match = re.match(pattern, text, re.IGNORECASE)

        if not match:
            return  # 未匹配到评分命令，放行给 LLM 处理

        # 匹配成功，拦截事件，阻止 LLM 生成
        event.stop_event()

        args_str = match.group(2)
        role, cost, main_stat, weight_id = self._parse_score_args(args_str)

        # 3. 获取图片
        images = await self._get_images_from_context(event)
        if not images:
            await event.send(
                event.plain_result(
                    "请在发送命令的同时附带声骸截图，或回复包含截图的消息。"
                )
            )
            return

        # 4. 别名解析
        resolved_role = self._resolve_role_alias(role)

        # 5. 组合 API 请求字符串
        cmd_parts = [p for p in [resolved_role, cost, main_stat] if p]
        command_str = " ".join(cmd_parts)

        # 6. 清理缓存
        umo = event.unified_msg_origin
        if umo in self.context_image_cache:
            del self.context_image_cache[umo]
            logger.info(f"[{PLUGIN_NAME}] 指令任务开始，已清除会话 {umo} 的上下文缓存。")

        # 7. 执行评分
        result = await self._perform_scoring(command_str, images, weight_id)

        if result["success"]:
            await event.send(
                event.chain_result(
                    [Comp.Image(file=f"base64://{result['image_base64']}")]
                )
            )
        else:
            await event.send(event.plain_result(f"评分失败了：\n{result['error']}"))

    # --- LLM 工具层 ---
    @filter.llm_tool(name="score_wuthering_waves_echo")
    async def score_wuthering_waves_echo(
        self,
        event: AstrMessageEvent,
        role: str | None = None,
        cost: str | None = None,
        main_stat: str | None = None,
        weight_id: str | None = None,
    ) -> str:
        """
        鸣潮角色声骸评分工具，可以对声骸截图进行评分。
        Args:
            role (str): 角色名。如果用户没有指定，则忽略。
            cost (str): 声骸的COST值，例如'4c', 非必需。
            main_stat (str): 声骸的主词条，例如'暴击'或'攻击'，非必需。
            weight_id (str): 自定义权重 ID，例如'cw_12345678'，非必需。
        """
        logger.info(
            f"[{PLUGIN_NAME}] LLM tool 'score_wuthering_waves_echo' called with: role={role}, cost={cost}, main_stat={main_stat}"
        )

        images = await self._get_images_from_context(event)

        if not images:
            return "评分失败，我没有在用户的消息或上下文中找到任何图片。请提醒用户需要发送一张声骸截图。"

        umo = event.unified_msg_origin
        if umo in self.context_image_cache:
            del self.context_image_cache[umo]
            logger.info(f"[{PLUGIN_NAME}] LLM任务开始，已清除会话 {umo} 的上下文缓存。")

        # --- 解析角色别名 ---
        resolved_role = self._resolve_role_alias(role)

        parts = [p for p in [resolved_role, cost, main_stat] if p]
        command_str = " ".join(parts)
        result = await self._perform_scoring(command_str, images, weight_id)

        role_label = f"{resolved_role}的声骸" if resolved_role else "声骸"
        if result["success"]:
            await event.send(
                event.chain_result(
                    [Comp.Image(file=f"base64://{result['image_base64']}")]
                )
            )
            return f"{role_label}评分成功"
        else:
            return f"{role_label}评分失败了，请将以下原因告知用户：{result['error']}"

    async def terminate(self) -> None:
        await self.http_client.aclose()
        await self._image_client.aclose()
        logger.info(f"[{PLUGIN_NAME}] 鸣潮声骸评分插件已关闭")
