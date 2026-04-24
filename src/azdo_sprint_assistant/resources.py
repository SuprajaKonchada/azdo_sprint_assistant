"""
MCP resources for Azure DevOps Sprint Assistant.
Resources expose read-only sprint data as addressable URIs.
"""

import json
import sys
from typing import Any
import asyncio
from datetime import datetime, timedelta
from mcp.server import Server
from mcp.types import Resource, ResourceTemplate
from .azdo_client import AzureDevOpsClient, AzureDevOpsError

def register_resources(server: Server, client: AzureDevOpsClient) -> None:
    """
    Attach all resource handlers to the MCP server instance.
    Args:
        server: The MCP Server instance to register resources on.
        client: An initialized AzureDevOpsClient for data fetching.
    Returns:
        None
    """

    @server.list_resources()
    async def list_resources() -> list[Resource]:
        """
        Advertise static resource URIs to the MCP host.
        Returns:
            list[Resource]: A list of Resource objects representing available data endpoints.
        """
        return [
            Resource(
                uri="azdo://current-sprint",
                name="Current Sprint Details",
                description="Current sprint metadata, dates, story points, and team capacity.",
                mimeType="application/json",
            ),
            Resource(
                uri="azdo://sprint-workitems",
                name="Sprint Work Items",
                description="All work items in the current sprint with status and ownership.",
                mimeType="application/json",
            ),
            Resource(
                uri="azdo://sprint-blocked",
                name="Blocked Work Items",
                description="Blocked work items in the current sprint.",
                mimeType="application/json",
            ),
            Resource(
                uri="azdo://sprint-all",
                name="Full Sprint Dashboard",
                description="Combined sprint metadata, all work items, and blocked items in one call.",
                mimeType="application/json",
            ),
        ]

    @server.list_resource_templates()
    async def list_resource_templates() -> list[ResourceTemplate]:
        """
        Advertise dynamic resource URI templates to the MCP host.
        Returns:
            list[ResourceTemplate]: A list of resource templates with URI patterns."""
        return [
            ResourceTemplate(
                uriTemplate="azdo://workitem-{id}",
                name="Work Item Detail",
                description="Full detail of a single work item by ID.",
                mimeType="application/json",
            )
        ]

    @server.read_resource()
    async def read_resource(uri: Any) -> list[_ResourceContent]:
        """
        Dispatch resource reads by URI pattern.
        Args:
            uri: The URI of the resource being requested.
        Returns:
            list[_ResourceContent]: A list containing the requested resource content.
        """
        uri_str = str(uri).rstrip("/")

        try:
            if uri_str == "azdo://current-sprint":
                return [_json_resource(await _read_current_sprint(client))]

            if uri_str == "azdo://sprint-workitems":
                return [_json_resource(await _read_sprint_workitems(client))]

            if uri_str == "azdo://sprint-blocked":
                return [_json_resource(await _read_blocked_items(client))]

            if uri_str == "azdo://sprint-all":
                sprint, workitems, blocked = await asyncio.gather(
                    _read_current_sprint(client),
                    _read_sprint_workitems(client),
                    _read_blocked_items(client),
                )
                return [_json_resource({
                    "sprint": sprint,
                    "workItems": workitems,
                    "blocked": blocked,
                })]
            if uri_str.startswith("azdo://workitem-"):
                raw_id = uri_str.split("azdo://workitem-", 1)[1].rstrip("/")
                if not raw_id.isdigit():
                    return [_json_resource({"error": f"Invalid work item ID: {raw_id!r}"})]
                return [_json_resource(await _read_work_item_detail(client, int(raw_id)))]
            return [_json_resource({"error": f"Unknown resource URI: {uri_str}"})]

        except AzureDevOpsError as exc:
            print(f"[azdo] AzureDevOpsError: {exc} (status={exc.status_code})", file=sys.stderr)
            return [
                _json_resource(
                    {
                        "error": str(exc),
                        "statusCode": exc.status_code,
                        "resource": uri_str,
                    },
                )
            ]
        except Exception as exc:
            print(f"[azdo] Unexpected error: {type(exc).__name__}: {exc}", file=sys.stderr)
            return [
                _json_resource(
                    {
                        "error": f"{type(exc).__name__}: {exc}",
                        "resource": uri_str,
                    },
                )
            ]

class _ResourceContent:
    """Helper class to represent resource content with MIME type."""
    def __init__(self, content: str, mime_type: str = "application/json"):
        self.content = content
        self.mime_type = mime_type

