"""
Comprehensive tests for src/azdo_sprint_assistant/sampling.py.
Covers: analyze_stalled_items, _analyze_with_mcp_sampling,
        _analyze_with_groq, _build_prompt, _parse_json,
        _sampling_result_to_text.
No real network calls - everything is mocked.
"""
import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
import mcp.types as types

from src.azdo_sprint_assistant.sampling import (
    analyze_stalled_items,
    _analyze_with_mcp_sampling,
    _analyze_with_groq,
    _build_prompt,
    _parse_json,
    _sampling_result_to_text,
)

# Shared helpers
def _make_session(supports_sampling=True):
    session = MagicMock()
    session.check_client_capability = MagicMock(return_value=supports_sampling)
    session.create_message = AsyncMock()
    return session


def _make_client(stale_ids=None, work_items=None):
    client = MagicMock()
    client.get_stale_in_progress_items = AsyncMock(
        return_value=stale_ids if stale_ids is not None else [101, 102]
    )
    client.get_work_items_batch = AsyncMock(
        return_value=work_items if work_items is not None else _default_work_items()
    )
    client.extract_display_name = MagicMock(
        side_effect=lambda v: v.get("displayName", "") if isinstance(v, dict) else (v or "")
    )
    client.days_since = MagicMock(return_value=4)
    return client


def _default_work_items():
    return [
        {
            "id": 101,
            "fields": {
                "System.Title": "Fix auth bug",
                "System.AssignedTo": {"displayName": "Alice"},
                "System.State": "In Progress",
                "Microsoft.VSTS.Scheduling.StoryPoints": 3,
                "System.ChangedDate": "2025-01-01T00:00:00Z",
                "System.WorkItemType": "Bug",
                "Microsoft.VSTS.Common.Priority": 1,
                "System.Tags": "Blocked",
            },
        },
        {
            "id": 102,
            "fields": {
                "System.Title": "Build dashboard",
                "System.AssignedTo": {"displayName": "Bob"},
                "System.State": "In Progress",
                "Microsoft.VSTS.Scheduling.StoryPoints": 5,
                "System.ChangedDate": "2025-01-02T00:00:00Z",
                "System.WorkItemType": "Task",
                "Microsoft.VSTS.Common.Priority": 2,
                "System.Tags": "",
            },
        },
    ]


def _make_mcp_result(text, model="gpt-4o", stop_reason="end_turn"):
    result = MagicMock()
    result.model = model
    result.stopReason = stop_reason
    result.content = types.TextContent(type="text", text=text)
    return result


VALID_LLM_JSON = json.dumps({
    "stalled_items": [
        {
            "id": 101,
            "title": "Fix auth bug",
            "stall_likelihood": "HIGH",
            "reasoning": "No update in 4 days",
            "recommended_action": "Follow up with Alice",
            "contact_person": "Alice",
            "standup_question": "What is blocking the auth fix?",
        }
    ],
    "summary": "One item is critically stalled.",
})


def _make_groq_response(text, model="llama-3.3-70b-versatile", finish="stop"):
    choice = MagicMock()
    choice.message.content = text
    choice.finish_reason = finish
    response = MagicMock()
    response.choices = [choice]
    response.model = model
    return response

# _parse_json
class TestParseJson:
    def test_parses_clean_json(self):
        assert _parse_json('{"key": "value"}') == {"key": "value"}

    def test_parses_json_embedded_in_text(self):
        assert _parse_json('Here is: {"a": 1} done.') == {"a": 1}

    def test_parses_multiline_json(self):
        text = '{\n  "summary": "none"\n}'
        assert _parse_json(text)["summary"] == "none"

    def test_raises_on_no_json(self):
        with pytest.raises(ValueError, match="No JSON object found"):
            _parse_json("no braces here")

    def test_raises_on_malformed_json(self):
        with pytest.raises(Exception):
            _parse_json("{bad json here}")

    def test_parses_nested_json(self):
        text = '{"outer": {"inner": [1, 2, 3]}}'
        assert _parse_json(text)["outer"]["inner"] == [1, 2, 3]

