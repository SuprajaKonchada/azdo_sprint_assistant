"""
Tests for sprint insight generation (pure logic, no network) +
Comprehensive tests for all tools in azdo_sprint_assistant.
"""
import pytest
import json
from unittest.mock import AsyncMock, MagicMock, patch, ANY
from datetime import datetime, timezone, timedelta

from src.azdo_sprint_assistant.tools import (
    _generate_sprint_insight,
    _get_sprint_summary,
    _find_blockers,
    _log_standup_update,
    _create_work_item,
    _delete_work_item,
    _assign_work_item,
    _move_to_in_progress,
    _move_to_done,
    _create_pbi,
)
from src.azdo_sprint_assistant.azdo_client import AzureDevOpsError

def make_client(overrides: dict | None = None) -> MagicMock:
    """Return a fully-stubbed AzureDevOpsClient mock."""
    client = MagicMock()
    client.get_current_iteration = AsyncMock(return_value=_default_iteration())
    client.get_iteration_by_path = AsyncMock(return_value=_default_iteration())
    client.get_iteration_work_items = AsyncMock(return_value=[1, 2])
    client.get_work_items_batch = AsyncMock(return_value=_default_work_items())
    client.get_blocked_work_items = AsyncMock(return_value=[10])
    client.get_work_item = AsyncMock(return_value=_default_single_item())
    client.add_comment_to_work_item = AsyncMock(
        return_value={"id": 99, "url": "https://dev.azure.com/comment/99"}
    )
    client.update_work_item_field = AsyncMock(return_value=None)
    client.create_work_item = AsyncMock(return_value={"id": 200})
    client.delete_work_item = AsyncMock(return_value=None)
    client.get_child_ids = AsyncMock(return_value=[])
    client.resolve_iteration_path = AsyncMock(
        return_value="Cognine-AI-Practice\\Sprint 7"
    )
    client.extract_display_name = MagicMock(side_effect=_extract_display_name_helper)
    client.days_since = MagicMock(return_value=0)
    client.area_path = "Cognine-AI-Practice"
    client._org_url = MagicMock(
        return_value="https://dev.azure.com/org/project/_apis/wit/workitems/$User Story"
    )
    client._headers = {"Authorization": "Basic xxx"}

    if overrides:
        for attr, val in overrides.items():
            setattr(client, attr, val)
    return client


def _extract_display_name_helper(val):
    if isinstance(val, dict):
        return val.get("displayName", "")
    return val or ""

def _default_iteration() -> dict:
    future = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat()
    return {
        "id": "iter-1",
        "name": "Sprint 7",
        "path": "Cognine-AI-Practice\\Sprint 7",
        "attributes": {
            "startDate": "2025-01-01T00:00:00Z",
            "finishDate": future,
        },
    }

def _default_work_items() -> list[dict]:
    return [
        {
            "id": 1,
            "url": "https://dev.azure.com/wi/1",
            "fields": {
                "System.Title": "Feature A",
                "System.WorkItemType": "User Story",
                "System.State": "Done",
                "System.AssignedTo": {"displayName": "Alice"},
                "System.ChangedDate": "2025-01-10T00:00:00Z",
                "System.Tags": "",
                "Microsoft.VSTS.Scheduling.StoryPoints": 5,
                "Microsoft.VSTS.Common.Priority": 2,
                "System.Description": "desc",
            },
        },
        {
            "id": 2,
            "url": "https://dev.azure.com/wi/2",
            "fields": {
                "System.Title": "Feature B",
                "System.WorkItemType": "User Story",
                "System.State": "Active",
                "System.AssignedTo": {"displayName": "Bob"},
                "System.ChangedDate": "2025-01-12T00:00:00Z",
                "System.Tags": "Blocked",
                "Microsoft.VSTS.Scheduling.StoryPoints": 3,
                "Microsoft.VSTS.Common.Priority": 1,
                "System.Description": "desc b",
            },
        },
    ]

def _default_single_item(
    wi_type: str = "Task",
    title: str = "My Task",
    state: str = "New",
    tags: str = "",
    iteration: str = "Cognine-AI-Practice\\Sprint 7",
) -> dict:
    return {
        "id": 42,
        "url": "https://dev.azure.com/wi/42",
        "fields": {
            "System.Title": title,
            "System.WorkItemType": wi_type,
            "System.State": state,
            "System.Tags": tags,
            "System.IterationPath": iteration,
            "System.ChangedDate": "2025-01-10T00:00:00Z",
        },
    }

