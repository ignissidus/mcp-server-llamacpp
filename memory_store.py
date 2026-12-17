from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


MEMORY_DIR = Path("C:\\llama.cpp\\harness\\memory")
DB_PATH = Path("C:\\llama.cpp\\harness\\memory\\memory.db")

ALLOWED_TYPES = {
    "profile",
    "preference",
    "semantic",
    "episodic",
    "task",
    "decision",
    "procedure",
    "source",
    "note",
}


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _conn() -> sqlite3.Connection:
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_memory_db() -> None:
    """
    Initialize the local memory database.
    Call this once at startup.
    """
    with _conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS memories (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                type TEXT NOT NULL DEFAULT 'note',
                status TEXT NOT NULL DEFAULT 'active',
                importance INTEGER NOT NULL DEFAULT 1,
                content TEXT NOT NULL,
                tags TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT '',
                metadata TEXT NOT NULL DEFAULT '{}'
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS memory_links (
                source_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                target_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                relation TEXT NOT NULL DEFAULT 'related',
                created_at TEXT NOT NULL,
                PRIMARY KEY (source_id, target_id, relation)
            )
            """
        )

        conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_type ON memories(type)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_status ON memories(status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_tags ON memories(tags)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_updated ON memories(updated_at)")


def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    try:
        d["metadata"] = json.loads(d.get("metadata") or "{}")
    except json.JSONDecodeError:
        d["metadata"] = {}
    return d


def memory_add(
    content: str,
    memory_type: str = "note",
    tags: str = "",
    importance: int = 1,
    source: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    status: str = "active",
) -> Dict[str, Any]:
    """
    Create one atomic memory entry.
    """
    content = (content or "").strip()
    if not content:
        raise ValueError("Memory content must not be empty.")

    if memory_type not in ALLOWED_TYPES:
        memory_type = "note"

    memory_id = str(uuid.uuid4())
    now = _utcnow()

    # Normalize tags: "finance, risk , macro" -> "finance,risk,macro"
    tags = ",".join([t.strip() for t in tags.split(",") if t.strip()])

    with _conn() as conn:
        conn.execute(
            """
            INSERT INTO memories
            (id, created_at, updated_at, type, status, importance, content, tags, source, metadata)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                memory_id,
                now,
                now,
                memory_type,
                status,
                int(importance),
                content,
                tags,
                source,
                json.dumps(metadata or {}, ensure_ascii=False),
            ),
        )

    return memory_get(memory_id) or {"id": memory_id}


