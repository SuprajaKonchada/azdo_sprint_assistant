"""
MCP Tools for Azure DevOps Sprint Assistant.

Tools let the AI take actions or run queries that go beyond read-only resource access.
Tools defined here:
    • get_sprint_summary - AI-friendly sprint progress summary
    • find_blockers - filtered list of blocked items
    • log_standup_update - write standup notes as a work item comment
    • create_work_item - create a new task or bug under a parent PBI
    • delete_work_item - delete a work item by ID
    • assign_work_item - assign a work item to a user
    • move_to_in_progress - change state to In Progress
    • move_to_done - change state to Done
    • create_pbi - create a new User Story with story points and priority
    • analyze_stalled_items - MCP sampling tool to analyze stale in-progress items
"""
import httpx
import mcp.types as types
import json
from datetime import datetime, timezone
from mcp.server import Server
from mcp.types import Tool, TextContent
from .azdo_client import AzureDevOpsClient, AzureDevOpsError
from .sampling import analyze_stalled_items
from mcp.server.lowlevel.server import request_ctx
import re

async def send_notification(message: str, level: str = "info"):
    """
    Send a server notifications to the connected LLM host for user-facing updates.
    Args:
        message: The notification message to send.
        level: The severity level of the notification (e.g. "info", "warning", "error").
    Returns:
        None
    """
    try:
        session = request_ctx.get().session
        await session.send_log_message(level=level, data=message)
    except Exception as e:
        print(f"Notification error: {e}")