class TestSprintInsight:
    def test_on_track_message(self):
        result = _generate_sprint_insight(85.0, 2, 0, {"Done": 10, "Active": 2})
        assert "on track" in result.lower()

    def test_at_risk_message(self):
        result = _generate_sprint_insight(55.0, 3, 2, {"Active": 5})
        assert "behind" in result.lower() or "risk" in result.lower() or "slightly" in result.lower()

    def test_behind_message(self):
        result = _generate_sprint_insight(20.0, 4, 5, {"New": 8})
        assert "miss" in result.lower() or "only" in result.lower()

    def test_at_risk_items_mentioned(self):
        result = _generate_sprint_insight(70.0, 3, 4, {})
        assert "4" in result

    def test_not_started_mentioned_when_many(self):
        result = _generate_sprint_insight(60.0, 3, 0, {"New": 6, "To Do": 2})
        assert "8" in result or "haven't been started" in result

    def test_not_started_threshold_exactly_3_not_mentioned(self):
        result = _generate_sprint_insight(70.0, 3, 0, {"New": 2, "To Do": 1})
        assert "haven't been started" not in result

    def test_zero_at_risk_not_mentioned(self):
        result = _generate_sprint_insight(85.0, 2, 0, {})
        assert "stalled" not in result

    def test_exact_80_percent_on_track(self):
        result = _generate_sprint_insight(80.0, 1, 0, {})
        assert "on track" in result.lower()

    def test_returns_non_empty_string(self):
        result = _generate_sprint_insight(50.0, 5, 2, {"New": 4})
        assert isinstance(result, str) and len(result) > 0

class TestGetSprintSummary:
    @pytest.mark.asyncio
    async def test_uses_current_iteration_when_no_path(self):
        client = make_client()
        await _get_sprint_summary(client, {})
        client.get_current_iteration.assert_called_once()
        client.get_iteration_by_path.assert_not_called()

    @pytest.mark.asyncio
    async def test_uses_iteration_by_path_when_given(self):
        client = make_client()
        await _get_sprint_summary(
            client, {"iteration_path": "Cognine-AI-Practice\\Sprint 7"}
        )
        client.get_iteration_by_path.assert_called_once_with(
            "Cognine-AI-Practice\\Sprint 7"
        )

    @pytest.mark.asyncio
    async def test_returns_no_items_summary_when_empty(self):
        client = make_client(
            {"get_iteration_work_items": AsyncMock(return_value=[])}
        )
        result = await _get_sprint_summary(client, {})
        assert result["workItemCount"] == 0
        assert "No work items" in result["summary"]

    @pytest.mark.asyncio
    async def test_story_points_aggregated(self):
        client = make_client()
        result = await _get_sprint_summary(client, {})
        prog = result["progressSummary"]
        assert prog["totalStoryPoints"] == 8
        assert prog["completedStoryPoints"] == 5

    @pytest.mark.asyncio
    async def test_completion_percent_calculated(self):
        client = make_client()
        result = await _get_sprint_summary(client, {})
        assert result["progressSummary"]["completionPercent"] == 62.5

    @pytest.mark.asyncio
    async def test_state_breakdown_contains_active_and_done(self):
        client = make_client()
        result = await _get_sprint_summary(client, {})
        assert "Done" in result["stateBreakdown"]
        assert "Active" in result["stateBreakdown"]

    @pytest.mark.asyncio
    async def test_unestimated_items_listed(self):
        items = _default_work_items()
        items[0]["fields"]["Microsoft.VSTS.Scheduling.StoryPoints"] = None
        client = make_client(
            {"get_work_items_batch": AsyncMock(return_value=items)}
        )
        result = await _get_sprint_summary(client, {})
        assert len(result["unestimatedItems"]) >= 1

    @pytest.mark.asyncio
    async def test_items_at_risk_flagged_for_stale(self):
        client = make_client({"days_since": MagicMock(return_value=3)})
        result = await _get_sprint_summary(client, {})
        ids = [i["id"] for i in result["itemsAtRisk"]]
        assert 2 in ids

    @pytest.mark.asyncio
    async def test_burndown_on_track(self):
        items = [{
            "id": 1,
            "fields": {
                "System.Title": "X",
                "System.WorkItemType": "User Story",
                "System.State": "Done",
                "System.AssignedTo": None,
                "System.ChangedDate": "2025-01-10T00:00:00Z",
                "System.Tags": "",
                "Microsoft.VSTS.Scheduling.StoryPoints": 10,
                "System.Description": "",
            },
        }]
        client = make_client({"get_work_items_batch": AsyncMock(return_value=items)})
        result = await _get_sprint_summary(client, {})
        assert "ON TRACK" in result["progressSummary"]["burndownStatus"]

    @pytest.mark.asyncio
    async def test_burndown_behind(self):
        items = [{
            "id": 1,
            "fields": {
                "System.Title": "X",
                "System.WorkItemType": "User Story",
                "System.State": "Active",
                "System.AssignedTo": None,
                "System.ChangedDate": "2025-01-10T00:00:00Z",
                "System.Tags": "",
                "Microsoft.VSTS.Scheduling.StoryPoints": 10,
                "System.Description": "",
            },
        }]
        client = make_client({"get_work_items_batch": AsyncMock(return_value=items)})
        result = await _get_sprint_summary(client, {})
        assert "BEHIND" in result["progressSummary"]["burndownStatus"]

    @pytest.mark.asyncio
    async def test_ai_insight_present(self):
        client = make_client()
        result = await _get_sprint_summary(client, {})
        assert "aiInsight" in result
        assert isinstance(result["aiInsight"], str)

    @pytest.mark.asyncio
    async def test_end_date_present(self):
        client = make_client()
        result = await _get_sprint_summary(client, {})
        assert result.get("endDate") is not None

