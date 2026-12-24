#!/usr/bin/env bash
# 测试环境。只操作 ragent-py- 开头的容器和服务，全部只监听本机回环地址。
#
#   infra.sh up                 PostgreSQL、Redis
#   infra.sh reset              删掉全部容器和数据
#   infra.sh build              编译 Java 后端
#   infra.sh model [--record]   测试用模型服务；--record 时未命中的请求转发给百炼并存进缓存
#   infra.sh agent [端口]       Python 服务，默认 9091，模型指向测试用模型服务
#   infra.sh ingest [端口]      入库服务，默认 9092
#   infra.sh fakes [端口]       入库测试用的假向量、图片识别和 MinerU，默认 18081
#   infra.sh java [端口] [Python 端口]
#                               Java 后端（含 RustFS），默认 9090，对话转给 9091 的 Python 服务
#   infra.sh seed               灌业务数据、技能、人设、知识库，要求 java 已启动
#   infra.sh snapshot           把种子状态的两个库导出成 tests/fixtures/*.dump
#   infra.sh restore            用快照重建两个库，之后不需要 Java 入库。要在启动 Java 之前做，
#                               快照里是明文密码，Java 启动时才转成哈希
#   infra.sh stop 名字...       停 model / java-端口 / agent-端口 / ingest-端口
#   infra.sh psql ...           在 PostgreSQL 容器里执行 psql
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$ROOT/agent-py/.work"
PREFIX=ragent-py
PG=$PREFIX-pg
PG_PORT=55432
REDIS_PORT=56379
MODEL_PORT=18080
# 和 application.yaml 的本地默认值一致
PG_PASSWORD=postgres
REDIS_PASSWORD=123456
DIMENSION="${RAGENT_EMBEDDING_DIMENSION:-1536}"
JAVA="$(command -v "${JAVA_HOME:+$JAVA_HOME/bin/}java" || true)"

exists() { podman container exists "$1"; }
psql_in() { podman exec -i "$PG" psql -v ON_ERROR_STOP=1 -q -U postgres "$@"; }

# container 名字 podman参数... ：已有就启动，没有就创建
container() {
  local name="$1"; shift
  if exists "$name"; then podman start "$name" >/dev/null; else podman run -d --name "$name" --network host "$@" >/dev/null; fi
}

# wait_for 说明 秒数 命令...
wait_for() {
  local what="$1" limit="$2"; shift 2
  for _ in $(seq "$limit"); do "$@" >/dev/null 2>&1 && { echo "$what 就绪"; return; }; sleep 1; done
  echo "$what 没有就绪"; return 1
}

port_open() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }
http_ok() { curl -s -o /dev/null -m 3 "$1"; }

# service 名字 端口 内存上限 命令... ：用临时 systemd 单元跑，内存超限只会杀掉它自己
service() {
  local name="$1" port="$2" memory="$3" unit="$PREFIX-$1"; shift 3
  systemctl stop "$unit" 2>/dev/null || true
  systemctl reset-failed "$unit" 2>/dev/null || true
  local env=() key
  for key in $(compgen -e | grep -E '^(RAGENT_|SPRING_|AGENT_|AI_|RAG_|MINERU_|BAILIAN_|SERVER_|PYTHON|EMBEDDING_|TZ$|PATH$)'); do
    env+=("--setenv=$key=${!key}")
  done
  systemd-run -q --unit "$unit" --working-directory="$ROOT/agent-py" -p MemoryMax="$memory" "${env[@]}" "$@"
  wait_for "$name" 120 port_open "$port" || { journalctl -u "$unit" -n 60 --no-pager; exit 1; }
}

up() {
  container "$PG" --memory 1g -e PGPORT=$PG_PORT -e POSTGRES_PASSWORD=$PG_PASSWORD -e TZ=Asia/Shanghai \
    docker.io/pgvector/pgvector:pg16 -c listen_addresses=127.0.0.1 -c shared_buffers=128MB -c timezone=Asia/Shanghai
  container $PREFIX-redis --memory 256m docker.io/library/redis:8-alpine \
    redis-server --bind 127.0.0.1 --port $REDIS_PORT --requirepass $REDIS_PASSWORD --save ""
  # 首次初始化时镜像会先起一个只监听 socket 的临时实例，所以要按 TCP 探活
  wait_for PostgreSQL 60 podman exec "$PG" pg_isready -q -h 127.0.0.1 -U postgres
  for db in ragent ragent_bit; do
    [ "$(psql_in -tAc "SELECT 1 FROM pg_database WHERE datname='$db'")" = 1 ] || podman exec "$PG" createdb -U postgres "$db"
  done
  if [ "$(psql_in -d ragent -tAc "SELECT to_regclass('t_user') IS NOT NULL")" != t ]; then
    sed "s/vector(1536)/vector($DIMENSION)/" "$ROOT/resources/database/schema_pg.sql" | psql_in -d ragent >/dev/null
    psql_in -d ragent < "$ROOT/resources/database/init_data_pg.sql" >/dev/null
  fi
}