# _build_prompt
class TestBuildPrompt:
    def test_includes_item_count(self):
        prompt = _build_prompt([{"id": 1}], stale_days=3)
        assert "1" in prompt

    def test_includes_stale_days(self):
        prompt = _build_prompt([], stale_days=5)
        assert "5" in prompt

    def test_includes_item_content(self):
        items = [{"id": 99, "title": "Special Task"}]
        prompt = _build_prompt(items, stale_days=3)
        assert "Special Task" in prompt
        assert "99" in prompt

    def test_requests_json_output(self):
        prompt = _build_prompt([], stale_days=3)
        assert "JSON" in prompt or "json" in prompt

    def test_returns_string(self):
        assert isinstance(_build_prompt([], 3), str)

    def test_contains_stall_likelihood_schema(self):
        assert "stall_likelihood" in _build_prompt([], 3)

# _sampling_result_to_text
class TestSamplingResultToText:
    def test_extracts_text_from_text_content(self):
        result = _make_mcp_result("hello world")
        assert _sampling_result_to_text(result) == "hello world"

    def test_extracts_text_via_attribute_fallback(self):
        result = MagicMock()
        content = MagicMock(spec=[])
        content.text = "fallback text"
        result.content = content
        assert _sampling_result_to_text(result) == "fallback text"

    def test_raises_on_non_text_content(self):
        result = MagicMock()
        result.content = MagicMock(spec=[])   # no .text attr
        with pytest.raises(ValueError, match="non-text content"):
            _sampling_result_to_text(result)

    def test_empty_string_returned_for_empty_text(self):
        result = _make_mcp_result("")
        assert _sampling_result_to_text(result) == ""

# _analyze_with_mcp_sampling
class TestAnalyzeWithMcpSampling:
    @pytest.mark.asyncio
    async def test_returns_sampling_used_true_on_success(self):
        session = _make_session()
        session.create_message = AsyncMock(return_value=_make_mcp_result(VALID_LLM_JSON))
        result = await _analyze_with_mcp_sampling(session, _default_work_items(), 3)
        assert result["samplingUsed"] is True
        assert result["samplingBackend"] == "mcp"

    @pytest.mark.asyncio
    async def test_llm_analysis_present_on_success(self):
        session = _make_session()
        session.create_message = AsyncMock(return_value=_make_mcp_result(VALID_LLM_JSON))
        result = await _analyze_with_mcp_sampling(session, _default_work_items(), 3)
        assert "llmAnalysis" in result
        assert "stalled_items" in result["llmAnalysis"]

    @pytest.mark.asyncio
    async def test_returns_sampling_used_false_on_empty_response(self):
        session = _make_session()
        session.create_message = AsyncMock(return_value=_make_mcp_result(""))
        result = await _analyze_with_mcp_sampling(session, _default_work_items(), 3)
        assert result["samplingUsed"] is False
        assert "empty" in result.get("message", "").lower()

    @pytest.mark.asyncio
    async def test_returns_sampling_used_false_on_whitespace(self):
        session = _make_session()
        session.create_message = AsyncMock(return_value=_make_mcp_result("   \n  "))
        result = await _analyze_with_mcp_sampling(session, _default_work_items(), 3)
        assert result["samplingUsed"] is False

    @pytest.mark.asyncio
    async def test_returns_sampling_used_false_on_exception(self):
        session = _make_session()
        session.create_message = AsyncMock(side_effect=RuntimeError("timeout"))
        result = await _analyze_with_mcp_sampling(session, _default_work_items(), 3)
        assert result["samplingUsed"] is False
        assert "error" in result

    @pytest.mark.asyncio
    async def test_error_message_contains_exception_text(self):
        session = _make_session()
        session.create_message = AsyncMock(side_effect=RuntimeError("connection refused"))
        result = await _analyze_with_mcp_sampling(session, _default_work_items(), 3)
        assert "connection refused" in result["error"]

    @pytest.mark.asyncio
    async def test_stalled_item_count_matches_input(self):
        session = _make_session()
        session.create_message = AsyncMock(return_value=_make_mcp_result(VALID_LLM_JSON))
        items = _default_work_items()
        result = await _analyze_with_mcp_sampling(session, items, 3)
        assert result["stalledItemCount"] == len(items)

    @pytest.mark.asyncio
    async def test_model_and_stop_reason_in_result(self):
        session = _make_session()
        session.create_message = AsyncMock(
            return_value=_make_mcp_result(VALID_LLM_JSON, model="claude-3", stop_reason="max_tokens")
        )
        result = await _analyze_with_mcp_sampling(session, _default_work_items(), 3)
        assert result["model"] == "claude-3"
        assert result["stopReason"] == "max_tokens"

    @pytest.mark.asyncio
    async def test_raw_response_text_included(self):
        session = _make_session()
        session.create_message = AsyncMock(return_value=_make_mcp_result(VALID_LLM_JSON))
        result = await _analyze_with_mcp_sampling(session, _default_work_items(), 3)
        assert result["rawResponseText"] == VALID_LLM_JSON

