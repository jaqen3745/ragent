# 构建上下文是仓库根目录：docker build -f agent-py/Dockerfile .
ARG PYTHON_IMAGE=docker.io/library/python:3.12-slim
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.9
FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY agent-py/pyproject.toml agent-py/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY agent-py/README.md ./
COPY agent-py/src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM ${PYTHON_IMAGE}
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
# 和 Java 用同一份配置，靠环境变量覆盖
COPY bootstrap/src/main/resources/application.yaml /app/application.yaml
ENV PATH=/app/.venv/bin:$PATH RAGENT_CONFIG=/app/application.yaml TZ=Asia/Shanghai
# SVG 里的中文要有字体才画得出来
RUN apt-get update && apt-get install -y --no-install-recommends fonts-wqy-microhei && rm -rf /var/lib/apt/lists/* \
  && useradd --system app
USER app
EXPOSE 9091
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9091/healthz', timeout=4)"
# 停机时给在途对话 30 秒，到点断开连接；断开会触发取消，已输出的内容照常落库。
# 单进程就够：全程异步。要扩容就多起几个容器，互斥和停止都走 Redis
CMD ["uvicorn", "ragent_agent.main:app", "--host", "0.0.0.0", "--port", "9091", "--timeout-graceful-shutdown", "30"]

# 入库服务用同一个镜像，换启动命令和探活端口：
#   docker run --health-cmd "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:9092/healthz', timeout=4)\"" \
#     ... uvicorn ragent_ingest.main:app --host 0.0.0.0 --port 9092 --timeout-graceful-shutdown 10
# 解析大文件吃内存，建议给 4GB。停机时没做完的文档由 Java 重试