def register_tools(server: Server, client: AzureDevOpsClient) -> None:
    """
    Attach all tool handlers to the MCP server instance.
    Args:
        server: The MCP Server instance to register tools with.
        client: An instance of AzureDevOpsClient for API interactions.
    Returns:
        None
    """

    @server.list_tools()
    async def list_tools() -> list[Tool]:
        """
        Return the list of available tools with their metadata for the AI to use.
        Returns:
            A list of Tool objects
        """
        return [
            Tool(
                name="get_sprint_summary",
                description=(
                    "Returns an AI-friendly summary of sprint progress including: "
                    "total/completed story points, completion percentage, burndown status, "
                    "state breakdown, team capacity, and flags for items at risk. "
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "iteration_path": {
                            "type": "string",
                            "description": (
                                "Full iteration path e.g. 'Cognine-AI-Practice\\\\Sprint 7'. "
                                "Omit to use the current active sprint."
                            ),
                        }
                    },
                    "required": [],
                },
            ),
            Tool(
                name="find_blockers",
                description=(
                    "Returns work items that are blocked in the current sprint. "
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "assigned_to": {
                            "type": "string",
                            "description": (
                                "Filter by assignee display name. "
                            ),
                        },
                        "priority": {
                            "type": "integer",
                            "description": "Filter by priority level (1=Critical, 2=High, 3=Medium, 4=Low). Omit for all priorities.",
                        },
                        "work_item_type": {
                            "type": "string",
                            "description": "Filter by work item type. Omit for all types.",
                            "enum": ["Bug", "Task", "User Story", "Feature", "Epic"],
                        },
                        "iteration_path": {
                            "type": "string",
                            "description": "Iteration path to search. Defaults to current sprint.",
                        },
                    },
                    "required": [],
                },
            ),
            Tool(
                name="create_work_item",
                description="Create a new Task or Bug in Azure DevOps",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "description": {"type": "string"},
                        "work_item_type": {
                            "type": "string",
                            "enum": ["Task", "Bug"]
                        },
                        "assigned_to": {"type": "string"},
                        "parent_id": {
                            "type": "integer",
                            "description": "Parent work item ID (PBI)"
                        }
                    },
                    "required": ["title", "work_item_type", "parent_id"] 
                },
            ),
            Tool(
                name="delete_work_item",
                description="Delete a Task or Bug by ID",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "work_item_id": {"type": "integer"}
                    },
                    "required": ["work_item_id"]
                },
            ),
            Tool(
                name="assign_work_item",
                description="Assign a work item to a user",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "work_item_id": {"type": "integer"},
                        "assigned_to": {"type": "string"}
                    },
                    "required": ["work_item_id", "assigned_to"]
                },
            ),
            Tool(
                name="move_to_in_progress",
                description="Move a work item to In Progress",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "work_item_id": {"type": "integer"}
                    },
                    "required": ["work_item_id"]
                },
            ),
            Tool(
                name="move_to_done",
                description="Move a work item to Done",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "work_item_id": {"type": "integer"}
                    },
                    "required": ["work_item_id"]
                },
            ),
            Tool(
                name="analyze_stalled_items",
                description=(
                    "Uses MCP sampling to ask the connected LLM host to analyze stale in-progress "
                    "work items in the current sprint or a specified iteration. "
                    "Returns structured stall likelihood, follow-up actions, contact person, "
                    "and a suggested standup question for each item."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "iteration_path": {
                            "type": "string",
                            "description": (
                                "Full iteration path e.g. 'Cognine-AI-Practice\\\\Sprint 7'. "
                                "Omit to use the current active sprint."
                            ),
                        },
                        "stale_days": {
                            "type": "integer",
                            "description": (
                                "Minimum number of days since last update to consider an item stale. "
                                "Defaults to 3."
                            ),
                            "minimum": 1,
                        },
                    },
                    "required": [],
                },
            ),
            Tool(
                name="log_standup_update",
                description=(
                    "WRITE OPERATION — Logs a standup update by adding a formatted comment "
                    "to a work item in Azure DevOps. "
                    "Records: what was done yesterday, today's plan, and any impediments. "
                    "Use this when a team member says 'Log my standup for task 1234'.\n\n"
                    "IMPORTANT: This tool modifies Azure DevOps. Always confirm with the user "
                    "before calling it. Show them the work item ID and comment that will be posted."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "work_item_id": {
                            "type": "integer",
                            "description": "The Azure DevOps work item ID to update (e.g. 1234).",
                        },
                        "yesterday_done": {
                            "type": "string",
                            "description": "What the team member completed yesterday.",
                        },
                        "today_plan": {
                            "type": "string",
                            "description": "What the team member plans to work on today.",
                        },
                        "impediments": {
                            "type": "string",
                            "description": (
                                "Any blockers or impediments. "
                                "Use 'None' if there are no blockers."
                            ),
                            "default": "None",
                        },
                        "author_name": {
                            "type": "string",
                            "description": "Name of the person giving the update.",
                        },
                    },
                    "required": ["work_item_id", "yesterday_done", "today_plan"],
                },
            ),
            Tool(
                name="create_pbi",
                description=(
                    "Create a User Story (PBI) under a specific sprint. "
                    "Supports story points, priority (required), and optional assignee. "
                    "Use when someone says 'Add a PBI to Sprint 7' or 'Create a story for login feature'."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "title": {
                            "type": "string",
                            "description": "Title of the PBI / User Story.",
                        },
                        "description": {
                            "type": "string",
                            "description": "Detailed description or acceptance criteria.",
                        },
                        "iteration_path": {
                            "type": "string",
                            "description": (
                                "Full sprint path e.g. 'Cognine-AI-Practice\\\\Sprint 7', "
                                "or just 'Sprint 7' — will be auto-resolved."
                            ),
                        },
                        "story_points": {
                            "type": "number",
                            "description": "Story points (must be a positive number)"
                        },
                        "priority": {
                            "type": "integer",
                            "description": "Priority: 1=Critical, 2=High, 3=Medium, 4=Low."
                        },
                        "assigned_to": {
                            "type": "string",
                            "description": "Display name of person to assign.",
                        },
                    },
                    "required": ["title", "iteration_path", "priority"],
                },
            ),
        ]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict) -> list[TextContent]:
        """
        Dispatch tool calls by name.
        Args:
            name (str): The name of the tool to call.
            arguments (dict): The arguments for the tool call.
        Returns:
            A list of TextContent objects with the tool call result.
        """

        if name == "get_sprint_summary":
            result = await _get_sprint_summary(client, arguments)
        elif name == "find_blockers":
            result = await _find_blockers(client, arguments)
        elif name == "analyze_stalled_items":
            from mcp.server.lowlevel.server import request_ctx
            session = request_ctx.get().session
            result = await analyze_stalled_items(
                session=session,
                client=client,
                iteration_path=arguments.get("iteration_path"),
                stale_days=int(arguments.get("stale_days", 3)),
            )
            return [types.TextContent(type="text", text=json.dumps(result, indent=2))]
        elif name == "log_standup_update":
            result = await _log_standup_update(client, arguments)
        elif name == "create_work_item":
            result = await _create_work_item(client, arguments)
        elif name == "delete_work_item":
            result = await _delete_work_item(client, arguments)
        elif name == "assign_work_item":
            result = await _assign_work_item(client, arguments)
        elif name == "move_to_in_progress":
            result = await _move_to_in_progress(client, arguments)
        elif name == "move_to_done":
            result = await _move_to_done(client, arguments)
        elif name == "create_pbi":
            result = await _create_pbi(client, arguments)
        else:
            raise ValueError(f"Unknown tool: {name}")

        return [TextContent(type="text", text=json.dumps(result, indent=2))]