# _analyze_with_groq
class TestAnalyzeWithGroq:
    @pytest.mark.asyncio
    async def test_returns_sampling_used_true_on_success(self):
        with patch("src.azdo_sprint_assistant.sampling.Groq") as MockGroq:
            MockGroq.return_value.chat.completions.create.return_value = _make_groq_response(VALID_LLM_JSON)
            result = await _analyze_with_groq(_default_work_items(), 3)
        assert result["samplingUsed"] is True
        assert result["samplingBackend"] == "groq"

    @pytest.mark.asyncio
    async def test_llm_analysis_present(self):
        with patch("src.azdo_sprint_assistant.sampling.Groq") as MockGroq:
            MockGroq.return_value.chat.completions.create.return_value = _make_groq_response(VALID_LLM_JSON)
            result = await _analyze_with_groq(_default_work_items(), 3)
        assert "llmAnalysis" in result

    @pytest.mark.asyncio
    async def test_returns_false_on_empty_response(self):
        with patch("src.azdo_sprint_assistant.sampling.Groq") as MockGroq:
            MockGroq.return_value.chat.completions.create.return_value = _make_groq_response("")
            result = await _analyze_with_groq(_default_work_items(), 3)
        assert result["samplingUsed"] is False
        assert "empty" in result.get("message", "").lower()

    @pytest.mark.asyncio
    async def test_returns_error_on_unparseable_json(self):
        with patch("src.azdo_sprint_assistant.sampling.Groq") as MockGroq:
            MockGroq.return_value.chat.completions.create.return_value = _make_groq_response("not json!!!")
            result = await _analyze_with_groq(_default_work_items(), 3)
        assert result["samplingUsed"] is False
        assert "error" in result
        assert "rawResponseText" in result

    @pytest.mark.asyncio
    async def test_model_name_in_result(self):
        with patch("src.azdo_sprint_assistant.sampling.Groq") as MockGroq:
            MockGroq.return_value.chat.completions.create.return_value = _make_groq_response(VALID_LLM_JSON, model="llama-3.3-70b-versatile")
            result = await _analyze_with_groq(_default_work_items(), 3)
        assert result["model"] == "llama-3.3-70b-versatile"

    @pytest.mark.asyncio
    async def test_stalled_item_count_matches_input(self):
        with patch("src.azdo_sprint_assistant.sampling.Groq") as MockGroq:
            MockGroq.return_value.chat.completions.create.return_value = _make_groq_response(VALID_LLM_JSON)
            items = _default_work_items()
            result = await _analyze_with_groq(items, 3)
        assert result["stalledItemCount"] == len(items)

    @pytest.mark.asyncio
    async def test_stop_reason_in_result(self):
        with patch("src.azdo_sprint_assistant.sampling.Groq") as MockGroq:
            MockGroq.return_value.chat.completions.create.return_value = _make_groq_response(VALID_LLM_JSON, finish="length")
            result = await _analyze_with_groq(_default_work_items(), 3)
        assert result["stopReason"] == "length"

    @pytest.mark.asyncio
    async def test_none_content_treated_as_empty(self):
        response = _make_groq_response("")
        response.choices[0].message.content = None
        with patch("src.azdo_sprint_assistant.sampling.Groq") as MockGroq:
            MockGroq.return_value.chat.completions.create.return_value = response
            result = await _analyze_with_groq(_default_work_items(), 3)
        assert result["samplingUsed"] is False

