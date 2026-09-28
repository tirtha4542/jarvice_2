import json
from datetime import datetime, timezone
from typing import Any

from ..internal_client import InternalClient
from ..models import ActorContext


def _sanitize_audit_after(tool_name: str, result: dict[str, Any]) -> Any:
    """Sanitizes audit payload to prevent recursive nesting, memory bloat, and token explosion."""
    if not result:
        return None
    data = result.get("data")
    if data is None:
        return {"ok": result.get("ok", True)}

    # Never store raw recursive audit lists in audit log
    if tool_name == "get_audit_events":
        events = data.get("events", []) if isinstance(data, dict) else []
        return {"action": "query_audit_logs", "count": len(events)}

    # Never store entire full menu catalog in audit log
    if tool_name == "get_menu":
        items = data.get("items", []) if isinstance(data, dict) else []
        return {"action": "query_menu", "count": len(items)}

    # Never store full inventory list in audit log
    if tool_name == "get_inventory":
        inv = data.get("inventory", []) if isinstance(data, dict) else []
        return {"action": "query_inventory", "count": len(inv)}

    if isinstance(data, dict):
        try:
            dumped = json.dumps(data)
            if len(dumped) > 800:
                return {"summary": dumped[:400] + "... [truncated]"}
        except Exception:
            return {"summary": str(data)[:400]}
        return data

    return str(data)[:400]


async def write_tool_audit(
    client: InternalClient,
    actor: ActorContext,
    tool_name: str,
    args: dict[str, Any],
    result: dict[str, Any],
) -> None:
    """Matches the shared audit shape from AI.md / DATABASE.md / AUTHORIZATION.md.
    This is the SAME audit path humans go through — no AI-specific schema."""
    record = {
        "actorType": actor.actor_type,
        "actingUserId": actor.acting_user_id,
        "aiAgentId": actor.ai_agent_id,
        "organizationId": actor.organization_id,
        "branchId": actor.branch_id,
        "action": tool_name,
        "resource": args,
        "before": None,
        "after": _sanitize_audit_after(tool_name, result),
        "authorizationResult": "ALLOW" if result.get("ok", True) else "DENY",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "source": "apps-ai",
    }
    await client.write_audit(record)
