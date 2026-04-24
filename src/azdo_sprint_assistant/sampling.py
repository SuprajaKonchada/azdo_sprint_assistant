"""
MCP sampling support for Azure DevOps Sprint Assistant.

Strategy:
  1. Try MCP sampling (session.create_message) if the client supports it.
  2. If the client does NOT advertise sampling capability → fall back to Groq.
  3. If the client advertises sampling but returns empty/fails → fall back to Groq.

Rationale:
  Some MCP clients (e.g., Cursor) claim sampling support but do not actually
  execute LLM calls. This dual-path ensures reliability.
"""

import json
import re
import mcp.types as types
from mcp.server.session import ServerSession
from groq import Groq

from .azdo_client import AzureDevOpsClient

async def analyze_stalled_items(
    session: ServerSession,
    client: AzureDevOpsClient,
    iteration_path: str | None = None,
    stale_days: int = 3,
) -> dict:
    """
    Fetch active items with no updates for `stale_days` days and analyze
    whether they are truly stalled.

    Tries MCP sampling first; falls back to Groq if:
      - client does not advertise sampling capability, OR
      - client advertises sampling but returns an empty / failed response.
    """
    stale_ids = await client.get_stale_in_progress_items(iteration_path, stale_days)

    if not stale_ids:
        return {
            "stalledItemCount": 0,
            "message": f"No 'In Progress' items found with {stale_days}+ days without an update.",
            "suggestions": [],
        }

    raw_items = await client.get_work_items_batch(stale_ids)
    items_summary = []
    for item in raw_items:
        fields = item.get("fields", {})
        items_summary.append(
            {
                "id": item.get("id"),
                "title": fields.get("System.Title"),
                "assignedTo": client.extract_display_name(fields.get("System.AssignedTo")),
                "state": fields.get("System.State"),
                "storyPoints": fields.get("Microsoft.VSTS.Scheduling.StoryPoints"),
                "daysSinceUpdate": client.days_since(fields.get("System.ChangedDate")),
                "workItemType": fields.get("System.WorkItemType"),
                "priority": fields.get("Microsoft.VSTS.Common.Priority"),
                "tags": fields.get("System.Tags", ""),
            }
        )

    # Try MCP sampling if client claims to support it
    client_supports_sampling = session.check_client_capability(
        types.ClientCapabilities(sampling=types.SamplingCapability())
    )

    if client_supports_sampling:
        mcp_result = await _analyze_with_mcp_sampling(session, items_summary, stale_days)

        # If MCP returned a real answer, use it
        if mcp_result.get("samplingUsed") is True:
            return mcp_result

        # MCP claimed support but returned empty/failed - Groq
        print(
            f"[sampling] MCP path failed ({mcp_result.get('message') or mcp_result.get('error')}). "
            "Falling back to Groq."
        )

    # Groq fallback
    return await _analyze_with_groq(items_summary, stale_days)


# MCP sampling path
async def _analyze_with_mcp_sampling(
    session: ServerSession,
    items_summary: list[dict],
    stale_days: int,
) -> dict:
    """
    Perform stalled item analysis using MCP sampling (host LLM).
    Args:
        session (ServerSession): MCP session for LLM invocation
        items_summary (list[dict]): Structured work item data
        stale_days (int): Staleness threshold
    Returns:
        dict: Result with samplingUsed flag indicating success/failure
    """
    sampling_prompt = _build_prompt(items_summary, stale_days)
    llm_response_text = ""

    try:
        result = await session.create_message(
            messages=[
                types.SamplingMessage(
                    role="user",
                    content=types.TextContent(type="text", text=sampling_prompt),
                )
            ],
            max_tokens=1000,
            system_prompt=(
                "You are a precise agile coach assistant. "
                "Respond only with valid JSON as instructed. No markdown, no explanation."
            ),
        )

        llm_response_text = _sampling_result_to_text(result)

        # Empty response — signal fallback needed
        if not llm_response_text.strip():
            return {
                "stalledItemCount": len(items_summary),
                "stalledItems": items_summary,
                "samplingUsed": False,
                "samplingBackend": "mcp",
                "message": "LLM returned empty response",
            }

        llm_analysis = _parse_json(llm_response_text)

        return {
            "stalledItemCount": len(items_summary),
            "stalledItems": items_summary,
            "samplingUsed": True,
            "samplingBackend": "mcp",
            "model": result.model,
            "stopReason": result.stopReason,
            "llmAnalysis": llm_analysis,
            "rawResponseText": llm_response_text,
        }

    except Exception as e:
        return {
            "stalledItemCount": len(items_summary),
            "stalledItems": items_summary,
            "samplingUsed": False,
            "samplingBackend": "mcp",
            "error": f"MCP sampling failed: {str(e)}",
            "rawResponseText": llm_response_text or None,
        }