# analyze_stalled_items  (top-level orchestrator)
class TestAnalyzeStalledItems:
    @pytest.mark.asyncio
    async def test_returns_empty_when_no_stale_items(self):
        session = _make_session()
        client = _make_client(stale_ids=[])
        result = await analyze_stalled_items(session, client, stale_days=3)
        assert result["stalledItemCount"] == 0
        assert "No 'In Progress'" in result["message"]

    @pytest.mark.asyncio
    async def test_uses_mcp_when_supported_and_succeeds(self):
        session = _make_session(supports_sampling=True)
        session.create_message = AsyncMock(return_value=_make_mcp_result(VALID_LLM_JSON))
        client = _make_client()
        result = await analyze_stalled_items(session, client, stale_days=3)
        assert result["samplingBackend"] == "mcp"
        assert result["samplingUsed"] is True

    @pytest.mark.asyncio
    async def test_falls_back_to_groq_when_sampling_not_supported(self):
        session = _make_session(supports_sampling=False)
        client = _make_client()
        with patch("src.azdo_sprint_assistant.sampling.Groq") as MockGroq:
            MockGroq.return_value.chat.completions.create.return_value = _make_groq_response(VALID_LLM_JSON)
            result = await analyze_stalled_items(session, client, stale_days=3)
        assert result["samplingBackend"] == "groq"

    @pytest.mark.asyncio
    async def test_falls_back_to_groq_when_mcp_returns_empty(self):
        session = _make_session(supports_sampling=True)
        session.create_message = AsyncMock(return_value=_make_mcp_result(""))
        client = _make_client()
        with patch("src.azdo_sprint_assistant.sampling.Groq") as MockGroq:
            MockGroq.return_value.chat.completions.create.return_value = _make_groq_response(VALID_LLM_JSON)
            result = await analyze_stalled_items(session, client, stale_days=3)
        assert result["samplingBackend"] == "groq"

    @pytest.mark.asyncio
    async def test_falls_back_to_groq_when_mcp_raises(self):
        session = _make_session(supports_sampling=True)
        session.create_message = AsyncMock(side_effect=RuntimeError("MCP broken"))
        client = _make_client()
        with patch("src.azdo_sprint_assistant.sampling.Groq") as MockGroq:
            MockGroq.return_value.chat.completions.create.return_value = _make_groq_response(VALID_LLM_JSON)
            result = await analyze_stalled_items(session, client, stale_days=3)
        assert result["samplingBackend"] == "groq"

    @pytest.mark.asyncio
    async def test_passes_iteration_path_to_client(self):
        session = _make_session(supports_sampling=False)
        client = _make_client(stale_ids=[])
        await analyze_stalled_items(session, client, iteration_path="Cognine\\Sprint 7", stale_days=3)
        client.get_stale_in_progress_items.assert_called_once_with("Cognine\\Sprint 7", 3)

    @pytest.mark.asyncio
    async def test_default_stale_days_is_3(self):
        session = _make_session(supports_sampling=False)
        client = _make_client(stale_ids=[])
        await analyze_stalled_items(session, client)
        client.get_stale_in_progress_items.assert_called_once_with(None, 3)

    @pytest.mark.asyncio
    async def test_items_summary_built_correctly(self):
        session = _make_session(supports_sampling=True)
        session.create_message = AsyncMock(return_value=_make_mcp_result(VALID_LLM_JSON))
        client = _make_client()
        result = await analyze_stalled_items(session, client, stale_days=3)
        assert result["stalledItemCount"] == 2
        titles = [i["title"] for i in result["stalledItems"]]
        assert "Fix auth bug" in titles
        assert "Build dashboard" in titles

    @pytest.mark.asyncio
    async def test_skips_mcp_call_when_not_supported(self):
        session = _make_session(supports_sampling=False)
        client = _make_client(stale_ids=[])
        await analyze_stalled_items(session, client, stale_days=3)
        session.create_message.assert_not_called()

    @pytest.mark.asyncio
    async def test_custom_stale_days_passed_to_client(self):
        session = _make_session(supports_sampling=False)
        client = _make_client(stale_ids=[])
        await analyze_stalled_items(session, client, stale_days=7)
        client.get_stale_in_progress_items.assert_called_once_with(None, 7)