async def _get_sprint_summary(client: AzureDevOpsClient, args: dict) -> dict:
    """
    Produce an AI-friendly sprint summary.
    Aggregates progress, velocity, burndown status, and risk flags.
    Args:
        client: An instance of AzureDevOpsClient for API interactions.
        args: A dictionary with optional "iteration_path" to specify which sprint to summarize.
    Returns:
        A dictionary containing the sprint summary data.
    """
    iteration_path = args.get("iteration_path")

    # Get iteration metadata
    if iteration_path:
        iteration = await client.get_iteration_by_path(iteration_path)
    else:
        iteration = await client.get_current_iteration()

    iteration_id = iteration["id"]
    work_item_ids = await client.get_iteration_work_items(iteration_id)

    if not work_item_ids:
        return {
            "iterationName": iteration.get("name"),
            "summary": "No work items found in this sprint.",
            "workItemCount": 0,
        }

    raw_items = await client.get_work_items_batch(work_item_ids)

    # Aggregate counts
    state_counts: dict[str, int] = {}
    total_sp = 0
    done_sp = 0
    items_at_risk = []
    unestimated = []

    done_states = {"Done", "Closed", "Resolved"}
    active_states = {"Active", "In Progress", "In Development", "Committed"}

    for item in raw_items:
        fields = item.get("fields", {})
        state = fields.get("System.State", "Unknown")
        wi_type = fields.get("System.WorkItemType", "")
        sp = fields.get("Microsoft.VSTS.Scheduling.StoryPoints")
        title = fields.get("System.Title", "")
        assigned = client.extract_display_name(fields.get("System.AssignedTo"))
        days_stale = client.days_since(fields.get("System.ChangedDate"))

        state_counts[state] = state_counts.get(state, 0) + 1

        if wi_type in ("User Story", "Product Backlog Item"):
            if sp:
                total_sp += sp
                if state in done_states:
                    done_sp += sp
            else:
                unestimated.append(
                    {"id": item.get("id"), "title": title, "assignedTo": assigned}
                )

        # Flag stale active items
        if state in active_states and days_stale >= 2:
            items_at_risk.append(
                {
                    "id": item.get("id"),
                    "title": title,
                    "assignedTo": assigned,
                    "state": state,
                    "daysSinceUpdate": days_stale,
                    "riskReason": f"No update in {days_stale} days",
                }
            )

    completion_pct = round((done_sp / total_sp * 100) if total_sp else 0, 1)

    # Sprint dates
    attrs = iteration.get("attributes", {})
    start_date = attrs.get("startDate")
    end_date = attrs.get("finishDate")
    days_remaining = 0
    if end_date:
        end_dt = datetime.fromisoformat(end_date.replace("Z", "+00:00"))
        delta = end_dt - datetime.now(timezone.utc)
        days_remaining = max(0, delta.days)

    # Burndown status assessment
    if completion_pct >= 80:
        burndown_status = "ON TRACK"
    elif completion_pct >= 50:
        burndown_status = "AT RISK — behind expected pace"
    else:
        burndown_status = "BEHIND — significant catch-up needed"

    return {
        "iterationName": iteration.get("name"),
        "iterationPath": iteration.get("path"),
        "startDate": start_date,
        "endDate": end_date,
        "progressSummary": {
            "totalStoryPoints": total_sp,
            "completedStoryPoints": done_sp,
            "completionPercent": completion_pct,
            "burndownStatus": burndown_status,
        },
        "stateBreakdown": state_counts,
        "totalWorkItems": len(raw_items),
        "itemsAtRisk": items_at_risk[:10],
        "unestimatedItems": unestimated[:10],
        "aiInsight": _generate_sprint_insight(
            completion_pct, days_remaining, len(items_at_risk), state_counts
        ),
    }

