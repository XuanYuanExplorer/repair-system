"""SQLAlchemy 2.0 异步引擎与会话。"""
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path

from sqlalchemy import DateTime, MetaData, event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import NullPool

from app.config import settings

# 定义数据库表的命名规范
NAMING_CONVENTION = {
    "ix": "idx_%(column_0_label)s",
    "uq": "uk_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

if settings.is_sqlite:
# 创建一个异步引擎，用于与 SQLite 数据库交互，poolclass=NullPool 表示不使用连接池，connect_args={"timeout": 30} 表示连接超时时间为 30 秒
    Path(settings.database_url.split("///")[-1]).parent.mkdir(parents=True, exist_ok=True)  # 确保数据库文件所在目录存在
    engine = create_async_engine(
        settings.database_url,
        echo=settings.db_echo,
        poolclass=NullPool,  # SQLite 数据库不使用连接池,若在生产环境用MySQL,则需要使用连接池
        connect_args={"timeout": 30},
    )  
    
# 注册一个事件监听器，用于在连接数据库时设置 WAL 异步数据库连接池的连接超时时间为 30 秒，外键约束为 ON
    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_pragma(dbapi_conn, _):  # pragma: no cover - 基础设施
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()
else:
# 创建一个异步引擎，用于与 MySQL 数据库交互，pool_pre_ping=True 表示在连接数据库时检查连接是否有效，pool_recycle=1800 表示连接池回收时间为 1800 秒
    engine = create_async_engine(
        settings.database_url,
        echo=settings.db_echo,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
        pool_recycle=1800,
    )

# 创建一个异步会话工厂，用于创建异步会话，expire_on_commit=False 表示会话在提交后不会自动过期，autoflush=False 表示会话不会自动刷新，需要手动刷新
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise

# 创建所有数据库表
async def create_all() -> None:
    import app.models  # noqa: F401  确保全部模型已注册

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

# 用 engine 做 CRUD（Core 方式），操作的是数据库SQL语句，而不是 Python 对象，应用于建表代码，DDL（CREATE TABLE 等）是表级别的定义，不涉及 ORM 对象
# 用 Session 做 CRUD（ORM 方式），操作的是 Python 对象，而不是数据库SQL语句，应用于需要以面向对象的方式操作数据，比如创建、修改、删除模型实例。
# 如果要返回给前端数据，标准做法是：Session 查询 → ORM 对象 → Pydantic 响应模型，若用engine会很麻烦
# Session 内部实际上也是通过 Engine 获取连接来执行 SQL 的
