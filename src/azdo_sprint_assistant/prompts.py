"""
MCP Prompts for Azure DevOps Sprint Assistant.

Prompts are reusable message templates that the AI host can invoke with arguments.
Unlike tools, prompts don't execute code — they produce a structured message sequence
that guides the LLM to use the right tools and resources in the right order.

Prompt defined here:
  daily_standup_report — orchestrates sprint + blocked + completed data into a Teams-ready standup report
"""

from mcp.server import Server
from mcp.types import Prompt, PromptArgument, PromptMessage, TextContent, GetPromptResult

def register_prompts(server: Server) -> None:
    """
    Attach all prompt handlers to the MCP server instance.
    Args:
        server (Server): The MCP server to register prompts on.
    Returns:
        None
    """

    @server.list_prompts()
    async def list_prompts() -> list[Prompt]:
        """
        Advertise available prompts to the MCP host.
        Returns:
            list[Prompt]: A list of Prompt objects representing available prompts and their arguments.
        """
        return [
            Prompt(
                name="daily_standup_report",
                description=(
                    "Generates a complete daily standup report for your team. "
                    "Orchestrates: fetch sprint progress → fetch blocked items → "
                    "identify completed-yesterday items → produce a formatted report "
                    "ready to paste into Microsoft Teams or Slack."
                ),
                arguments=[
                    PromptArgument(
                        name="iteration_path",
                        description=(
                            "Full iteration path e.g. 'Cognine-AI-Practice\\\\Sprint 6'. "
                            "Leave blank for the current active sprint."
                        ),
                        required=False,
                    ),
                    PromptArgument(
                        name="team",
                        description=(
                            "Team name for the report header e.g. 'Smart Recruiter Team'. "
                            "Defaults to the configured team."
                        ),
                        required=False,
                    ),
                    PromptArgument(
                        name="report_date",
                        description="Date for the report header (ISO format). Defaults to today.",
                        required=False,
                    ),
                ],
            ),
        ]

    @server.get_prompt()
    async def get_prompt(name: str, arguments: dict | None) -> GetPromptResult:
        """
        Produce the message sequence for a given prompt name and arguments.
        Args:
            name (str): The name of the prompt to generate.
            arguments (dict | None): A dictionary of arguments to customize the prompt.
        Returns:
            GetPromptResult: Contains the description and message sequence for the prompt.
        """
        
        if name == "daily_standup_report":
            return _build_standup_report_prompt(arguments or {})
        raise ValueError(f"Unknown prompt: {name}")

def _build_standup_report_prompt(args: dict) -> GetPromptResult:
    """
    Build the message sequence that guides Claude to produce a standup report.
    Args:
        args (dict): Arguments to customize the prompt, including iteration_path, team, and report_date.
    Returns:
        GetPromptResult: Contains the description and message sequence for the daily standup report prompt.
    """
    iteration_path = args.get("iteration_path", "")
    team = args.get("team", "the team")
    report_date = args.get("report_date", "today")

    iteration_instruction = (
        f"for iteration '{iteration_path}'"
        if iteration_path
        else "for the current active sprint"
    )

    system_message = (
        "You are an agile coach assistant helping the team lead run a fast, "
        "efficient daily standup. Your job is to gather Azure DevOps sprint data "
        "and produce a concise, actionable report. "
        "Be specific — use real work item IDs, assignee names, and story points. "
        "Highlight risks and blockers prominently. "
        "Format the final report so it can be copy-pasted into Microsoft Teams."
    )

    user_message = f"""Please generate a daily standup report for {team} — {iteration_instruction} — dated {report_date}.

Follow these steps IN ORDER:

**Step 1 — Sprint Health**
Call the `get_sprint_summary` tool{f" with iteration_path='{iteration_path}'" if iteration_path else ""} to get sprint progress, completion %, and burndown status.

**Step 2 — Blockers**
Call the `find_blockers` tool to get all blocked items with days-blocked and assignee.

**Step 3 — Work Item Details**
Read the resource `azdo://sprint/current/workitems` to get full state breakdown and identify items completed in the last 24 hours (System.ChangedDate within yesterday).

**Step 4 — Format Report**
Using the data gathered above, produce a standup report in this format:

---
## Daily Standup — {team} — {{date}}
**Sprint:** {{sprint_name}} | **Progress:** {{completion_pct}}% | **Days Left:** {{days_remaining}}

### Completed Yesterday
{{list items where state changed to Done/Closed in last 24h, with ID, title, assignee}}

### In Progress Today
{{list active items with assignee — highlight any that haven't been updated in 2+ days}}

### Blockers & Impediments
{{list blocked items with: ID, title, assignee, days blocked, suggested action}}

### Sprint Risks
{{list at-risk items: unestimated stories, stale active items, items not yet started}}

### Sprint Snapshot
- Story Points: {{done}}/{{total}} ({{pct}}%)
- Burndown: {{status}}
- State Summary: {{new}} New | {{active}} Active | {{done_count}} Done

---
*Generated by Azure DevOps Sprint Assistant*
"""

    return GetPromptResult(
        description=f"Daily standup report for {team} — {report_date}",
        messages=[
            PromptMessage(
                role="user",
                content=TextContent(type="text", text=f"[SYSTEM]: {system_message}"),
            ),
            PromptMessage(
                role="user",
                content=TextContent(type="text", text=user_message),
            ),
        ],
    )