async def _find_blockers(client: AzureDevOpsClient, args: dict) -> dict:
    """
    Find blocked work items with optional filters.
    Args:
        client: An instance of AzureDevOpsClient for API interactions.
        args: A dictionary with optional filters - "assigned_to", "priority", "work_item_type", and "iteration_path".
    Returns:
        A dictionary containing the list of blocked items and their details.
    """
    iteration_path = args.get("iteration_path")
    assigned_to_filter = (args.get("assigned_to") or "").lower()
    priority_filter = args.get("priority")
    type_filter = args.get("work_item_type")

    # Get iteration
    if iteration_path:
        iteration = await client.get_iteration_by_path(iteration_path)
    else:
        iteration = await client.get_current_iteration()

    iter_path = iteration.get("path", "")
    blocked_ids = await client.get_blocked_work_items(iter_path)

    if not blocked_ids:
        return {
            "iterationName": iteration.get("name"),
            "message": "No blocked items found in the current sprint. 🎉",
            "blockedCount": 0,
            "blockers": [],
        }

    raw_items = await client.get_work_items_batch(blocked_ids)
    blockers = []

    for item in raw_items:
        fields = item.get("fields", {})
        assignee = client.extract_display_name(fields.get("System.AssignedTo"))
        priority = fields.get("Microsoft.VSTS.Common.Priority")
        wi_type = fields.get("System.WorkItemType", "")

        if assigned_to_filter and assigned_to_filter not in assignee.lower():
            continue
        if priority_filter and priority != priority_filter:
            continue
        if type_filter and wi_type != type_filter:
            continue

        days_blocked = client.days_since(fields.get("System.ChangedDate"))
        blockers.append(
            {
                "id": item.get("id"),
                "url": item.get("url"),
                "title": fields.get("System.Title"),
                "workItemType": wi_type,
                "state": fields.get("System.State"),
                "assignedTo": assignee,
                "priority": priority,
                "storyPoints": fields.get("Microsoft.VSTS.Scheduling.StoryPoints"),
                "tags": fields.get("System.Tags", ""),
                "daysBlocked": days_blocked,
                "blockerSeverity": "CRITICAL" if days_blocked >= 3 else "WATCH",
                "lastChangedDate": fields.get("System.ChangedDate"),
                "description": fields.get("System.Description", ""),
            }
        )

    blockers.sort(key=lambda x: x["daysBlocked"], reverse=True)

    return {
        "iterationName": iteration.get("name"),
        "blockedCount": len(blockers),
        "filtersApplied": {
            "assignedTo": args.get("assigned_to"),
            "priority": priority_filter,
            "workItemType": type_filter,
        },
        "blockers": blockers,
        "aiInsight": (
            f"{len(blockers)} blocked item(s) found. "
            + (
                f"{sum(1 for b in blockers if b['blockerSeverity'] == 'CRITICAL')} "
                "have been blocked 3+ days and need immediate attention."
                if any(b["blockerSeverity"] == "CRITICAL" for b in blockers)
                else "None have been blocked more than 3 days yet."
            )
        ),
    }