class TestFindBlockers:
    def _blocked_item(self, **overrides) -> dict:
        fields = {
            "System.Title": "Blocked Task",
            "System.WorkItemType": "Task",
            "System.State": "Active",
            "System.AssignedTo": {"displayName": "Alice"},
            "System.ChangedDate": "2025-01-10T00:00:00Z",
            "System.Tags": "Blocked",
            "System.Description": "",
            "Microsoft.VSTS.Scheduling.StoryPoints": 3,
            "Microsoft.VSTS.Common.Priority": 2,
        }
        fields.update(overrides)
        return {"id": 10, "url": "https://x", "fields": fields}

    @pytest.mark.asyncio
    async def test_no_blockers_returns_friendly_message(self):
        client = make_client(
            {"get_blocked_work_items": AsyncMock(return_value=[])}
        )
        result = await _find_blockers(client, {})
        assert result["blockedCount"] == 0
        assert "No blocked" in result["message"]

    @pytest.mark.asyncio
    async def test_returns_blocked_items(self):
        client = make_client()
        client.get_work_items_batch = AsyncMock(return_value=[self._blocked_item()])
        result = await _find_blockers(client, {})
        assert result["blockedCount"] == 1
        assert result["blockers"][0]["id"] == 10

    @pytest.mark.asyncio
    async def test_filter_by_assigned_to_matches(self):
        client = make_client()
        client.get_work_items_batch = AsyncMock(return_value=[self._blocked_item()])
        result = await _find_blockers(client, {"assigned_to": "alice"})
        assert result["blockedCount"] == 1

    @pytest.mark.asyncio
    async def test_filter_by_assigned_to_no_match(self):
        client = make_client()
        client.get_work_items_batch = AsyncMock(return_value=[self._blocked_item()])
        result = await _find_blockers(client, {"assigned_to": "charlie"})
        assert result["blockedCount"] == 0

    @pytest.mark.asyncio
    async def test_filter_by_priority_matches(self):
        client = make_client()
        client.get_work_items_batch = AsyncMock(return_value=[self._blocked_item()])
        result = await _find_blockers(client, {"priority": 2})
        assert result["blockedCount"] == 1

    @pytest.mark.asyncio
    async def test_filter_by_priority_no_match(self):
        client = make_client()
        client.get_work_items_batch = AsyncMock(return_value=[self._blocked_item()])
        result = await _find_blockers(client, {"priority": 1})
        assert result["blockedCount"] == 0

    @pytest.mark.asyncio
    async def test_filter_by_work_item_type_matches(self):
        client = make_client()
        client.get_work_items_batch = AsyncMock(return_value=[self._blocked_item()])
        result = await _find_blockers(client, {"work_item_type": "Task"})
        assert result["blockedCount"] == 1

    @pytest.mark.asyncio
    async def test_filter_by_work_item_type_no_match(self):
        client = make_client()
        client.get_work_items_batch = AsyncMock(return_value=[self._blocked_item()])
        result = await _find_blockers(client, {"work_item_type": "Bug"})
        assert result["blockedCount"] == 0

    @pytest.mark.asyncio
    async def test_critical_severity_after_3_days(self):
        client = make_client({"days_since": MagicMock(return_value=4)})
        client.get_work_items_batch = AsyncMock(return_value=[self._blocked_item()])
        result = await _find_blockers(client, {})
        assert result["blockers"][0]["blockerSeverity"] == "CRITICAL"

    @pytest.mark.asyncio
    async def test_watch_severity_under_3_days(self):
        client = make_client({"days_since": MagicMock(return_value=1)})
        client.get_work_items_batch = AsyncMock(return_value=[self._blocked_item()])
        result = await _find_blockers(client, {})
        assert result["blockers"][0]["blockerSeverity"] == "WATCH"

    @pytest.mark.asyncio
    async def test_sorted_by_days_blocked_desc(self):
        item1 = self._blocked_item()
        item1["id"] = 10
        item2 = self._blocked_item()
        item2["id"] = 11
        call_count = [0]

        def days_side_effect(date):
            call_count[0] += 1
            return 5 if call_count[0] % 2 == 1 else 1

        client = make_client({"days_since": MagicMock(side_effect=days_side_effect)})
        client.get_work_items_batch = AsyncMock(return_value=[item1, item2])
        result = await _find_blockers(client, {})
        days = [b["daysBlocked"] for b in result["blockers"]]
        assert days == sorted(days, reverse=True)

    @pytest.mark.asyncio
    async def test_uses_iteration_path_when_provided(self):
        client = make_client()
        client.get_work_items_batch = AsyncMock(return_value=[])
        await _find_blockers(client, {"iteration_path": "Cognine\\Sprint 5"})
        client.get_iteration_by_path.assert_called_once_with("Cognine\\Sprint 5")

    @pytest.mark.asyncio
    async def test_ai_insight_in_result(self):
        client = make_client()
        client.get_work_items_batch = AsyncMock(return_value=[self._blocked_item()])
        result = await _find_blockers(client, {})
        assert "aiInsight" in result

