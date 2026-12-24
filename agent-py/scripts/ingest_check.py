"""把文件交给入库服务，看每一步的结果。用来在真实模型、真实 MinerU 上看效果，不写库。

    python scripts/ingest_check.py [--url http://127.0.0.1:9092] [--fidelity] 文件...
"""

import argparse
import asyncio
import json
import mimetypes
from pathlib import Path

import httpx

from ragent_agent.config import load_settings


async def ingest(client: httpx.AsyncClient, path: Path, profile: str, settings) -> str:
    mime = "text/markdown" if path.suffix == ".md" else mimetypes.guess_type(path.name)[0] or "text/plain"
    request = {
        "documentId": "check", "fileName": path.name, "mimeType": mime, "assetBaseUrl": "http://assets/", "parseProfile": profile,
        "budget": {"maxChars": 1024, "overlapChars": 128, "rowsPerChunk": 50, "toleranceFactor": 3},
        "vector": {"model": settings.ai.embedding.default_model, "dimension": int(settings.get("rag.default.dimension"))},
    }
    out = [f"== {path.name} ({mime})"]
    async with client.stream("POST", "/ingest/v1/documents", data={"request": json.dumps(request)},
                             files={"file": ("file", path.read_bytes())}) as response:
        async for text in response.aiter_lines():
            line = json.loads(text)
            match line.get("type"):
                case "step":
                    out.append(f"  {line['name']} {line['status']} {line['durationMs']}ms {line['message']}")
                case "chunk":
                    out.append(f"  [{line['index']}] {len(line['content'])} 字 {line['content'][:80]!r}")
                case "asset":
                    out.append(f"  图片 {line['key']} {len(line['data']) * 3 // 4} 字节")
                case "ping":
                    pass
                case _:
                    out.append(f"  {line}")
    return "\n".join(out)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://127.0.0.1:9092")
    parser.add_argument("--fidelity", action="store_true", help="Excel 走 MinerU")
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args()
    settings = load_settings()
    headers = {"Authorization": f"Bearer {settings.ingestion.service_token}"}
    async with httpx.AsyncClient(base_url=args.url, headers=headers, timeout=60) as client:
        profile = "fidelity" if args.fidelity else "fast"
        for result in await asyncio.gather(*(ingest(client, path, profile, settings) for path in args.files)):
            print(result)


if __name__ == "__main__":
    asyncio.run(main())