async def _log_standup_update(client: AzureDevOpsClient, args: dict) -> dict:
    """
    WRITE OPERATION: Posts a formatted standup comment to the specified work item.
    Args:
        client: An instance of AzureDevOpsClient for API interactions.
        args: A dictionary containing the standup update details.
    Returns:
        A dictionary with the result of the operation, including success status and any relevant metadata.
    """
    work_item_id: int = args["work_item_id"]
    yesterday = args["yesterday_done"]
    today = args["today_plan"]
    impediments = args.get("impediments", "None")
    author = args.get("author_name", "Team Member")

    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    comment_html = f"""
        <b>Daily Standup Update — {now_str}</b><br/>
        <b>Author:</b> {author}<br/><br/>

        <b>Yesterday:</b><br/>
        {yesterday}<br/><br/>

        <b>Today:</b><br/>
        {today}<br/><br/>

        <b>Impediments:</b><br/>
        {impediments}
    """.strip()
    
    # First verify the work item exists
    try:
        item = await client.get_work_item(work_item_id)
        fields = item.get("fields", {})
        item_title = fields.get("System.Title", "Unknown")
        item_state = fields.get("System.State", "Unknown")
    except AzureDevOpsError as e:
        return {
            "success": False,
            "error": str(e),
            "workItemId": work_item_id,
        }

    comment_result = await client.add_comment_to_work_item(work_item_id, comment_html)

    tag_updated = False
    if impediments.lower() not in ("none", "no impediments", "n/a", ""):
        try:
            current_tags = fields.get("System.Tags", "") or ""
            if "Blocked" not in current_tags:
                new_tags = f"{current_tags}; Blocked".strip("; ")
                await client.update_work_item_field(
                    work_item_id, "System.Tags", new_tags
                )
                tag_updated = True
        except AzureDevOpsError:
            pass
    
    await send_notification(
        f"Standup logged for work item #{work_item_id}"
    )
    return {
        "success": True,
        "workItemId": work_item_id,
        "workItemTitle": item_title,
        "workItemState": item_state,
        "commentId": comment_result.get("id"),
        "commentUrl": comment_result.get("url"),
        "blockedTagAdded": tag_updated,
        "postedAt": now_str,
        "message": (
            f"Standup comment posted to work item #{work_item_id}: '{item_title}'. "
            + ("'Blocked' tag was added because an impediment was reported." if tag_updated else "")
        ),
    }

async def _create_work_item(client, args):
    """
    Create a new Task or Bug under a specified parent PBI.
    Args:
        client: An instance of AzureDevOpsClient for API interactions.
        args: A dictionary containing the work item details.
    Returns:
        A dictionary with the result of the operation, including success status and any relevant metadata.
    """
    parent_id = args.get("parent_id")

    if not parent_id:
        raise ValueError(
            "parent_id (PBI ID) is required to create task under work item"
        )

    try:
        parent = await client.get_work_item(parent_id)
    except AzureDevOpsError:
        raise ValueError(f"Parent work item {parent_id} not found")

    parent_fields = parent.get("fields", {})
    iteration_path = parent_fields.get("System.IterationPath")

    if not iteration_path:
        raise ValueError("Parent work item does not have an iteration path")

    try:
        assigned_to = args.get("assigned_to")

        if assigned_to:
            import re
            pattern = r"^[\w\.-]+@[\w\.-]+\.\w+$"
            if not re.match(pattern, assigned_to):
                raise ValueError(
                    "Please enter complete email id"
                )
        item = await client.create_work_item(
            work_item_type = args["work_item_type"],
            title = args["title"],
            description = args.get("description", ""),
            assigned_to = args.get("assigned_to"),
            parent_id = parent_id,
            iteration_path = iteration_path
        )
    except AzureDevOpsError as e:
        if "Assigned To" in str(e) or "identity value" in str(e):
            raise ValueError(
                "User not found. Please enter a valid Azure DevOps email id"
            )
        raise
    
    await send_notification(
        f"{args['work_item_type']} #{item['id']} '{args['title']}' created in {iteration_path}"
    )

    return {
        "success": True,
        "id": item["id"],
        "iterationPath": iteration_path,
        "message": (
            f"{args['work_item_type']} created under PBI {parent_id} "
            f"in '{iteration_path}'"
        )
    }

async def _delete_work_item(client: AzureDevOpsClient, args: dict) -> dict:
    """
    Delete a work item. If it is a PBI, recursively delete all
    child Tasks/Bugs first, then delete the PBI itself.
    Args:
        client: An instance of AzureDevOpsClient for API interactions.
        args: A dictionary containing the work item ID to delete.
    Returns:
        A dictionary with the result of the operation, including success status and any relevant metadata.
    """
    work_item_id: int = args["work_item_id"]

    try:
        item = await client.get_work_item(work_item_id)
    except AzureDevOpsError as e:
        return {"success": False, "error": str(e), "workItemId": work_item_id}

    wi_type = item.get("fields", {}).get("System.WorkItemType", "")
    title   = item.get("fields", {}).get("System.Title", "")

    deleted_children: list[dict] = []

    if wi_type in ("Product Backlog Item", "User Story", "Feature", "Epic"):
        child_ids = await client.get_child_ids(work_item_id)

        for child_id in child_ids:
            try:
                child_result = await _delete_work_item(
                    client, {"work_item_id": child_id}
                )
                deleted_children.append(child_result)
            except AzureDevOpsError as e:
                deleted_children.append({
                    "success": False,
                    "workItemId": child_id,
                    "error": str(e),
                })

    await client.delete_work_item(work_item_id)
    
    await send_notification(
        f"Deleted {wi_type} #{work_item_id} '{title}'",
        level="warning"
    )

    return {
        "success": True,
        "workItemId": work_item_id,
        "workItemType": wi_type,
        "workItemTitle": title,
        "childrenDeleted": deleted_children,
        "message": (
            f"Deleted {wi_type} #{work_item_id} '{title}'"
            + (
                f" along with {len(deleted_children)} child item(s): "
                + ", ".join(f"#{c['workItemId']}" for c in deleted_children)
                if deleted_children
                else ""
            )
            + "."
        ),
    }

