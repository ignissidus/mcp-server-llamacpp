import json

import memory_store as store
from fastmcp import FastMCP

def _json(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _parse_metadata(raw: str) -> dict:
    raw = (raw or "").strip()
    if not raw:
        return {}

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"raw": raw}


if FastMCP is None:
    raise RuntimeError(
        "FastMCP is not installed. Install your MCP server library "
        "or register the memory_store functions manually."
    )

def register_memory_store(mcp: FastMCP) -> None:
    @mcp.tool(
        name="make_memory",
        tags={"operation"},
    )
    def make_memory(
        content: str,
        memory_type: str = "note",
        tags: str = "",
        importance: int = 1,
        source: str = "",
        metadata_json: str = "{}",
        conversation_id: str | None = None
    ) -> str:
        """
        Create a new memory.

        memory_type must be one of:
        profile, preference, semantic, episodic, task, decision, procedure, source, note.

        importance: 1 low, 5 critical.
        tags: comma-separated keywords.
        source: where the memory came from, e.g. user, agent, web_search, URL.
        """
        result = store.make_memory(
            content=content,
            memory_type=memory_type,
            tags=tags,
            importance=importance,
            source=source,
            metadata=_parse_metadata(metadata_json),
        )
        return _json(result)


    @mcp.tool(
        name="memory_search",
        tags={"operation"},
    )
    def memory_search(
        query: str = "",
        memory_type: str = "",
        tag: str = "",
        limit: int = 10,
        conversation_id: str | None = None
    ) -> str:
        """
        Search memories.

        Examples:
          memory_search(query="risk management")
          memory_search(query="", memory_type="task")
          memory_search(query="", tag="finance")
        """
        result = store.memory_search(
            query=query,
            memory_type=memory_type or None,
            tag=tag or None,
            limit=limit,
        )
        return _json(result)


    @mcp.tool(
        name="memory_get",
        tags={"operation"},
    )
    def memory_get(
            memory_id: str,
            conversation_id: str | None = None) -> str:
        """
        Get one memory by ID.
        """
        result = store.memory_get(memory_id)
        return _json(result or {"error": "Memory not found."})


    @mcp.tool(
        name="memory_update",
        tags={"operation"},
    )
    def memory_update(
        memory_id: str,
        content: str = "",
        memory_type: str = "",
        tags: str = "",
        importance: int = -1,
        source: str = "",
        metadata_json: str = "",
        status: str = "",
        conversation_id: str | None = None
    ) -> str:
        """
        Update an existing memory.
        Only provide fields you want to change.
        """
        result = store.memory_update(
            memory_id=memory_id,
            content=content or None,
            memory_type=memory_type or None,
            tags=tags or None,
            importance=None if importance < 0 else importance,
            source=source or None,
            metadata=_parse_metadata(metadata_json) if metadata_json else None,
            status=status or None,
        )
        return _json(result or {"error": "Memory not found."})


    @mcp.tool(
        name="memory_delete",
        tags={"operation"},
    )
    def memory_delete(
            memory_id: str,
            hard: bool = False,
            conversation_id: str | None = None) -> str:
        """
        Archive a memory by default.
        Use hard=true for permanent deletion.
        """
        result = store.memory_delete(memory_id, hard=hard)
        return _json(result)


    @mcp.tool(
        name="memory_link",
        tags={"operation"},
    )
    def memory_link(
            source_id: str, target_id: str,
            relation: str = "related",
            conversation_id: str | None = None) -> str:
        """
        Link two memories.
        Example relations: related, supports, contradicts, summarizes, depends_on.
        """
        result = store.memory_link(source_id, target_id, relation)
        return _json(result)


    @mcp.tool(
        name="memory_related",
        tags={"operation"},
    )
    def memory_related(
            memory_id: str,
            conversation_id: str | None = None) -> str:
        """
        Get memories linked to a memory.
        """
        result = store.memory_related(memory_id)
        return _json(result)


    @mcp.tool(
        name="memory_add_episode",
        tags={"operation"},
    )
    def memory_add_episode(
        task: str,
        actions: str,
        result: str,
        lessons: str = "",
        tags: str = "episode",
        importance: int = 1,
        conversation_id: str | None = None
    ) -> str:
        """
        Save an episode memory after completing a task.
        """
        result = store.memory_add_episode(
            task=task,
            actions=actions,
            result=result,
            lessons=lessons,
            tags=tags,
            importance=importance,
        )
        return _json(result)

    @mcp.tool(
        name="memory_save_task_state",
        tags={"operation"},
    )
    def memory_save_task_state(
        task_id: str,
        state: str,
        next_steps: str = "",
        extra_tags: str = "",
        conversation_id: str | None = None
    ) -> str:
        """
        Save or update current task state.
        Useful for resuming later.
        """
        result = store.memory_save_task_state(
            task_id=task_id,
            state=state,
            next_steps=next_steps,
            extra_tags=extra_tags,
        )
        return _json(result)


    @mcp.tool(
        name="memory_brief",
        tags={"operation"},
    )
    def memory_brief(limit: int = 20, conversation_id: str | None = None) -> str:
        """
        Get a startup snapshot:
        profile, preferences, active tasks, decisions, recent memories.
        """
        result = store.memory_brief(limit=limit)
        return _json(result)


    @mcp.tool(
        name="memory_export_markdown",
        tags={"operation"},
    )
    def memory_export_markdown(file_path: str = "", limit: int = 200, conversation_id: str | None = None) -> str:
        """
        Export active memories to Markdown.
        If file_path is provided, write to that path.
        """
        result = store.memory_export_markdown(
            file_path=file_path or None,
            limit=limit,
        )
        return _json({"markdown": result})