class TestLogStandupUpdate:
    @pytest.mark.asyncio
    async def test_successful_standup_log(self):
        client = make_client()
        args = {
            "work_item_id": 42,
            "yesterday_done": "Fixed login bug",
            "today_plan": "Work on dashboard",
            "author_name": "Alice",
        }
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            result = await _log_standup_update(client, args)
        assert result["success"] is True
        assert result["workItemId"] == 42
        client.add_comment_to_work_item.assert_called_once()

    @pytest.mark.asyncio
    async def test_blocked_tag_added_when_impediment(self):
        client = make_client()
        args = {
            "work_item_id": 42,
            "yesterday_done": "Nothing",
            "today_plan": "Try again",
            "impediments": "Waiting for credentials",
        }
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            result = await _log_standup_update(client, args)
        assert result["blockedTagAdded"] is True
        client.update_work_item_field.assert_called()

    @pytest.mark.asyncio
    async def test_blocked_tag_not_added_when_none_impediment(self):
        client = make_client()
        args = {
            "work_item_id": 42,
            "yesterday_done": "Deployed",
            "today_plan": "Code review",
            "impediments": "None",
        }
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            result = await _log_standup_update(client, args)
        assert result["blockedTagAdded"] is False

    @pytest.mark.asyncio
    async def test_blocked_tag_skipped_if_already_tagged(self):
        item = _default_single_item(tags="Blocked")
        client = make_client({"get_work_item": AsyncMock(return_value=item)})
        args = {
            "work_item_id": 42,
            "yesterday_done": "X",
            "today_plan": "Y",
            "impediments": "Server down",
        }
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            await _log_standup_update(client, args)
        client.update_work_item_field.assert_not_called()

    @pytest.mark.asyncio
    async def test_work_item_not_found_returns_failure(self):
        client = make_client(
            {"get_work_item": AsyncMock(side_effect=AzureDevOpsError("Not found", 404))}
        )
        args = {"work_item_id": 999, "yesterday_done": "x", "today_plan": "y"}
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            result = await _log_standup_update(client, args)
        assert result["success"] is False
        assert "error" in result

    @pytest.mark.asyncio
    async def test_default_impediments_no_tag_added(self):
        client = make_client()
        args = {
            "work_item_id": 42,
            "yesterday_done": "Done stuff",
            "today_plan": "More stuff",
        }
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            result = await _log_standup_update(client, args)
        assert result["success"] is True
        assert result["blockedTagAdded"] is False

    @pytest.mark.asyncio
    async def test_comment_contains_author_name(self):
        client = make_client()
        args = {
            "work_item_id": 42,
            "yesterday_done": "A",
            "today_plan": "B",
            "author_name": "Jane Doe",
        }
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            await _log_standup_update(client, args)
        comment_html = client.add_comment_to_work_item.call_args[0][1]
        assert "Jane Doe" in comment_html

