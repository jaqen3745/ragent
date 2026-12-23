#!/usr/bin/env bash
# 测试用的 PostgreSQL、Redis 和 mcp-server。只操作 ragent-py- 开头的容器和服务。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PG=ragent-py-pg
REDIS=ragent-py-redis
MCP_UNIT=ragent-py-mcp
PG_IMAGE=docker.io/pgvector/pgvector:pg16
REDIS_IMAGE=docker.io/library/redis:8-alpine
PG_PORT=55432
REDIS_PORT=56379
# 只在本机回环地址监听，密码和 application.yaml 的本地默认值一致
PG_PASSWORD=postgres
REDIS_PASSWORD=123456
DIMENSION="${RAGENT_EMBEDDING_DIMENSION:-1536}"
JAVA="${JAVA_HOME:+$JAVA_HOME/bin/}java"

running() { [ "$(podman inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" = true ]; }
exists() { podman container exists "$1"; }
psql_in() { podman exec -i "$PG" psql -v ON_ERROR_STOP=1 -q -U postgres "$@"; }

up() {
  # 走宿主机网络、只监听回环地址，不新增端口转发规则
  if ! exists "$PG"; then
    podman run -d --name "$PG" --network host --memory 1g \
      -e PGPORT=$PG_PORT -e POSTGRES_PASSWORD=$PG_PASSWORD -e TZ=Asia/Shanghai \
      "$PG_IMAGE" -c listen_addresses=127.0.0.1 -c shared_buffers=128MB -c timezone=Asia/Shanghai >/dev/null
  else
    podman start "$PG" >/dev/null
  fi
  if ! exists "$REDIS"; then
    podman run -d --name "$REDIS" --network host --memory 256m "$REDIS_IMAGE" \
      redis-server --bind 127.0.0.1 --port $REDIS_PORT --requirepass $REDIS_PASSWORD --save "" >/dev/null
  else
    podman start "$REDIS" >/dev/null
  fi
  # 首次初始化时镜像会先起一个只监听 socket 的临时实例，所以要按 TCP 探活
  for _ in $(seq 60); do
    podman exec "$PG" pg_isready -q -h 127.0.0.1 -U postgres && break
    sleep 1
  done
  podman exec "$PG" pg_isready -h 127.0.0.1 -U postgres
  for db in ragent ragent_bit; do
    [ "$(psql_in -tAc "SELECT 1 FROM pg_database WHERE datname='$db'")" = 1 ] || podman exec "$PG" createdb -U postgres "$db"
  done
  if [ "$(psql_in -d ragent -tAc "SELECT to_regclass('t_user') IS NOT NULL")" != t ]; then
    sed "s/vector(1536)/vector($DIMENSION)/" "$ROOT/resources/database/schema_pg.sql" | psql_in -d ragent >/dev/null
    psql_in -d ragent < "$ROOT/resources/database/init_data_pg.sql" >/dev/null
  fi
  status
}

down() { for c in "$PG" "$REDIS"; do exists "$c" && podman stop -t 10 "$c" >/dev/null || true; done; }

# 删容器和它自己的匿名卷，数据全部丢弃
reset() { for c in "$PG" "$REDIS"; do exists "$c" && podman rm -f -v "$c" >/dev/null || true; done; }

status() {
  for c in "$PG" "$REDIS"; do
    if running "$c"; then podman stats --no-stream --format '{{.Name}} {{.MemUsage}}' "$c"; else echo "$c 未运行"; fi
  done
}

# Java mcp-server，用临时的 systemd 单元跑，内存超限只会杀掉它自己
mcp_up() {
  local jar="$ROOT/mcp-server/target/mcp-server-0.0.1-SNAPSHOT.jar"
  [ -f "$jar" ] || { echo "缺少 $jar，先执行 $0 mcp-build"; exit 1; }
  systemctl is-active -q $MCP_UNIT && { echo "$MCP_UNIT 已在运行"; return; }
  systemctl reset-failed $MCP_UNIT 2>/dev/null || true
  systemd-run -q --unit $MCP_UNIT -p MemoryMax=480M -p MemorySwapMax=256M \
    "$(command -v "$JAVA")" -Xms64m -Xmx200m -XX:+UseSerialGC -Duser.timezone=Asia/Shanghai -jar "$jar" \
    --ragent.bit.datasource.url="jdbc:postgresql://127.0.0.1:$PG_PORT/ragent_bit?client_encoding=UTF8"
  for _ in $(seq 60); do
    curl -s -o /dev/null http://127.0.0.1:9099/mcp && { echo "$MCP_UNIT 就绪"; return; }
    systemctl is-active -q $MCP_UNIT || break
    sleep 1
  done
  journalctl -u $MCP_UNIT -n 30 --no-pager
  exit 1
}

mcp_down() { systemctl stop $MCP_UNIT 2>/dev/null || true; }

# 直接调用编译和打包目标：绑在 compile 阶段的 spotless 会改写源码，这里不需要它
# proc=full：JDK 23 起默认不跑注解处理器，Lombok 会失效
mcp_build() {
  (cd "$ROOT" && MAVEN_OPTS=-Xmx512m ./mvnw -q -pl mcp-server \
    resources:resources compiler:compile jar:jar spring-boot:repackage -Dmaven.compiler.proc=full)
}

case "${1:-}" in
  up | down | reset | status) "$1" ;;
  mcp-up) mcp_up ;;
  mcp-down) mcp_down ;;
  mcp-build) mcp_build ;;
  psql) shift; psql_in "$@" ;;
  *) echo "用法: $0 up|down|reset|status|psql [参数]|mcp-build|mcp-up|mcp-down"; exit 2 ;;
esac