def _json_resource(data: Any) -> "_ResourceContent":
    """
    Convert a Python object to a JSON string wrapped in a _ResourceContent.
    Args:
        data: The Python object to serialize to JSON.
    Returns:
        _ResourceContent: The resource content with the JSON string and MIME type.
    """
    return _ResourceContent(
        content=json.dumps(data, indent=2, default=str),
        mime_type="application/json",
    )

async def _read_current_sprint(client: AzureDevOpsClient) -> dict:
    """
    Fetch current sprint and team capacity with correct total calculation.
    Args:
        client: An instance of AzureDevOpsClient to fetch data.
    Returns:
        dict: Contains iteration metadata, story points, and team capacity details.
    """
    iteration = await client.get_current_iteration()
    iteration_id = iteration["id"]
    iteration_path = iteration.get("path", "")

    work_item_ids = await client.get_iteration_work_items(iteration_id)

    story_points_total = 0
    story_points_done = 0

    if work_item_ids:
        items = await client.get_work_items_batch(
            work_item_ids,
            fields=[
                "System.Id",
                "System.State",
                "System.WorkItemType",
                "Microsoft.VSTS.Scheduling.StoryPoints",
            ],
        )

        for item in items:
            fields = item.get("fields", {})
            wi_type = fields.get("System.WorkItemType", "")

            if wi_type in ("User Story", "Product Backlog Item", "Feature"):
                pts = fields.get("Microsoft.VSTS.Scheduling.StoryPoints") or 0
                story_points_total += pts

                if fields.get("System.State") in ("Done", "Closed", "Resolved"):
                    story_points_done += pts

    try:
        capacity_data = await client.get_team_capacity(iteration_id)
    except AzureDevOpsError as exc:
        print(f"[azdo] capacity fetch failed (non-fatal): {exc}", file=sys.stderr)
        capacity_data = {"value": []}

    start = iteration.get("attributes", {}).get("startDate")
    end = iteration.get("attributes", {}).get("finishDate")

    def get_working_days(start, end):
        """
        Calculate working days between two dates, excluding weekends.
        Args:
            start (str): The start date in ISO format.
            end (str): The end date in ISO format.
        Returns:
            int: The number of working days between the two dates.
        """
        if not start or not end:
            return 0

        start_dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
        end_dt = datetime.fromisoformat(end.replace("Z", "+00:00"))

        days = 0
        current = start_dt
        while current <= end_dt:
            if current.weekday() < 5:
                days += 1
            current += timedelta(days=1)

        return days

    working_days = get_working_days(start, end)

    total_capacity = 0
    member_capacity = []
    members = capacity_data.get("value")

    if not members:
        members = capacity_data.get("teamMembers", [])

    for member in members:
        team_member = member.get("teamMember", {})
        activities = member.get("activities", [])

        if not activities:
            capacity = member.get("capacityPerDay", 0)
            if capacity:
                activities = [{"capacityPerDay": capacity}]

        capacity_per_day = sum(a.get("capacityPerDay", 0) for a in activities)

        days_off_raw = member.get("daysOff", [])
        if isinstance(days_off_raw, dict):
            days_off = days_off_raw.get("daysOff", [])
        else:
            days_off = days_off_raw
        days_off_count = 0

        for d in days_off:
            start_off = datetime.fromisoformat(d["start"].replace("Z", "+00:00"))
            end_off = datetime.fromisoformat(d["end"].replace("Z", "+00:00"))

            current = start_off
            while current <= end_off:
                if current.weekday() < 5:
                    days_off_count += 1
                current += timedelta(days=1)

        effective_days = max(0, working_days - days_off_count)

        member_total = capacity_per_day * effective_days
        total_capacity += member_total

        member_capacity.append(
            {
                "displayName": team_member.get("displayName", "Unknown"),
                "capacityPerDay": capacity_per_day
            }
        )

    days_remaining = client.days_since(end) * -1 if end else 0

    return {
        "id": iteration_id,
        "name": iteration.get("name"),
        "iterationPath": iteration_path,
        "startDate": start,
        "endDate": end,
        "workingDays": working_days,
        "daysRemaining": days_remaining,
        "totalStoryPoints": story_points_total,
        "completedStoryPoints": story_points_done,
        "completionPercent": round(
            (story_points_done / story_points_total * 100)
            if story_points_total else 0,
            1,
        ),
        "workItemCount": len(work_item_ids),
        "teamCapacity": {
            "totalCapacityHours": total_capacity,
            "members": member_capacity,
        },
    }