class TestCreateWorkItem:
    @pytest.mark.asyncio
    async def test_creates_task_successfully(self):
        parent = _default_single_item(wi_type="User Story")
        client = make_client({"get_work_item": AsyncMock(return_value=parent)})
        args = {"title": "New Task", "work_item_type": "Task", "parent_id": 42}
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            result = await _create_work_item(client, args)
        assert result["success"] is True
        assert result["id"] == 200

    @pytest.mark.asyncio
    async def test_raises_when_no_parent_id(self):
        client = make_client()
        with pytest.raises(ValueError, match="parent_id"):
            await _create_work_item(client, {"title": "Task", "work_item_type": "Task"})

    @pytest.mark.asyncio
    async def test_raises_when_parent_not_found(self):
        client = make_client(
            {"get_work_item": AsyncMock(side_effect=AzureDevOpsError("NF", 404))}
        )
        with pytest.raises(ValueError, match="not found"):
            await _create_work_item(client, {"title": "Task", "work_item_type": "Task", "parent_id": 999})

    @pytest.mark.asyncio
    async def test_raises_when_parent_has_no_iteration(self):
        parent = _default_single_item()
        parent["fields"]["System.IterationPath"] = None
        client = make_client({"get_work_item": AsyncMock(return_value=parent)})
        with pytest.raises(ValueError, match="iteration path"):
            await _create_work_item(client, {"title": "Task", "work_item_type": "Task", "parent_id": 42})

    @pytest.mark.asyncio
    async def test_raises_on_invalid_email_format(self):
        parent = _default_single_item()
        client = make_client({"get_work_item": AsyncMock(return_value=parent)})
        args = {
            "title": "Task", "work_item_type": "Task",
            "parent_id": 42, "assigned_to": "not-an-email",
        }
        with pytest.raises(ValueError, match="email"):
            await _create_work_item(client, args)

    @pytest.mark.asyncio
    async def test_valid_email_passes_through(self):
        parent = _default_single_item()
        client = make_client({"get_work_item": AsyncMock(return_value=parent)})
        args = {
            "title": "Task", "work_item_type": "Task",
            "parent_id": 42, "assigned_to": "alice@example.com",
        }
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            result = await _create_work_item(client, args)
        assert result["success"] is True

    @pytest.mark.asyncio
    async def test_azdo_identity_error_raises_friendly_message(self):
        parent = _default_single_item()
        client = make_client({
            "get_work_item": AsyncMock(return_value=parent),
            "create_work_item": AsyncMock(
                side_effect=AzureDevOpsError("Assigned To identity value", 400)
            ),
        })
        args = {
            "title": "Task", "work_item_type": "Task",
            "parent_id": 42, "assigned_to": "bad@user.com",
        }
        with pytest.raises(ValueError, match="valid Azure DevOps email"):
            await _create_work_item(client, args)