# Groq fallback path
async def _analyze_with_groq(
    items_summary: list[dict],
    stale_days: int,
) -> dict:
    """
    Perform stalled item analysis using Groq API.
    Returns:
        dict: Same structure as MCP path for consistency
    """
    sampling_prompt = _build_prompt(items_summary, stale_days)

    groq_client = Groq()

    response = groq_client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        max_tokens=1000,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a precise agile coach assistant. "
                    "Respond only with valid JSON as instructed. No markdown, no explanation."
                ),
            },
            {
                "role": "user",
                "content": sampling_prompt,
            },
        ],
    )

    llm_response_text = response.choices[0].message.content or ""

    if not llm_response_text.strip():
        return {
            "stalledItemCount": len(items_summary),
            "stalledItems": items_summary,
            "samplingUsed": False,
            "samplingBackend": "groq",
            "message": "Groq returned empty response",
        }

    try:
        llm_analysis = _parse_json(llm_response_text)
    except Exception as e:
        return {
            "stalledItemCount": len(items_summary),
            "stalledItems": items_summary,
            "samplingUsed": False,
            "samplingBackend": "groq",
            "error": f"Failed to parse Groq response: {str(e)}",
            "rawResponseText": llm_response_text,
        }

    return {
        "stalledItemCount": len(items_summary),
        "stalledItems": items_summary,
        "samplingUsed": True,
        "samplingBackend": "groq",
        "model": response.model,
        "stopReason": response.choices[0].finish_reason,
        "llmAnalysis": llm_analysis,
        "rawResponseText": llm_response_text,
    }

def _build_prompt(items_summary: list[dict], stale_days: int) -> str:
    """Single prompt used by both MCP sampling and Groq paths."""
    return f"""You are an agile sprint coach analyzing work items that appear stalled.

The following {len(items_summary)} work items are currently "In Progress" in Azure DevOps
but have had NO updates for {stale_days}+ days:

{json.dumps(items_summary, indent=2)}

For each item, analyze:
1. Is this likely TRULY STALLED (needs follow-up) or just a stable long-running task?
2. What is the recommended follow-up action?
3. Who should be contacted and what should they be asked?
4. Suggest a standup question the team lead can ask.

Return a valid JSON object with this structure:
{{
  "stalled_items": [
    {{
      "id": <work item id>,
      "title": "<title>",
      "stall_likelihood": "HIGH | MEDIUM | LOW",
      "reasoning": "<brief explanation>",
      "recommended_action": "<what to do>",
      "contact_person": "<assignee name>",
      "standup_question": "<question to ask>"
    }}
  ],
  "summary": "<overall assessment>"
}}

Do not leave the response empty. Return only JSON."""

def _parse_json(text: str) -> dict:
    """
    Extract and parse the first JSON object found in an LLM response.
    Args:
        text (str): The raw text response from the LLM.
    Returns:
        dict: The parsed JSON object.
    """
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("No JSON object found in LLM response")
    return json.loads(match.group(0))

def _sampling_result_to_text(result: types.CreateMessageResult) -> str:
    """
    Extract plain text from an MCP sampling result.
    Args:
        result (types.CreateMessageResult): The result object returned by session.create_message.
    Returns:
        str: The extracted text content, or an empty string if no text found.
    """
    content = result.content

    if isinstance(content, types.TextContent):
        return content.text

    text = getattr(content, "text", None)
    if isinstance(text, str):
        return text

    raise ValueError(f"Sampling returned non-text content: {type(content).__name__}")