"""
Unit tests for the Azure DevOps client utilities.
These tests cover pure utility methods that don't require network access.
"""
import pytest
from src.azdo_sprint_assistant.azdo_client import AzureDevOpsClient, AzureDevOpsError
from unittest.mock import patch

class TestUtilityMethods:
    """Tests for static/pure utility methods."""

    def test_days_since_returns_zero_for_none(self):
        assert AzureDevOpsClient.days_since(None) == 0

    def test_days_since_recent_date(self):
        from datetime import datetime, timezone, timedelta
        recent = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        result = AzureDevOpsClient.days_since(recent)
        assert result == 2

    def test_days_since_invalid_date_returns_zero(self):
        assert AzureDevOpsClient.days_since("not-a-date") == 0

    def test_extract_display_name_from_dict(self):
        field = {"displayName": "Ravi Kumar", "id": "abc123"}
        assert AzureDevOpsClient.extract_display_name(field) == "Ravi Kumar"

    def test_extract_display_name_from_string(self):
        assert AzureDevOpsClient.extract_display_name("Jane Doe") == "Jane Doe"

    def test_extract_display_name_from_none(self):
        assert AzureDevOpsClient.extract_display_name(None) == "Unassigned"

    def test_extract_display_name_empty_dict(self):
        assert AzureDevOpsClient.extract_display_name({}) == "Unassigned"


class TestClientInitialization:
    """Tests for client initialization and auth."""

    def test_raises_error_without_pat(self):
        with patch.dict("os.environ", {}, clear=True):
            with pytest.raises(AzureDevOpsError, match="AZDO_PAT"):
                AzureDevOpsClient(
                    organization="test-org",
                    project="test-project",
                    team="test-team",
                    pat="",
                )

    def test_initializes_with_pat(self):
        client = AzureDevOpsClient(
            organization="cognine",
            project="Cognine-AI-Practice",
            team="Smart Recruiter Team",
            pat="sdfcvgbhnjklmnbhgvfcdxsdrftgyhujiokkjnhbgfdgvh", # dummy token for testing
        )
        assert client.organization == "cognine"
        assert client.project == "Cognine-AI-Practice"
        assert "Authorization" in client._headers

    def test_auth_header_format(self):
        import base64
        client = AzureDevOpsClient(
            organization="org",
            project="proj",
            team="team",
            pat="mytoken",
        )
        expected = "Basic " + base64.b64encode(b":mytoken").decode()
        assert client._headers["Authorization"] == expected


class TestWiqlGeneration:
    """Tests that verify WIQL query logic works as expected."""

    @pytest.mark.asyncio
    async def test_get_blocked_items_includes_iteration_path(self):
        client = AzureDevOpsClient(
            organization="org", project="proj", team="team", pat="token"
        )
        captured_wiql = []

        async def mock_run_wiql(wiql: str):
            captured_wiql.append(wiql)
            return []

        client.run_wiql_query = mock_run_wiql
        await client.get_blocked_work_items("proj\\Sprint 6")

        assert len(captured_wiql) == 1
        assert "proj\\\\Sprint 6" in captured_wiql[0] or "proj\\Sprint 6" in captured_wiql[0]
        assert "[System.IterationPath]" in captured_wiql[0]

class TestAzureDevOpsClientMore:
    """Additional tests to improve coverage for azdo_client."""

    @pytest.mark.asyncio
    async def test_get_success(self):
        client = AzureDevOpsClient("org", "proj", "team", "token")

        class MockResponse:
            status_code = 200
            is_success = True
            def json(self):
                return {"ok": True}

        async def mock_get(*args, **kwargs):
            return MockResponse()

        with patch("httpx.AsyncClient.get", new=mock_get):
            result = await client._get("url")

        assert result["ok"] is True

    @pytest.mark.asyncio
    async def test_get_401_error(self):
        client = AzureDevOpsClient("org", "proj", "team", "token")

        class MockResponse:
            status_code = 401
            is_success = False
            text = "Unauthorized"

        async def mock_get(*args, **kwargs):
            return MockResponse()

        with patch("httpx.AsyncClient.get", new=mock_get):
            with pytest.raises(AzureDevOpsError):
                await client._get("url")

    @pytest.mark.asyncio
    async def test_post_success(self):
        client = AzureDevOpsClient("org", "proj", "team", "token")

        class MockResponse:
            is_success = True
            def json(self):
                return {"created": True}

        async def mock_post(*args, **kwargs):
            return MockResponse()

        with patch("httpx.AsyncClient.post", new=mock_post):
            result = await client._post("url", {"a": 1})

        assert result["created"] is True

    @pytest.mark.asyncio
    async def test_patch_failure(self):
        client = AzureDevOpsClient("org", "proj", "team", "token")

        class MockResponse:
            is_success = False
            status_code = 500
            text = "error"

        async def mock_patch(*args, **kwargs):
            return MockResponse()

        with patch("httpx.AsyncClient.patch", new=mock_patch):
            with pytest.raises(AzureDevOpsError):
                await client._patch("url", [])

    @pytest.mark.asyncio
    async def test_get_current_iteration_success(self):
        client = AzureDevOpsClient("org", "proj", "team", "token")

        async def mock_get(*args, **kwargs):
            return {"value": [{"id": "1"}]}

        client._get = mock_get

        result = await client.get_current_iteration()
        assert result["id"] == "1"
        
    @pytest.mark.asyncio
    async def test_resolve_iteration_path_by_name(self):
        client = AzureDevOpsClient("org", "proj", "team", "token")

        async def mock_get(*args, **kwargs):
            return {
                "value": [{"name": "Sprint 1", "path": "proj\\Sprint 1"}]
            }

        client._get = mock_get

        result = await client.resolve_iteration_path("Sprint 1")
        assert result == "proj\\Sprint 1"

    @pytest.mark.asyncio
    async def test_get_blocked_work_items_filters(self):
        client = AzureDevOpsClient("org", "proj", "team", "token")

        async def mock_wiql(*args, **kwargs):
            return [1, 2]

        async def mock_batch(*args, **kwargs):
            return [
                {"id": 1, "fields": {"System.Tags": "Blocked"}},
                {"id": 2, "fields": {"System.Tags": ""}},
            ]

        client.run_wiql_query = mock_wiql
        client.get_work_items_batch = mock_batch

        result = await client.get_blocked_work_items()
        assert result == [1]

    @pytest.mark.asyncio
    async def test_get_stale_items(self):
        client = AzureDevOpsClient("org", "proj", "team", "token")

        async def mock_current():
            return {"path": "proj\\Sprint 1"}

        async def mock_wiql(*args, **kwargs):
            return [10, 20]

        client.get_current_iteration = mock_current
        client.run_wiql_query = mock_wiql

        result = await client.get_stale_in_progress_items()
        assert result == [10, 20]

    @pytest.mark.asyncio
    async def test_delete_work_item_success(self):
        client = AzureDevOpsClient("org", "proj", "team", "token")

        class MockResponse:
            is_success = True

        async def mock_delete(*args, **kwargs):
            return MockResponse()

        with patch("httpx.AsyncClient.delete", new=mock_delete):
            await client.delete_work_item(1)

    @pytest.mark.asyncio
    async def test_create_work_item_success(self):
        client = AzureDevOpsClient("org", "proj", "team", "token")

        class MockResponse:
            is_success = True
            def json(self):
                return {"id": 123}

        async def mock_post(*args, **kwargs):
            return MockResponse()

        with patch("httpx.AsyncClient.post", new=mock_post):
            result = await client.create_work_item(
                work_item_type="Task",
                title="Test Task"
            )

        assert result["id"] == 123