async def _assign_work_item(client, args):
    """
    Assign a work item to a user by email.
    Args:
        client: An instance of AzureDevOpsClient for API interactions.
        args: A dictionary containing the work item ID and the email of the assignee.
    Returns:
        A dictionary with the result of the operation, including success status and any relevant metadata.
    """
    
    assigned_to = args["assigned_to"]

    pattern = r"^[\w\.-]+@[\w\.-]+\.\w+$"
    if not re.match(pattern, assigned_to):
        raise ValueError(
            "Please enter complete email id"
        )

    try:
        await client.update_work_item_field(
            args["work_item_id"],
            "System.AssignedTo",
            assigned_to
        )
    except AzureDevOpsError as e:
        if "Assigned To" in str(e) or "identity value" in str(e):
            raise ValueError(
                "User not found. Please enter a valid Azure DevOps email id"
            )
        raise

    await send_notification(
        f"Work item #{args['work_item_id']} assigned to {assigned_to}"
    )

    return {
        "success": True,
        "message": f"Assigned to {assigned_to}"
    }
  
async def _move_to_in_progress(client, args):
    """
    Move a work item to In Progress state.
    Args:
        client: An instance of AzureDevOpsClient for API interactions.
        args: A dictionary containing the work item ID to update.
    Returns:
        A dictionary with the result of the operation, including success status and any relevant metadata.
    """
    
    await client.update_work_item_field(
        args["work_item_id"],
        "System.State",
        "Active"
    )
    
    item = await client.get_work_item(args["work_item_id"])
    title = item.get("fields", {}).get("System.Title", "")

    await send_notification(
        f"Work item #{args['work_item_id']} '{title}' moved to IN PROGRESS"
    )

    return {
        "success": True,
        "message": "Moved to In Progress"
    }

async def _move_to_done(client, args):
    """
    Move a work item to Done state.
    Args:
        client: An instance of AzureDevOpsClient for API interactions.
        args: A dictionary containing the work item ID to update.
    Returns:
        A dictionary with the result of the operation, including success status and any relevant metadata.
    """

    await client.update_work_item_field(
        args["work_item_id"],
        "System.State",
        "Closed"
    )
    
    item = await client.get_work_item(args["work_item_id"])
    title = item.get("fields", {}).get("System.Title", "")

    await send_notification(
        f"Work item #{args['work_item_id']} '{title}' moved to DONE"
    )

    return {
        "success": True,
        "message": "Moved to Closed"
    }

