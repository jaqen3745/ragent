#!/usr/bin/env bash
# 把当前工作区同步到测试机并在那里执行命令。
# 测试机地址和模型 key 在仓库外的 env 文件里，测试机上的东西都放在 /root/ragent-test。
#
#   scripts/remote.sh setup          首次准备：podman、JDK 17、uv
#   scripts/remote.sh sync           只同步代码
#   scripts/remote.sh run 命令...    同步后在测试机的 agent-py 目录执行
#   scripts/remote.sh pull 路径 目标  把测试机 agent-py 下的文件拉回本机
set -euo pipefail

ENV_FILE="${RAGENT_ENV_FILE:-/root/.config/ragent-agent-py/env}"
HOST="$(sed -n 's/^RAGENT_TEST_HOST=//p' "$ENV_FILE")"
[ -n "$HOST" ] || { echo "在 $ENV_FILE 里设置 RAGENT_TEST_HOST"; exit 1; }
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
BASE=/root/ragent-test
SSH="ssh -o BatchMode=yes -o ConnectTimeout=15 -o ControlMaster=auto -o ControlPersist=600 -o ControlPath=/root/.ssh/ragent-%C"

sync() {
  rsync -az --delete -e "$SSH" \
    --exclude=.git --exclude=node_modules --exclude=.venv --exclude=target --exclude=__pycache__ \
    --exclude=.work --exclude=docs/analysis --exclude=.claude --exclude=.output \
    "$ROOT/" "$HOST:$BASE/ragent/"
}

setup() {
  $SSH "$HOST" "install -d -m 700 $BASE $BASE/bin"
  rsync -a -e "$SSH" --chmod=600 "$ENV_FILE" "$HOST:$BASE/env"
  $SSH "$HOST" "BASE=$BASE bash -s" <<'REMOTE'
set -euo pipefail
command -v podman >/dev/null || { apt-get update -q >/dev/null; DEBIAN_FRONTEND=noninteractive apt-get install -yq --no-install-recommends podman >/dev/null; }
if [ ! -x "$BASE/jdk/bin/java" ]; then
  mkdir -p "$BASE/jdk"
  curl -fsSL "https://api.adoptium.net/v3/binary/latest/17/ga/linux/x64/jdk/hotspot/normal/eclipse" | tar xz -C "$BASE/jdk" --strip-components=1
fi
if [ ! -x "$BASE/bin/uv" ]; then
  curl -fsSL https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-unknown-linux-gnu.tar.gz | tar xz -C "$BASE/bin" --strip-components=1
fi
podman --version; "$BASE/jdk/bin/java" -version 2>&1 | head -1; "$BASE/bin/uv" --version
REMOTE
}

run() {
  sync
  local quoted
  printf -v quoted '%q ' "$@"
  $SSH "$HOST" "cd $BASE/ragent/agent-py && set -a && . $BASE/env && . scripts/test.env && set +a \
    && export JAVA_HOME=$BASE/jdk PATH=$BASE/jdk/bin:$BASE/bin:\$PATH UV_CACHE_DIR=$BASE/uv-cache \
    MAVEN_USER_HOME=$BASE/m2 MAVEN_OPTS='-Xmx1g -Dmaven.repo.local=$BASE/m2/repository' && $quoted"
}

case "${1:-}" in
  setup) setup ;;
  sync) sync ;;
  run) shift; run "$@" ;;
  pull) rsync -az -e "$SSH" "$HOST:$BASE/ragent/agent-py/$2" "$3" ;;
  *) sed -n '2,9p' "$0"; exit 2 ;;
esac
