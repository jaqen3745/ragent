"""Ragent Agent 对话链路。"""

import os

# 服务里不要框架的启动横幅，也不要它启动时联网查新版本
os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")
