"""SQLite 连接与初始化。

存储分两层：
- 注册库 data/fragments.db：families（家庭注册表，含手机号绑定）与 settings（全局第三方配置）；
- 家庭库 data/families/family_{id}.db：families 表中每个家庭各自独立的 fragments 表。

旧版单库 data/fragments.db 里的 fragments 会在首次初始化时复制进默认家庭（id=1）的独立库，
原库保留不动，方便回退。路径基于本文件位置解析，不依赖启动时所在的终端目录。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = DATA_DIR / "fragments.db"  # 家庭注册库 + 全局 settings
FAMILIES_DIR = DATA_DIR / "families"
SCHEMA_PATH = BACKEND_DIR / "schema.sql"
FAMILY_SCHEMA_PATH = BACKEND_DIR / "family_schema.sql"

DEFAULT_FAMILY_ID = 1
DEFAULT_FAMILY_NAME = "张翠花家"
MAX_FAMILY_NAME_LENGTH = 30


def family_db_path(family_id: int) -> Path:
    return FAMILIES_DIR / f"family_{int(family_id)}.db"


def init_db(db_path: Path | None = None) -> Path:
    """创建注册库（families / settings 表），并确保默认家庭与旧数据迁移完成。"""
    target = db_path or DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(target, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        connection.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        connection.commit()
        rows = connection.execute("SELECT id FROM families ORDER BY id").fetchall()
        if not rows:
            cursor = connection.execute(
                "INSERT INTO families (name) VALUES (?)", (DEFAULT_FAMILY_NAME,)
            )
            connection.commit()
            default_id = int(cursor.lastrowid)
            migrate_legacy = True
        else:
            default_id = int(rows[0]["id"])
            migrate_legacy = False
    finally:
        connection.close()

    ensure_family_db(default_id, migrate_legacy=migrate_legacy)
    # 已有的每个家庭都确保独立库存在（幂等）
    for row in list_families():
        if int(row["id"]) != default_id:
            ensure_family_db(int(row["id"]))
    return target


def ensure_family_db(family_id: int, *, migrate_legacy: bool = False) -> Path:
    """确保某个家庭的独立 SQLite 文件存在；新建的默认家庭会复制旧库 fragments 数据。"""
    target = family_db_path(family_id)
    is_new = not target.exists()
    target.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(target, timeout=10)
    try:
        connection.executescript(FAMILY_SCHEMA_PATH.read_text(encoding="utf-8"))
        if is_new and migrate_legacy:
            _copy_legacy_fragments(connection)
        connection.commit()
    finally:
        connection.close()
    return target


def _copy_legacy_fragments(target: sqlite3.Connection) -> int:
    """把旧版 data/fragments.db 的 fragments 原样复制到家庭库（保留 id / 时间戳）。"""
    if not DB_PATH.exists():
        return 0
    source = sqlite3.connect(DB_PATH, timeout=10)
    source.row_factory = sqlite3.Row
    try:
        exists = source.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'fragments'"
        ).fetchone()
        if not exists:
            return 0
        rows = source.execute(
            "SELECT id, audio_path, transcript, speaker, perspective, dialect, created_at "
            "FROM fragments ORDER BY id"
        ).fetchall()
    except sqlite3.Error:
        return 0
    finally:
        source.close()

    copied = 0
    for row in rows:
        target.execute(
            """
            INSERT OR IGNORE INTO fragments
                (id, audio_path, transcript, speaker, perspective, dialect, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["id"],
                row["audio_path"],
                row["transcript"],
                row["speaker"],
                row["perspective"],
                row["dialect"],
                row["created_at"],
            ),
        )
        copied += 1
    return copied


@contextmanager
def get_registry_connection() -> Iterator[sqlite3.Connection]:
    """注册库（families / settings）连接；每次请求独立连接，行按字段名取值。"""
    connection = sqlite3.connect(DB_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
    finally:
        connection.close()


@contextmanager
def get_connection(family_id: int = DEFAULT_FAMILY_ID) -> Iterator[sqlite3.Connection]:
    """某个家庭独立数据库的连接。"""
    path = family_db_path(family_id)
    if not path.exists():
        raise LookupError(f"家庭数据库不存在：family_id={family_id}")
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
    finally:
        connection.close()


def list_families() -> list[dict]:
    with get_registry_connection() as connection:
        rows = connection.execute(
            "SELECT id, name, owner_phone, phone_verified_at, created_at FROM families ORDER BY id"
        ).fetchall()
    return [dict(row) for row in rows]


def get_family(family_id: int) -> dict | None:
    with get_registry_connection() as connection:
        row = connection.execute(
            "SELECT id, name, owner_phone, phone_verified_at, created_at FROM families WHERE id = ?",
            (int(family_id),),
        ).fetchone()
    return dict(row) if row else None


def create_family(name: str) -> dict:
    with get_registry_connection() as connection:
        cursor = connection.execute("INSERT INTO families (name) VALUES (?)", (name,))
        connection.commit()
        family_id = int(cursor.lastrowid)
    ensure_family_db(family_id)
    return get_family(family_id) or {"id": family_id, "name": name}


if __name__ == "__main__":
    print(f"SQLite registry ready: {init_db()}")
    print(f"Families dir: {FAMILIES_DIR}")