async def _create_pbi(client: AzureDevOpsClient, args: dict) -> dict:
    """
    Create a Product Backlog Item under a sprint with priority (required)
    and optional assignee + story points.
    Args:
        client: An instance of AzureDevOpsClient for API interactions.
        args: A dictionary containing the PBI details.
    Returns:
        A dictionary with the result of the operation, including success status and any relevant metadata.
    """
    title = args["title"]
    priority = args["priority"]
    iteration_path = args["iteration_path"]
    description = args.get("description", "")
    story_points = args.get("story_points")
    assigned_to = args.get("assigned_to")

    if story_points is not None:
        if not isinstance(story_points, (int, float)):
            raise ValueError("Story points must be a number")
        if story_points <= 0:
            raise ValueError("Story points must be a positive number")
        
    valid_priorities = {1, 2, 3, 4}

    if not isinstance(priority, int):
        raise ValueError(
            "Priority must be a number (1=Critical, 2=High, 3=Medium, 4=Low)"
        )

    if priority not in valid_priorities:
        raise ValueError(
            "Invalid priority. Use: 1 (Critical), 2 (High), 3 (Medium), or 4 (Low)"
        )

    if "\\" not in iteration_path:
        iteration_path = await client.resolve_iteration_path(iteration_path)

    if assigned_to:
        import re
        pattern = r"^[\w\.-]+@[\w\.-]+\.\w+$"
        if not re.match(pattern, assigned_to):
            raise ValueError(
                "Please enter complete email id"
            )

    patch_body: list[dict] = [
        {"op": "add", "path": "/fields/System.Title",
         "value": title},
        {"op": "add", "path": "/fields/System.IterationPath",
         "value": iteration_path},
        {"op": "add", "path": "/fields/Microsoft.VSTS.Common.Priority",
         "value": priority},
        {"op": "add", "path": "/fields/System.AreaPath",
         "value": client.area_path},
    ]

    if description:
        patch_body.append({
            "op": "add",
            "path": "/fields/System.Description",
            "value": description,
        })

    if story_points is not None:
        patch_body.append({
            "op": "add",
            "path": "/fields/Microsoft.VSTS.Scheduling.StoryPoints",
            "value": story_points,
        })

    if assigned_to:
        patch_body.append({
            "op": "add",
            "path": "/fields/System.AssignedTo",
            "value": assigned_to,
        })

    url = client._org_url("wit/workitems/$User Story")
    headers = {**client._headers, "Content-Type": "application/json-patch+json"}

    async with httpx.AsyncClient(timeout=30) as http:
        """Make the API call to create the work item."""
        response = await http.post(
            url,
            headers=headers,
            json=patch_body,
            params={"api-version": "7.0"},
        )

        if not response.is_success:
            error_text = response.text

            if "Assigned To" in error_text or "identity value" in error_text:
                raise ValueError(
                    "User not found. Please enter a valid Azure DevOps email id"
                )

            raise AzureDevOpsError(
                f"Create PBI failed {response.status_code}: {response.text}",
                response.status_code,
            )

        item = response.json()
        priority_labels = {1: "Critical", 2: "High", 3: "Medium", 4: "Low"}
        msg_parts = [
            f"PBI #{item['id']} '{title}' created in '{iteration_path}'",
            f"priority: {priority_labels.get(priority, priority)}",
        ]
        if story_points is not None:
            msg_parts.append(f"{story_points} story points")
        if assigned_to:
            msg_parts.append(f"assigned to {assigned_to}")
        else:
            msg_parts.append("unassigned")
            
        await send_notification(
            f"PBI created: #{item['id']} '{title}' in {iteration_path}"
        )

        return {
            "success": True,
            "id": item["id"],
            "url": item.get("url"),
            "title": title,
            "iterationPath": iteration_path,
            "priority": priority,
            "storyPoints": story_points,
            "assignedTo": assigned_to or "Unassigned",
            "message": " | ".join(msg_parts) + ".",
        }

def _generate_sprint_insight(
    completion_pct: float,
    days_remaining: int,
    at_risk_count: int,
    state_counts: dict,
) -> str:
    """Generate a short natural-language insight for the AI to use.
    Args:
        completion_pct: Percentage of story points completed.
        days_remaining: Days left in the sprint.
        at_risk_count: Number of items at risk of being blocked.
        state_counts: Dictionary of work item counts by state.
    Returns:
        A concise insight string summarizing sprint health and risks.
    """
    parts = []

    if completion_pct >= 80:
        parts.append(f"Sprint is {completion_pct}% complete — on track for a strong finish.")
    elif completion_pct >= 50:
        parts.append(
            f"Sprint is {completion_pct}% complete with {days_remaining} days left — pace is slightly behind."
        )
    else:
        parts.append(
            f"Sprint is only {completion_pct}% complete with {days_remaining} days remaining — team may miss commitment."
        )

    not_started = state_counts.get("New", 0) + state_counts.get("To Do", 0)
    if not_started > 3:
        parts.append(f"{not_started} items haven't been started yet.")

    if at_risk_count > 0:
        parts.append(
            f"{at_risk_count} active item(s) haven't been updated in 2+ days and may be stalled."
        )

    return " ".join(parts)