reset() {
  stop "java-*" "agent-*" "ingest-*" "fakes-*" model
  for c in $(podman ps -aq --filter "name=^$PREFIX-"); do podman rm -f -v "$c" >/dev/null; done
}

stop() { for name in "$@"; do systemctl stop "$PREFIX-$name" 2>/dev/null || true; done; }

build() { (cd "$ROOT" && bash mvnw -q -T 4 -pl bootstrap -am package -DskipTests); }

model() { service model $MODEL_PORT 1G "$ROOT/agent-py/.venv/bin/python" -m tests.support.model_server $MODEL_PORT "$@"; }

java_backend() {
  local port="${1:-9090}"
  mkdir -p "$WORK"
  container $PREFIX-rustfs --memory 512m -e RUSTFS_ACCESS_KEY=rustfsadmin -e RUSTFS_SECRET_KEY=rustfsadmin \
    -e RUSTFS_ADDRESS=127.0.0.1:9000 -e RUSTFS_CONSOLE_ENABLE=false docker.io/rustfs/rustfs:1.0.0-alpha.72
  wait_for RustFS 60 port_open 9000
  # 模型请求全部走测试用模型服务，真实 key 不给 Java
  export SERVER_ADDRESS=127.0.0.1 AI_PROVIDERS_BAILIAN_URL="${JAVA_MODEL_URL:-http://127.0.0.1:$MODEL_PORT}" BAILIAN_API_KEY=stub
  export AGENT_SERVICEURL="http://localhost:${2:-9091}"
  service "java-$port" "$port" 3G "$JAVA" -Xmx1g -Duser.timezone=Asia/Shanghai -jar "$(ls "$ROOT"/bootstrap/target/*.jar | head -1)" --server.port="$port"
}

agent() {
  local port="${1:-9091}"
  export AI_PROVIDERS_BAILIAN_URL="${AGENT_MODEL_URL:-http://127.0.0.1:$MODEL_PORT}"
  service "agent-$port" "$port" 2G "$ROOT/agent-py/.venv/bin/uvicorn" ragent_agent.main:app --host 127.0.0.1 --port "$port"
}

ingest() {
  local port="${1:-9092}"
  export AI_PROVIDERS_BAILIAN_URL="${AGENT_MODEL_URL:-http://127.0.0.1:$MODEL_PORT}"
  service "ingest-$port" "$port" 4G "$ROOT/agent-py/.venv/bin/uvicorn" ragent_ingest.main:app --host 127.0.0.1 --port "$port"
}

fakes() {
  local port="${1:-18081}"
  service "fakes-$port" "$port" 512M "$ROOT/agent-py/.venv/bin/python" -m tests.support.ingest_models "$port"
}

seed() {
  # 种子脚本要用 psql，测试机没装，借容器里的
  mkdir -p "$WORK/bin"
  printf '#!/bin/sh\nexec podman exec -i -e PGHOST -e PGPORT -e PGUSER -e PGPASSWORD %s psql "$@"\n' "$PG" > "$WORK/bin/psql"
  chmod +x "$WORK/bin/psql"
  export PATH="$WORK/bin:$PATH" PGPORT=$PG_PORT REDIS_PORT
  bash "$ROOT/resources/database/seed/ragent-seed.sh" "$@"
}

DUMPS="$ROOT/agent-py/tests/fixtures"

snapshot() {
  local skip=()
  for t in t_agent_conversation t_agent_message t_agent_state t_agent_memory t_agent_memory_cursor \
           t_agent_context_compaction; do skip+=(--exclude-table-data="$t"); done
  podman exec "$PG" pg_dump -U postgres -Fc "${skip[@]}" ragent > "$DUMPS/ragent.dump"
  podman exec "$PG" pg_dump -U postgres -Fc ragent_bit > "$DUMPS/ragent_bit.dump"
}

restore() {
  local db
  for db in ragent ragent_bit; do
    podman exec "$PG" dropdb -U postgres --if-exists --force "$db"
    podman exec "$PG" createdb -U postgres "$db"
    podman exec -i "$PG" pg_restore -U postgres --exit-on-error -d "$db" < "$DUMPS/$db.dump"
  done
  # 订单时间是相对灌数时刻算的，重灌一次对齐到今天；待支付那笔 5 分钟后会被自动取消，直接定成取消后的样子
  seed bit >/dev/null
  psql_in -d ragent_bit -c "UPDATE t_order SET status = '已取消', cancel_time = now() WHERE order_no = '1990000000000000101'"
  # Java 的缓存（意图树、技能、人设）和旧登录态一起清掉
  podman exec $PREFIX-redis redis-cli -p $REDIS_PORT -a $REDIS_PASSWORD --no-auth-warning flushall >/dev/null
}

command="${1:-}"; [ $# -gt 0 ] && shift
case "$command" in
  up | reset | stop | build | model | agent | ingest | fakes | seed | snapshot | restore) "$command" "$@" ;;
  java) java_backend "$@" ;;
  psql) psql_in "$@" ;;
  *) sed -n '4,18p' "$0"; exit 2 ;;
esac
