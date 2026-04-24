"""
Azure DevOps REST API Client
Wraps all Azure DevOps API calls needed by the MCP server.
"""

import base64
import os
from datetime import datetime, timezone
from typing import Any, Optional
import httpx
from dotenv import load_dotenv

load_dotenv()

class AzureDevOpsError(Exception):
    """Raised when Azure DevOps API returns an error."""
    def __init__(self, message: str, status_code: int = 0):
        super().__init__(message)
        self.status_code = status_code


class AzureDevOpsClient:
    """
    Client for Azure DevOps REST API.

    Handles authentication, base URL construction, and all
    sprint/work-item API calls needed by the MCP server.
    """

    BASE_URL = "https://dev.azure.com"
    VSAEX_URL = "https://vsaex.dev.azure.com"

    def __init__(
        self,
        organization: Optional[str] = None,
        project: Optional[str] = None,
        team: Optional[str] = None,
        pat: Optional[str] = None,
    ):
        self.organization = organization or os.getenv("AZDO_ORGANIZATION", "")
        self.project = project or os.getenv("AZDO_PROJECT", "")
        self.team = team or os.getenv("AZDO_TEAM", "")
        self.area_path = os.getenv("AZDO_AREA_PATH", f"{self.project}\\{self.team}")
        pat_token = pat or os.getenv("AZDO_PAT", "")

        if not pat_token:
            raise AzureDevOpsError(
                "AZDO_PAT environment variable is required. "
                "Create a PAT at: https://dev.azure.com/{org}/_usersSettings/tokens"
            )

        # Azure DevOps uses Basic auth with PAT as password
        token = base64.b64encode(f":{pat_token}".encode()).decode()
        self._headers = {
            "Authorization": f"Basic {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _org_url(self, path: str) -> str:
        """Construct a URL for organization-level API endpoints."""
        return f"{self.BASE_URL}/{self.organization}/{self.project}/_apis/{path}"

    def _team_url(self, path: str) -> str:
        """Construct a URL for team-level API endpoints."""
        return f"{self.BASE_URL}/{self.organization}/{self.project}/{self.team}/_apis/{path}"

    async def _get(self, url: str, params: Optional[dict] = None) -> Any:
        """
        Make an authenticated GET request to the Azure DevOps API.
        Args:
            url (str): The full URL to send the GET request to.
            params (Optional[dict]): Query parameters to include in the request.
        Returns:
            Any: The parsed JSON response from the API.
        """
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.get(url, headers=self._headers, params=params)
            if response.status_code == 401:
                raise AzureDevOpsError(
                    "Authentication failed. Check your AZDO_PAT token.", 401
                )
            if response.status_code == 404:
                raise AzureDevOpsError(
                    f"Resource not found: {url}", 404
                )
            if not response.is_success:
                raise AzureDevOpsError(
                    f"Azure DevOps API error {response.status_code}: {response.text}",
                    response.status_code,
                )
            return response.json()

    async def _post(self, url: str, body: dict, params: Optional[dict] = None) -> Any:
        """Make an authenticated POST request to the Azure DevOps API."""
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                url, headers=self._headers, json=body, params=params
            )
            if not response.is_success:
                raise AzureDevOpsError(
                    f"Azure DevOps API error {response.status_code}: {response.text}",
                    response.status_code,
                )
            return response.json()

    async def _patch(self, url: str, body: list, params: Optional[dict] = None) -> Any:
        """PATCH with JSON Patch content type (used for work item updates)."""
        headers = {**self._headers, "Content-Type": "application/json-patch+json"}
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.patch(
                url, headers=headers, json=body, params=params
            )
            if not response.is_success:
                raise AzureDevOpsError(
                    f"Azure DevOps API error {response.status_code}: {response.text}",
                    response.status_code,
                )
            return response.json()

    # ─── Sprint / Iteration APIs ─────────────────────────────────────────────

    async def get_current_iteration(self) -> dict:
        """
        Returns the current sprint/iteration for the configured team.
        Endpoint: GET /{org}/{project}/{team}/_apis/work/teamsettings/iterations?$timeframe=current
        """
        url = self._team_url("work/teamsettings/iterations")
        data = await self._get(url, params={"$timeframe": "current", "api-version": "7.0"})
        iterations = data.get("value", [])
        if not iterations:
            raise AzureDevOpsError(
                "No current iteration found. Check your team/project configuration."
            )
        return iterations[0]

    async def get_child_ids(self, work_item_id: int) -> list[int]:
        """
        Return direct child work item IDs by inspecting the 'relations' field.
        Hierarchy-Forward = parent→child link in Azure DevOps.
        """
        item = await self.get_work_item(work_item_id)
        relations = item.get("relations") or []
        child_ids = []
        for rel in relations:
            if rel.get("rel") == "System.LinkTypes.Hierarchy-Forward":
                # URL format: .../workItems/1234
                url = rel.get("url", "")
                child_id = url.rstrip("/").split("/")[-1]
                if child_id.isdigit():
                    child_ids.append(int(child_id))
        return child_ids

    async def get_iteration_by_path(self, iteration_path: str) -> dict:
        """Fetch a specific iteration by its path."""
        url = self._team_url("work/teamsettings/iterations")
        data = await self._get(url, params={"api-version": "7.0"})
        for it in data.get("value", []):
            if it.get("path", "").lower() == iteration_path.lower():
                return it
        raise AzureDevOpsError(f"Iteration not found: {iteration_path}")

    async def resolve_iteration_path(self, sprint_name_or_path: str) -> str:
        """
        Accept either a full path ('Cognine-AI-Practice\\Sprint 7')
        or a bare sprint name ('Sprint 7') and return the full path.
        Raises AzureDevOpsError if no match is found.
        """
        if "\\" in sprint_name_or_path:
            return sprint_name_or_path  # already a full path, pass through

        url = self._team_url("work/teamsettings/iterations")
        data = await self._get(url, params={"api-version": "7.0"})

        for it in data.get("value", []):
            if it.get("name", "").lower() == sprint_name_or_path.lower():
                return it["path"]   # e.g. 'Cognine-AI-Practice\Sprint 7'

        raise AzureDevOpsError(
            f"Sprint '{sprint_name_or_path}' not found. "
            f"Available sprints: "
            + ", ".join(it.get("name", "") for it in data.get("value", []))
        )
    async def get_team_capacity(self, iteration_id: str) -> dict:
        """
        Returns capacity for all team members in the given iteration.
        Endpoint: GET /{org}/{project}/{team}/_apis/work/teamsettings/iterations/{iterationId}/capacities
        """
        url = self._team_url(
            f"work/teamsettings/iterations/{iteration_id}/capacities"
        )
        return await self._get(url, params={"api-version": "7.0"})

    async def get_iteration_work_items(self, iteration_id: str) -> list[int]:
        """
        Returns work item IDs in a sprint iteration.
        Endpoint: GET /{org}/{project}/{team}/_apis/work/teamsettings/iterations/{iterationId}/workitems
        """
        url = self._team_url(
            f"work/teamsettings/iterations/{iteration_id}/workitems"
        )
        data = await self._get(url, params={"api-version": "7.0"})
        work_items = data.get("workItemRelations", [])
        return [
            wi["target"]["id"]
            for wi in work_items
            if wi.get("target") and wi["target"].get("id")
        ]

    # ─── Work Item APIs ──────────────────────────────────────────────────────

    async def get_work_items_batch(self, ids: list[int], fields: Optional[list[str]] = None) -> list[dict]:
        """
        Fetch multiple work items in one call (max 200).
        Endpoint: POST /{org}/{project}/_apis/wit/workitemsbatch
        """
        if not ids:
            return []

        default_fields = [
            "System.Id",
            "System.Title",
            "System.State",
            "System.AssignedTo",
            "System.WorkItemType",
            "System.Tags",
            "System.CreatedDate",
            "System.ChangedDate",
            "Microsoft.VSTS.Common.Priority",
            "Microsoft.VSTS.Scheduling.StoryPoints",
            "System.Description",
            "Microsoft.VSTS.Common.AcceptanceCriteria",
            "System.IterationPath",
            "System.AreaPath",
            "System.Reason",
            "Microsoft.VSTS.Common.Activity",
            "Microsoft.VSTS.Scheduling.CompletedWork",
        ]

        url = self._org_url("wit/workitemsbatch")
        body = {
            "ids": ids[:200],
            "fields": fields or default_fields,
        }
        data = await self._post(url, body, params={"api-version": "7.0"})
        return data.get("value", [])

    async def get_work_item(self, work_item_id: int) -> dict:
        """
        Fetch full detail of a single work item including relations and history.
        Endpoint: GET /{org}/{project}/_apis/wit/workitems/{id}?$expand=all
        """
        url = self._org_url(f"wit/workitems/{work_item_id}")
        return await self._get(
            url, params={"$expand": "all", "api-version": "7.0"}
        )

    async def get_work_item_comments(self, work_item_id: int) -> dict:
        """Fetch comments/history for a work item."""
        url = self._org_url(f"wit/workitems/{work_item_id}/comments")
        return await self._get(url, params={"api-version": "7.0-preview.3"})

    async def get_work_item_updates(self, work_item_id: int) -> dict:
        """Fetch revision history for a work item."""
        url = self._org_url(f"wit/workitems/{work_item_id}/updates")
        return await self._get(url, params={"api-version": "7.0"})

    async def add_comment_to_work_item(
        self, work_item_id: int, comment_text: str
    ) -> dict:
        """
        Add a comment (discussion entry) to a work item.
        Endpoint: POST /{org}/{project}/_apis/wit/workitems/{id}/comments
        """
        url = self._org_url(f"wit/workitems/{work_item_id}/comments")
        body = {"text": comment_text}
        return await self._post(url, body, params={"api-version": "7.0-preview.3"})

    async def update_work_item_field(
        self, work_item_id: int, field_path: str, value: Any
    ) -> dict:
        """
        Update a single field on a work item using JSON Patch.
        Endpoint: PATCH /{org}/{project}/_apis/wit/workitems/{id}
        """
        url = self._org_url(f"wit/workitems/{work_item_id}")
        patch_body = [{"op": "add", "path": f"/fields/{field_path}", "value": value}]
        return await self._patch(url, patch_body, params={"api-version": "7.0"})

    # ─── WIQL Query APIs ─────────────────────────────────────────────────────

    async def run_wiql_query(self, wiql: str) -> list[int]:
        """
        Execute a WIQL query and return matching work item IDs.
        Endpoint: POST /{org}/{project}/_apis/wit/wiql
        """
        url = self._org_url("wit/wiql")
        body = {"query": wiql}
        data = await self._post(url, body, params={"api-version": "7.0"})
        return [wi["id"] for wi in data.get("workItems", [])]

    async def get_blocked_work_items(self, iteration_path: Optional[str] = None) -> list[int]:
        """
        Return work item IDs that are marked as Blocked using TAG.
        """

        iter_clause = ""
        if iteration_path:
            safe_path = iteration_path.replace("'", "''")
            iter_clause = f"AND [System.IterationPath] = '{safe_path}'"

        wiql = f"""
        SELECT [System.Id]
        FROM WorkItems
        WHERE [System.TeamProject] = '{self.project}'
        {iter_clause}
        """

        # Step 1: Get all work item IDs
        ids = await self.run_wiql_query(wiql)

        if not ids:
            return []

        # Step 2: Fetch Tags
        items = await self.get_work_items_batch(
            ids,
            fields=[
                "System.Id",
                "System.Tags"
            ]
        )

        # Step 3: Filter ONLY by Tag
        blocked_ids = [
            item["id"]
            for item in items
            if "Blocked" in (item.get("fields", {}).get("System.Tags") or "")
        ]

        return blocked_ids
    async def get_stale_in_progress_items(self, iteration_path: Optional[str] = None, days: int = 3) -> list[int]:
        """
        Find work items 'In Progress' with no updates in the last N days.
        Always scoped to a specific sprint (current if not provided).
        """

        if iteration_path:
            iteration = await self.get_iteration_by_path(iteration_path)
        else:
            iteration = await self.get_current_iteration()

        iteration_path = iteration.get("path")
        safe_path = iteration_path.replace("'", "''")

        wiql = f"""
        SELECT [System.Id]
        FROM WorkItems
        WHERE [System.TeamProject] = '{self.project}'
        AND [System.IterationPath] = '{safe_path}'
        AND [System.State] IN ('Active', 'In Progress', 'In Development')
        AND [System.ChangedDate] < @Today - {days}
        ORDER BY [System.ChangedDate] ASC
        """

        return await self.run_wiql_query(wiql)

    async def delete_work_item(self, work_item_id: int) -> None:
        """
        Delete a work item (soft delete).
        Endpoint: DELETE /wit/workitems/{id}
        """
        url = self._org_url(f"wit/workitems/{work_item_id}")

        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.delete(
                url,
                headers=self._headers,
                params={"api-version": "7.0"}
            )

            if not response.is_success:
                raise AzureDevOpsError(
                    f"Delete failed {response.status_code}: {response.text}",
                    response.status_code,
                )

    async def create_work_item(
        self,
        work_item_type: str,
        title: str,
        description: str = "",
        assigned_to: Optional[str] = None,
        parent_id: Optional[int] = None,
        iteration_path: Optional[str] = None,
    ) -> dict:
        """
        Create a work item (Task/Bug) optionally under a parent (PBI).
        Endpoint: POST /wit/workitems/${type}
        """

        url = self._org_url(f"wit/workitems/${work_item_type}")

        headers = {
            **self._headers,
            "Content-Type": "application/json-patch+json"
        }

        patch_body = [
            {"op": "add", "path": "/fields/System.Title", "value": title},

            # ✅ ADD THIS
            {
                "op": "add",
                "path": "/fields/System.AreaPath",
                "value": self.area_path
            }
        ]
        
        if iteration_path:
            patch_body.append({
                "op": "add",
                "path": "/fields/System.IterationPath",
                "value": iteration_path
            })

        if description:
            patch_body.append({
                "op": "add",
                "path": "/fields/System.Description",
                "value": description
            })

        if assigned_to:
            patch_body.append({
                "op": "add",
                "path": "/fields/System.AssignedTo",
                "value": assigned_to
            })

        if parent_id:
            patch_body.append({
                "op": "add",
                "path": "/relations/-",
                "value": {
                    "rel": "System.LinkTypes.Hierarchy-Reverse",
                    "url": f"https://dev.azure.com/{self.organization}/{self.project}/_apis/wit/workItems/{parent_id}"
                }
            })

        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                url,
                headers=headers,
                json=patch_body,
                params={"api-version": "7.0"}
            )

            if not response.is_success:
                raise AzureDevOpsError(
                    f"Create failed {response.status_code}: {response.text}",
                    response.status_code,
                )

            return response.json()

    @staticmethod
    def days_since(date_str: Optional[str]) -> int:
        """Calculate days since an ISO date string."""
        if not date_str:
            return 0
        try:
            dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
            delta = datetime.now(timezone.utc) - dt
            return max(0, delta.days)
        except Exception:
            return 0

    @staticmethod
    def extract_display_name(assigned_to_field: Any) -> str:
        """Extract display name from an AssignedTo field (can be dict or str)."""
        if isinstance(assigned_to_field, dict):
            return assigned_to_field.get("displayName", "Unassigned")
        return str(assigned_to_field) if assigned_to_field else "Unassigned"