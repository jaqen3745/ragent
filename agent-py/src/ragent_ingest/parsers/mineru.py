"""PDF、Word、PPT 和复杂表格交给 MinerU 云端解析，拿回 Markdown 加图片。"""

import asyncio
import io
import logging
import zipfile
from pathlib import PurePosixPath

import httpx

from ragent_agent.config import MineruSettings
from ragent_agent.errors import ClientError, ServiceError
from ragent_ingest.parsers.blocks import Asset, Parsed
from ragent_ingest.parsers.guard import check_zip
from ragent_ingest.parsers.markdown import PageImages, parse_markdown

log = logging.getLogger(__name__)

NAME = "MinerU"
_DONE = {"done", "success", "succeeded", "completed"}
_FAILED = {"failed", "fail", "error"}
_IMAGE_MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp", "gif": "image/gif",
               "bmp": "image/bmp"}
_DESCRIBE_CONCURRENCY = 3
_TIMEOUT = httpx.Timeout(60, connect=10)


class Mineru:
    def __init__(self, settings: MineruSettings, http: httpx.AsyncClient):
        self._settings = settings
        self._http = http
        # MinerU 对账号有并发限制，超过的在这里排队
        self._slots = asyncio.Semaphore(settings.concurrency_limit)

    async def parse(self, name: str, document_id: str, data: bytes, describe, new_asset) -> Parsed:
        if not self._settings.api_key:
            raise ClientError("没有配置 MINERU_API_KEY，不能解析 PDF、Word、PPT 和复杂表格")
        async with self._slots:
            archive = await self._convert(name, document_id, data)
        markdown, images = await asyncio.to_thread(_unzip, archive)
        return await self._read(markdown, images, describe, new_asset)

    # ---------------------------------------------------------------- 接口
    async def _convert(self, name: str, document_id: str, data: bytes) -> bytes:
        body = {
            "enable_formula": self._settings.enable_formula,
            "enable_table": self._settings.enable_table,
            "language": self._settings.language,
            "files": [{"name": name, "is_ocr": self._settings.ocr, "data_id": document_id}],
        }
        ticket = await self._call("POST", "/file-urls/batch", body)
        try:
            batch, upload_url = ticket["batch_id"], ticket["file_urls"][0]
        except (KeyError, IndexError, TypeError):
            raise ServiceError("MinerU 没有返回上传地址") from None
        # 上传地址是预签名的，多带一个请求头签名就对不上
        await self._send("PUT", upload_url, content=data)
        log.info("文件已交给 MinerU, 文档: %s, 批次: %s", document_id, batch)
        try:
            async with asyncio.timeout(self._settings.timeout_seconds):
                url = await self._wait(batch)
        except TimeoutError:
            raise ServiceError(f"MinerU 解析超过 {self._settings.timeout_seconds} 秒没有完成") from None
        return (await self._send("GET", url)).content

    async def _wait(self, batch: str) -> str:
        while True:
            await asyncio.sleep(self._settings.poll_interval_seconds)
            try:
                data = await self._call("GET", f"/extract-results/batch/{batch}")
            except ServiceError as e:
                # 查询偶尔失败不要紧，任务还在跑
                log.warning("查询 MinerU 进度失败, 稍后再查, 批次: %s, 原因: %s", batch, e.message)
                continue
            result = (data.get("extract_result") or [{}])[0]
            state = str(result.get("state")).lower()
            if state in _DONE and result.get("full_zip_url"):
                return result["full_zip_url"]
            if state in _FAILED:
                raise ServiceError(f"MinerU 解析失败：{result.get('err_msg') or '没有给出原因'}")

    async def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        response = await self._send(
            method, self._settings.api_url + path, json=body, headers={"Authorization": f"Bearer {self._settings.api_key}"}
        )
        try:
            result = response.json()
        except ValueError:
            raise ServiceError("MinerU 返回的不是 JSON") from None
        if result.get("code") != 0:
            raise ServiceError(f"MinerU 报错：{result.get('msg') or result.get('code')}")
        return result.get("data") or {}

    async def _send(self, method: str, url: str, **options) -> httpx.Response:
        try:
            response = await self._http.request(method, url, timeout=_TIMEOUT, **options)
        except httpx.HTTPError as e:
            raise ServiceError(f"连接 MinerU 失败：{type(e).__name__}") from e
        if not response.is_success:
            raise ServiceError(f"MinerU 返回 HTTP {response.status_code}")
        return response

    # ---------------------------------------------------------------- 结果
    async def _read(self, markdown: str, images: dict[str, bytes], describe, new_asset) -> Parsed:
        slots = asyncio.Semaphore(_DESCRIBE_CONCURRENCY)
        urls: dict[str, str] = {}
        descriptions: dict[str, str] = {}
        assets: list[Asset] = []

        async def explain(path: str, data: bytes, mime: str) -> None:
            async with slots:
                try:
                    if text := (await describe(data, mime)).strip():
                        descriptions[path] = text
                except Exception as e:  # noqa: BLE001  一张插图识别失败，不值得让整篇文档失败
                    log.warning("文档里的图片识别失败, 只保留链接, 图片: %s, 原因: %s", path, e or type(e).__name__)

        async with asyncio.TaskGroup() as group:
            for path, data in images.items():
                extension = PurePosixPath(path).suffix[1:].lower()
                mime = _IMAGE_MIME[extension]
                asset, urls[path] = new_asset(data, mime, extension)
                assets.append(asset)
                if describe:
                    group.create_task(explain(path, data, mime))
        failed = len(images) - len(descriptions) if describe else 0
        note = f"{failed} 张图片没有识别出内容" if failed else ""
        blocks = await asyncio.to_thread(parse_markdown, markdown, PageImages(urls, descriptions))
        return Parsed(NAME, blocks, assets, note)


def _unzip(data: bytes) -> tuple[str, dict[str, bytes]]:
    try:
        archive = check_zip(zipfile.ZipFile(io.BytesIO(data)))
        names = [name for name in archive.namelist() if not name.endswith("/")]
        document = next((name for name in names if name.lower().endswith(".md")), None)
        if document is None:
            raise ServiceError("MinerU 的结果里没有 Markdown")
        images = {name: archive.read(name) for name in names if PurePosixPath(name).suffix[1:].lower() in _IMAGE_MIME}
        return archive.read(document).decode("utf-8", errors="replace"), images
    except zipfile.BadZipFile as e:
        raise ServiceError("MinerU 的结果压缩包已损坏") from e
