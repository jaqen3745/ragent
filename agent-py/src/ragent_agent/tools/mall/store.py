"""演示商城的数据库：建库建表、连接、超时订单释放。"""

import asyncio
import logging
from contextlib import asynccontextmanager
from importlib import resources
from typing import Any

import psycopg
from psycopg import AsyncConnection, sql
from psycopg.rows import namedtuple_row
from psycopg_pool import AsyncConnectionPool

from ragent_agent.ids import Snowflake

log = logging.getLogger(__name__)

# 改了 schema.sql 就加一
SCHEMA_VERSION = 7
_CONNECT_SECONDS = 5
# 建库建表时用，避免几个进程同时启动撞在一起
_SCHEMA_LOCK = 0x72616765
_VERSION_TABLE = (
    "CREATE TABLE IF NOT EXISTS t_schema_version"
    " (version INT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
)

PENDING, PAID, SHIPPED, SIGNED, CANCELLED = "待支付", "已支付待发货", "已发货", "已签收", "已取消"


class Mall:
    """数据库没准备好时 ready 为假，商城的工具不出现在清单里，不影响其他对话。每隔一会儿会再试。"""

    def __init__(self, params: dict[str, Any], ids: Snowflake, *, order_timeout_minutes: int, scan_seconds: float):
        self._params = params | {"connect_timeout": _CONNECT_SECONDS}
        self._ids = ids
        self.order_timeout_minutes = order_timeout_minutes
        self._scan_seconds = scan_seconds
        self._pool: AsyncConnectionPool | None = None
        self._loop: asyncio.Task | None = None

    @property
    def ready(self) -> bool:
        return self._pool is not None

    async def start(self) -> None:
        await self._open()
        self._loop = asyncio.create_task(self._keep())

    async def close(self) -> None:
        if self._loop:
            self._loop.cancel()
            await asyncio.gather(self._loop, return_exceptions=True)
        if self._pool:
            await self._pool.close()

    def next_id(self) -> int:
        return int(self._ids.next_id())

    @asynccontextmanager
    async def transaction(self):
        """一个事务。正常走完提交，中途抛异常（包括 ToolError）整个回滚。"""
        if self._pool is None:
            raise RuntimeError("商城数据库没有准备好")
        async with self._pool.connection() as conn:
            yield conn

    # ---------------------------------------------------------------- 建库建表
    async def _open(self) -> None:
        try:
            await self._ensure_database()
            async with await psycopg.AsyncConnection.connect(**self._params) as conn:
                await _ensure_schema(conn)
        except Exception as e:  # noqa: BLE001
            log.error("商城数据库没有准备好，商城的工具暂时不可用, 库: %s, 原因: %s", self._params["dbname"], e)
            return
        pool = AsyncConnectionPool(
            kwargs=self._params | {"row_factory": namedtuple_row}, min_size=1, max_size=5, open=False
        )
        await pool.open()
        self._pool = pool

    async def _ensure_database(self) -> None:
        name = self._params["dbname"]
        # CREATE DATABASE 不能在事务里执行，也不能连着目标库执行
        async with await psycopg.AsyncConnection.connect(
            **self._params | {"dbname": "postgres"}, autocommit=True
        ) as conn:
            if await (await conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,))).fetchone():
                return
            try:
                await conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
                log.info("商城数据库已创建: %s", name)
            except (psycopg.errors.DuplicateDatabase, psycopg.errors.UniqueViolation):
                pass

    # ---------------------------------------------------------------- 超时释放
    async def _keep(self) -> None:
        while True:
            await asyncio.sleep(self._scan_seconds)
            try:
                if self.ready:
                    await self.release_expired()
                else:
                    await self._open()
            except Exception:
                log.exception("待支付订单超时释放失败，稍后再试")

    async def release_expired(self) -> int:
        """取消超时没付的订单。多个实例同时扫也没关系，每一单只有一个能取消成功。"""
        async with self.transaction() as conn:
            rows = await (await conn.execute(
                "SELECT order_no FROM t_order WHERE status = %s AND create_time < now() - make_interval(mins => %s)"
                " ORDER BY create_time", (PENDING, self.order_timeout_minutes),
            )).fetchall()  # fmt: skip
        released = 0
        for row in rows:
            async with self.transaction() as conn:
                released += await release(conn, row.order_no, PENDING)
        if released:
            log.info("待支付订单超时释放: %s 笔", released)
        return released


async def _ensure_schema(conn: AsyncConnection) -> None:
    """建表和写版本号在同一个事务里，不会留下半套表。"""
    await conn.execute("SELECT pg_advisory_xact_lock(%s)", (_SCHEMA_LOCK,))
    await conn.execute(_VERSION_TABLE)
    [current] = await (await conn.execute("SELECT max(version) FROM t_schema_version")).fetchone()
    if current == SCHEMA_VERSION:
        return
    if current is not None:
        raise RuntimeError(
            f"表结构是版本 {current}，代码要求 {SCHEMA_VERSION}。请 dropdb 后重启，再用 ragent-seed.sh bit 灌数据"
        )
    await conn.execute(resources.files(__package__).joinpath("schema.sql").read_text(encoding="utf-8"))
    await conn.execute("INSERT INTO t_schema_version (version) VALUES (%s)", (SCHEMA_VERSION,))
    log.info("商城表结构已建, 版本: %s", SCHEMA_VERSION)


async def release(conn: AsyncConnection, order_no: str, expected: str) -> bool:
    """取消订单，归还库存和优惠券。用户主动取消和超时取消都走这里。订单已经不是 expected 状态时什么都不做。"""
    cancelled = await conn.execute(
        "UPDATE t_order SET status = %s, cancel_time = now(), update_time = now() WHERE order_no = %s AND status = %s",
        (CANCELLED, order_no, expected),
    )
    if cancelled.rowcount == 0:
        return False
    await conn.execute(
        "UPDATE t_product_sku s SET stock = s.stock + i.quantity, update_time = now()"
        " FROM t_order_item i WHERE i.order_no = %s AND s.sku_code = i.sku_code", (order_no,),
    )  # fmt: skip
    await conn.execute(
        "UPDATE t_user_coupon SET status = '未使用', order_no = NULL, use_time = NULL, update_time = now()"
        " WHERE order_no = %s AND status = '已使用'", (order_no,),
    )  # fmt: skip
    return True


async def find_order(conn: AsyncConnection, order_no: str, user_id: str) -> Any:
    return await (await conn.execute(
        "SELECT * FROM t_order WHERE order_no = %s AND user_id = %s", (order_no, user_id)
    )).fetchone()  # fmt: skip