class TestDeleteWorkItem:
    @pytest.mark.asyncio
    async def test_deletes_task_successfully(self):
        client = make_client()
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            result = await _delete_work_item(client, {"work_item_id": 42})
        assert result["success"] is True
        assert result["workItemId"] == 42
        client.delete_work_item.assert_called_once_with(42)

    @pytest.mark.asyncio
    async def test_returns_failure_when_item_not_found(self):
        client = make_client(
            {"get_work_item": AsyncMock(side_effect=AzureDevOpsError("NF", 404))}
        )
        result = await _delete_work_item(client, {"work_item_id": 999})
        assert result["success"] is False
        assert "error" in result

    @pytest.mark.asyncio
    async def test_deletes_children_of_pbi(self):
        pbi = _default_single_item(wi_type="User Story", title="Big Story")
        child = _default_single_item(wi_type="Task", title="Child Task")
        child["id"] = 43

        async def get_work_item_side(item_id):
            return pbi if item_id == 42 else child

        client = make_client({
            "get_work_item": AsyncMock(side_effect=get_work_item_side),
            "get_child_ids": AsyncMock(return_value=[43]),
        })
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            result = await _delete_work_item(client, {"work_item_id": 42})
        assert result["success"] is True
        assert len(result["childrenDeleted"]) == 1
        assert result["childrenDeleted"][0]["workItemId"] == 43

    @pytest.mark.asyncio
    async def test_no_children_for_task(self):
        client = make_client()
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            result = await _delete_work_item(client, {"work_item_id": 42})
        assert result["childrenDeleted"] == []

    @pytest.mark.asyncio
    async def test_includes_title_in_message(self):
        client = make_client()
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            result = await _delete_work_item(client, {"work_item_id": 42})
        assert "My Task" in result["message"]

class TestAssignWorkItem:
    @pytest.mark.asyncio
    async def test_assigns_successfully(self):
        client = make_client()
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            result = await _assign_work_item(
                client, {"work_item_id": 42, "assigned_to": "bob@example.com"}
            )
        assert result["success"] is True
        client.update_work_item_field.assert_called_once_with(
            42, "System.AssignedTo", "bob@example.com"
        )

    @pytest.mark.asyncio
    async def test_raises_on_bad_email(self):
        client = make_client()
        with pytest.raises(ValueError, match="email"):
            await _assign_work_item(
                client, {"work_item_id": 42, "assigned_to": "not-email"}
            )

    @pytest.mark.asyncio
    async def test_raises_on_identity_error(self):
        client = make_client({
            "update_work_item_field": AsyncMock(
                side_effect=AzureDevOpsError("Assigned To identity value", 400)
            )
        })
        with pytest.raises(ValueError, match="valid Azure DevOps email"):
            await _assign_work_item(
                client, {"work_item_id": 42, "assigned_to": "x@y.com"}
            )

    @pytest.mark.asyncio
    async def test_valid_email_with_dots(self):
        client = make_client()
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            result = await _assign_work_item(
                client, {"work_item_id": 42, "assigned_to": "first.last@company.co"}
            )
        assert result["success"] is True

class TestMoveToInProgress:
    @pytest.mark.asyncio
    async def test_sets_state_to_active(self):
        client = make_client()
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            result = await _move_to_in_progress(client, {"work_item_id": 42})
        assert result["success"] is True
        client.update_work_item_field.assert_called_once_with(
            42, "System.State", "Active"
        )

    @pytest.mark.asyncio
    async def test_message_indicates_in_progress(self):
        client = make_client()
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            result = await _move_to_in_progress(client, {"work_item_id": 42})
        assert "In Progress" in result["message"]

    @pytest.mark.asyncio
    async def test_sends_notification(self):
        client = make_client()
        with patch(
            "src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock
        ) as mock_notify:
            await _move_to_in_progress(client, {"work_item_id": 42})
        mock_notify.assert_called_once()
        assert "42" in mock_notify.call_args[0][0]

class TestMoveToDone:
    @pytest.mark.asyncio
    async def test_sets_state_to_closed(self):
        client = make_client()
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            result = await _move_to_done(client, {"work_item_id": 42})
        assert result["success"] is True
        client.update_work_item_field.assert_called_once_with(
            42, "System.State", "Closed"
        )

    @pytest.mark.asyncio
    async def test_message_indicates_done(self):
        client = make_client()
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock):
            result = await _move_to_done(client, {"work_item_id": 42})
        assert "Closed" in result["message"] or "Done" in result["message"]

    @pytest.mark.asyncio
    async def test_sends_notification(self):
        client = make_client()
        with patch(
            "src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock
        ) as mock_notify:
            await _move_to_done(client, {"work_item_id": 42})
        mock_notify.assert_called_once()
        assert "DONE" in mock_notify.call_args[0][0].upper()

def _mock_httpx_client(success: bool = True, status: int = 200, text: str = "", body: dict | None = None):
    """Build a reusable mock for httpx.AsyncClient context manager."""
    mock_response = MagicMock()
    mock_response.is_success = success
    mock_response.status_code = status
    mock_response.text = text
    mock_response.json.return_value = body or {"id": 300, "url": "https://x"}

    mock_http = AsyncMock()
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=False)
    mock_http.post = AsyncMock(return_value=mock_response)
    return mock_http