async def _read_sprint_workitems(client: AzureDevOpsClient) -> dict:
    """
    Fetch all work items in the current sprint.
    Args:
        client: An instance of AzureDevOpsClient to fetch data.
    Returns:
        dict: Contains iteration name, count of work items, and list of work items with details.
    """
    iteration = await client.get_current_iteration()
    iteration_id = iteration["id"]
    work_item_ids = await client.get_iteration_work_items(iteration_id)

    if not work_item_ids:
        return {
            "iterationName": iteration.get("name"),
            "workItemCount": 0,
            "workItems": [],
        }

    raw_items = await client.get_work_items_batch(work_item_ids)
    work_items = []

    for item in raw_items:
        fields = item.get("fields", {})
        work_items.append(
            {
                "id": item.get("id"),
                "url": item.get("url"),
                "Title": fields.get("System.Title"),
                "State": fields.get("System.State"),
                "WorkItemType": fields.get("System.WorkItemType"),
                "AssignedTo": client.extract_display_name(
                    fields.get("System.AssignedTo")
                ),
                "Tags": fields.get("System.Tags", ""),
                "Priority": fields.get(
                    "Microsoft.VSTS.Common.Priority"
                ),
                "StoryPoints": fields.get(
                    "Microsoft.VSTS.Scheduling.StoryPoints"
                ),
                "ChangedDate": fields.get("System.ChangedDate"),
                "IterationPath": fields.get("System.IterationPath"),
            }
        )

    return {
        "iterationName": iteration.get("name"),
        "iterationPath": iteration.get("path"),
        "workItemCount": len(work_items),
        "workItems": work_items,
    }

async def _read_blocked_items(client: AzureDevOpsClient) -> dict:
    """
    Return blocked work items based on 'Blocked' TAG.
    Args:
        client: An instance of AzureDevOpsClient to fetch data.
    Returns:
        dict: Contains iteration name, count of blocked items, and list of blocked items with details.
    """

    iteration = await client.get_current_iteration()
    iteration_path = iteration.get("path", "")
    blocked_ids = await client.get_blocked_work_items(iteration_path)

    if not blocked_ids:
        return {
            "iterationName": iteration.get("name"),
            "blockedCount": 0,
            "blockedItems": [],
        }

    raw_items = await client.get_work_items_batch(blocked_ids)

    blocked_items = []

    for item in raw_items:
        fields = item.get("fields", {})

        blocked_items.append(
            {
                "id": item.get("id"),
                "System.Title": fields.get("System.Title"),
                "System.WorkItemType": fields.get("System.WorkItemType"),
                "System.AssignedTo": client.extract_display_name(
                    fields.get("System.AssignedTo")
                ),
                "System.ChangedDate": fields.get("System.ChangedDate")
            }
        )

    return {
        "iterationName": iteration.get("name"),
        "blockedCount": len(blocked_items),
        "blockedItems": blocked_items,
    }
    
async def _read_work_item_detail(client: AzureDevOpsClient, work_item_id: int) -> dict:
    """
    Return full detail for a single work item.
    Args:
        client: An instance of AzureDevOpsClient to fetch data.
        work_item_id: The ID of the work item to fetch.
    Returns:
        dict: Contains all relevant fields and metadata for the specified work item.
    """
    item = await client.get_work_item(work_item_id)
    fields = item.get("fields", {})
    
    relations = []
    for rel in item.get("relations", []):
        url = rel.get("url", "")
        relations.append(
            {
                "relationType": rel.get("rel", ""),
                "relatedWorkItemId": url.split("/")[-1] if url else None,
                "url": url,
                "attributes": rel.get("attributes", {}),
            }
        )

    return {
        "id": item.get("id"),
        "url": item.get("url"),
        "Title": fields.get("System.Title"),
        "State": fields.get("System.State"),
        "WorkItemType": fields.get("System.WorkItemType"),
        "AssignedTo": client.extract_display_name(
            fields.get("System.AssignedTo")
        ),
        "CreatedBy": client.extract_display_name(fields.get("System.CreatedBy")),
        "CreatedDate": fields.get("System.CreatedDate"),
        "ChangedDate": fields.get("System.ChangedDate"),
        "IterationPath": fields.get("System.IterationPath"),
        "AreaPath": fields.get("System.AreaPath"),
        "Tags": fields.get("System.Tags", ""),
        "AcceptanceCriteria": fields.get(
            "Microsoft.VSTS.Common.AcceptanceCriteria"
        ),
        "Priority": fields.get(
            "Microsoft.VSTS.Common.Priority"
        ),
        "StoryPoints": fields.get(
            "Microsoft.VSTS.Scheduling.StoryPoints"
        ),
        "daysSinceUpdate": client.days_since(fields.get("System.ChangedDate")),
    }