def make_memory(
    content: str,
    memory_type: str = "note",
    tags: str = "",
    importance: int = 1,
    source: str = "",
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Friendly alias for memory_add.
    This is the main 'make memory' function.
    """
    return memory_add(
        content=content,
        memory_type=memory_type,
        tags=tags,
        importance=importance,
        source=source,
        metadata=metadata,
        status="active",
    )


def memory_get(memory_id: str) -> Optional[Dict[str, Any]]:
    """
    Get one memory by ID.
    """
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM memories WHERE id = ?",
            (memory_id,),
        ).fetchone()

    return _row_to_dict(row) if row else None


def memory_search(
    query: str = "",
    memory_type: Optional[str] = None,
    tag: Optional[str] = None,
    status: str = "active",
    limit: int = 10,
) -> List[Dict[str, Any]]:
    """
    Simple keyword search over memories.

    Example:
      memory_search(query="central bank inflation", memory_type="semantic")
    """
    sql = "SELECT * FROM memories WHERE status = ?"
    params: List[Any] = [status]

    if memory_type:
        sql += " AND type = ?"
        params.append(memory_type)

    if tag:
        # Tags are stored like: finance,macro,risk
        # This avoids matching "risk" inside "riskless"
        sql += " AND ',' || tags || ',' LIKE ?"
        params.append(f"%,{tag.strip()},%")

    if query:
        for term in query.split():
            term = term.strip()
            if not term:
                continue

            sql += " AND (content LIKE ? OR tags LIKE ? OR source LIKE ?)"
            like = f"%{term}%"
            params.extend([like, like, like])

    sql += " ORDER BY importance DESC, updated_at DESC LIMIT ?"
    params.append(int(limit))

    with _conn() as conn:
        rows = conn.execute(sql, params).fetchall()

    return [_row_to_dict(row) for row in rows]


def memory_update(
    memory_id: str,
    content: Optional[str] = None,
    memory_type: Optional[str] = None,
    tags: Optional[str] = None,
    importance: Optional[int] = None,
    source: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    status: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Update an existing memory.
    Prefer updating existing memories instead of creating duplicates.
    """
    fields: List[str] = []
    params: List[Any] = []

    if content is not None:
        content = content.strip()
        if not content:
            raise ValueError("Memory content must not be empty.")
        fields.append("content = ?")
        params.append(content)

    if memory_type is not None:
        if memory_type not in ALLOWED_TYPES:
            memory_type = "note"
        fields.append("type = ?")
        params.append(memory_type)

    if tags is not None:
        normalized_tags = ",".join([t.strip() for t in tags.split(",") if t.strip()])
        fields.append("tags = ?")
        params.append(normalized_tags)

    if importance is not None:
        fields.append("importance = ?")
        params.append(int(importance))

    if source is not None:
        fields.append("source = ?")
        params.append(source)

    if metadata is not None:
        fields.append("metadata = ?")
        params.append(json.dumps(metadata, ensure_ascii=False))

    if status is not None:
        fields.append("status = ?")
        params.append(status)

    if not fields:
        return memory_get(memory_id)

    fields.append("updated_at = ?")
    params.append(_utcnow())
    params.append(memory_id)

    with _conn() as conn:
        cursor = conn.execute(
            f"UPDATE memories SET {', '.join(fields)} WHERE id = ?",
            params,
        )
        if cursor.rowcount == 0:
            return None

    return memory_get(memory_id)


def memory_delete(memory_id: str, hard: bool = False) -> Dict[str, Any]:
    """
    Soft delete by default.
    Use hard=True only if you really want to remove the row.
    """
    with _conn() as conn:
        if hard:
            conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        else:
            conn.execute(
                "UPDATE memories SET status = 'archived', updated_at = ? WHERE id = ?",
                (_utcnow(), memory_id),
            )

    return {
        "id": memory_id,
        "deleted": True,
        "hard_delete": hard,
    }


def memory_link(
    source_id: str,
    target_id: str,
    relation: str = "related",
) -> Dict[str, Any]:
    """
    Link two memories.

    Examples:
      relation="supports"
      relation="contradicts"
      relation="summarizes"
      relation="depends_on"
    """
    if not memory_get(source_id) or not memory_get(target_id):
        return {"error": "One or both memory IDs do not exist."}

    with _conn() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO memory_links
            (source_id, target_id, relation, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (source_id, target_id, relation, _utcnow()),
        )

    return {
        "source_id": source_id,
        "target_id": target_id,
        "relation": relation,
    }


def memory_related(memory_id: str, limit: int = 20) -> List[Dict[str, Any]]:
    """
    Get memories linked to this memory.
    """
    sql = """
        SELECT m.*, 'outgoing' AS direction
        FROM memories m
        JOIN memory_links l ON m.id = l.target_id
        WHERE l.source_id = ? AND m.status = 'active'

        UNION

        SELECT m.*, 'incoming' AS direction
        FROM memories m
        JOIN memory_links l ON m.id = l.source_id
        WHERE l.target_id = ? AND m.status = 'active'

        LIMIT ?
    """

    with _conn() as conn:
        rows = conn.execute(sql, (memory_id, memory_id, limit)).fetchall()

    return [_row_to_dict(row) for row in rows]


def memory_add_episode(
    task: str,
    actions: str,
    result: str,
    lessons: str = "",
    tags: str = "episode",
    importance: int = 1,
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Save an episodic memory: what happened during a task/session.
    """
    content = f"""Task: {task}

Actions:
{actions}

Result:
{result}

Lessons:
{lessons}
""".strip()

    return memory_add(
        content=content,
        memory_type="episodic",
        tags=tags,
        importance=importance,
        source="agent",
        metadata=metadata,
    )


def memory_save_task_state(
    task_id: str,
    state: str,
    next_steps: str = "",
    extra_tags: str = "",
    importance: int = 2,
) -> Dict[str, Any]:
    """
    Save or update current task state.

    This is useful for resuming work across sessions.
    """
    tag = f"task:{task_id}"

    content = f"""Task: {task_id}

State:
{state}

Next steps:
{next_steps}
""".strip()

    tags = ",".join(
        [tag] + [t.strip() for t in extra_tags.split(",") if t.strip()]
    )

    existing = memory_search(
        query="",
        memory_type="task",
        tag=tag,
        limit=1,
    )

    if existing:
        return memory_update(
            memory_id=existing[0]["id"],
            content=content,
            tags=tags,
            importance=importance,
        )

    return memory_add(
        content=content,
        memory_type="task",
        tags=tags,
        importance=importance,
        source="agent",
        metadata={"task_id": task_id},
    )


def memory_brief(limit: int = 20) -> Dict[str, List[Dict[str, Any]]]:
    """
    A useful startup snapshot.
    Agent can call this at the beginning of a session.
    """
    return {
        "profile": memory_search(memory_type="profile", limit=limit),
        "preferences": memory_search(memory_type="preference", limit=limit),
        "tasks": memory_search(memory_type="task", limit=limit),
        "decisions": memory_search(memory_type="decision", limit=limit),
        "recent": memory_search(query="", limit=limit),
    }


def memory_export_markdown(
    file_path: Optional[str] = "C:\\llama.cpp\\harness\\memory\\md",
    limit: int = 200,
) -> str:
    """
    Export active memories to Markdown.
    Useful with your agent's write_file tool.
    """
    rows = memory_search(query="", status="active", limit=limit)

    by_type: Dict[str, List[Dict[str, Any]]] = {}

    for row in rows:
        by_type.setdefault(row["type"], []).append(row)

    lines = [
        f"# Agent Memory Export",
        f"Generated: {_utcnow()}",
        "",
    ]

    for memory_type, items in by_type.items():
        lines.append(f"## {memory_type.capitalize()}")
        lines.append("")

        for item in items:
            content = item["content"].replace("\n", " | ")
            tags = f" `[{item['tags']}]`" if item["tags"] else ""
            source = f" source={item['source']}" if item["source"] else ""
            short_id = item["id"][:8]

            lines.append(
                f"- {content}{tags}{source} "
                f"(id={short_id}, importance={item['importance']})"
            )

        lines.append("")

    text = "\n".join(lines)

    if file_path:
        target = Path(file_path)
        if target.suffix:
            target.parent.mkdir(parents=True, exist_ok=True)
        else:
            target.mkdir(parents=True, exist_ok=True)
            target = target / "memory_export.md"
        target.write_text(text, encoding="utf-8")

    return text


# Initialize DB when this module is imported.
init_memory_db()