class TestCreatePbi:
    def _args(self, **overrides) -> dict:
        base = {
            "title": "New Story",
            "iteration_path": "Cognine-AI-Practice\\Sprint 7",
            "priority": 2,
        }
        base.update(overrides)
        return base

    @pytest.mark.asyncio
    async def test_raises_on_priority_as_string(self):
        client = make_client()
        with pytest.raises(ValueError, match="Priority must be a number"):
            await _create_pbi(client, self._args(priority="high"))

    @pytest.mark.asyncio
    async def test_raises_on_out_of_range_priority(self):
        client = make_client()
        with pytest.raises(ValueError, match="Invalid priority"):
            await _create_pbi(client, self._args(priority=5))

    @pytest.mark.asyncio
    async def test_raises_on_zero_priority(self):
        client = make_client()
        with pytest.raises(ValueError, match="Invalid priority"):
            await _create_pbi(client, self._args(priority=0))

    @pytest.mark.asyncio
    async def test_raises_on_negative_story_points(self):
        client = make_client()
        with pytest.raises(ValueError, match="positive"):
            await _create_pbi(client, self._args(story_points=-1))

    @pytest.mark.asyncio
    async def test_raises_on_zero_story_points(self):
        client = make_client()
        with pytest.raises(ValueError, match="positive"):
            await _create_pbi(client, self._args(story_points=0))

    @pytest.mark.asyncio
    async def test_raises_on_bad_assigned_to_email(self):
        client = make_client()
        with pytest.raises(ValueError, match="email"):
            await _create_pbi(client, self._args(assigned_to="not-an-email"))

    @pytest.mark.asyncio
    async def test_resolves_short_iteration_path(self):
        client = make_client()
        mock_http = _mock_httpx_client()
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock), \
             patch("httpx.AsyncClient", return_value=mock_http):
            await _create_pbi(client, self._args(iteration_path="Sprint 7"))
        client.resolve_iteration_path.assert_called_once_with("Sprint 7")

    @pytest.mark.asyncio
    async def test_does_not_resolve_when_backslash_present(self):
        client = make_client()
        mock_http = _mock_httpx_client()
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock), \
             patch("httpx.AsyncClient", return_value=mock_http):
            await _create_pbi(client, self._args())
        client.resolve_iteration_path.assert_not_called()

    @pytest.mark.asyncio
    async def test_successful_pbi_creation(self):
        client = make_client()
        mock_http = _mock_httpx_client()
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock), \
             patch("httpx.AsyncClient", return_value=mock_http):
            result = await _create_pbi(client, self._args(story_points=5, assigned_to="dev@example.com"))
        assert result["success"] is True
        assert result["id"] == 300
        assert result["storyPoints"] == 5

    @pytest.mark.asyncio
    async def test_pbi_creation_api_failure_raises(self):
        client = make_client()
        mock_http = _mock_httpx_client(success=False, status=403, text="Forbidden")
        with patch("httpx.AsyncClient", return_value=mock_http):
            with pytest.raises(AzureDevOpsError):
                await _create_pbi(client, self._args())

    @pytest.mark.asyncio
    async def test_pbi_identity_error_raises_friendly(self):
        client = make_client()
        mock_http = _mock_httpx_client(
            success=False, status=400,
            text="Assigned To identity value was not found"
        )
        with patch("httpx.AsyncClient", return_value=mock_http):
            with pytest.raises(ValueError, match="valid Azure DevOps email"):
                await _create_pbi(client, self._args(assigned_to="bad@user.com"))

    @pytest.mark.asyncio
    async def test_priority_label_in_message(self):
        client = make_client()
        mock_http = _mock_httpx_client()
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock), \
             patch("httpx.AsyncClient", return_value=mock_http):
            result = await _create_pbi(client, self._args(priority=1))
        assert "Critical" in result["message"]

    @pytest.mark.asyncio
    async def test_unassigned_label_when_no_assignee(self):
        client = make_client()
        mock_http = _mock_httpx_client()
        with patch("src.azdo_sprint_assistant.tools.send_notification", new_callable=AsyncMock), \
             patch("httpx.AsyncClient", return_value=mock_http):
            result = await _create_pbi(client, self._args())
        assert result["assignedTo"] == "Unassigned"