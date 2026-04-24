# Azure DevOps Sprint Assistant — MCP Server

An MCP (Model Context Protocol) server that connects Claude to Azure DevOps,
letting your team ask natural-language questions about sprint status, blockers, and work items.

## Quick Start

### 1. Clone and install

From your project root(azdo_sprint_assistant):
```bash
# create virtual environment
python -m venv venv

# activate it (Windows)
venv\Scripts\activate

# install everything
pip install -e .[dev]
```

### 2. Configure environment

**Creating a PAT:** Go to `https://dev.azure.com/{org}/_usersSettings/tokens`

**Getting a Groq API key:** Go to `https://console.groq.com/keys`

```bash
# copy the example file
cp .env.example .env

# Windows
copy .env.example .env
```

Add your credentials to `.env`:
```
AZDO_ORGANIZATION=your_org
AZDO_PROJECT=your_project
AZDO_TEAM=your_team
AZDO_PAT=your_pat_here
AZDO_AREA_PATH=your_area_path
GROQ_API_KEY=your_groq_key_here
```

### 3. Connect MCP Inspector and run the server (for testing)

```bash
npx @modelcontextprotocol/inspector python -m azdo_sprint_assistant.server
```

### 4. Add to Claude Desktop

Add all the neccesary contents into your Claude Desktop config at:
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`

---

### 5. What You Can Ask Claude

After connecting, ask Claude:

- **"What's the sprint status?"** → calls `get_sprint_summary`
- **"Who is blocked?"** → calls `find_blockers`
- **"Show me sprint 6 details"** → reads `azdo://sprint/current`
- **"Log my standup for task 1234 — done API integration, today working on tests, no blockers"** → calls `log_standup_update`
- **"Generate today's standup report"** → invokes `daily_standup_report` prompt
- **"Give me full details on work item 5678"** → reads `azdo://workitem/5678`
- **"Analyze stalled items"** → calls `analyze_stalled_items` — uses MCP sampling if supported by the client, otherwise falls back to Groq (`llama-3.3-70b-versatile`) automatically

---

### 6. Sampling — How It Works

The `analyze_stalled_items` tool uses a **hybrid sampling strategy**:

| Step | What happens |
|------|-------------|
| **1. Server → Client** | Server fetches stale "In Progress" items from Azure DevOps and builds a structured analysis payload |
| **2. Client → LLM** | If the MCP client supports sampling, it forwards the payload to the connected LLM |
| **3. LLM → Client** | LLM returns stall likelihood, recommended actions, and standup questions per item |
| **4. Client → Server** | Result is returned to the server and included in the tool response |

> **Fallback:** If the connected MCP client does not support sampling,
> the server automatically calls Groq directly using `GROQ_API_KEY`. The output is identical.

---

### 7. Project Structure

```
azdo-sprint-assistant/
├── src/azdo_sprint_assistant/
│   ├── azdo_client.py       # Azure DevOps REST API client
│   ├── prompts.py           # MCP Prompts (standup report template)
│   ├── resources.py         # MCP Resources (read-only sprint data)
│   ├── sampling.py          # MCP Sampling with Groq fallback (analyzes stalled items)
│   ├── server.py            # MCP server bootstrap + registration
│   └── tools.py             # MCP Tools (queries + write operations)
├── tests/
│   ├── test_azdo_client.py
│   ├── test_sampling.py 
│   └── test_tools.py
├── .env.example
├── .gitignore
├── pyproject.toml
└── README.md

```

## Running Tests

Activate venv
Set PYTHONPATH: set PYTHONPATH=vendor

```bash
# To Run testcases
python -m pytest tests/ -v

# To Run testcases and to see coverage
python -m pytest tests/ --cov=. -v
```

All tests covering client utilities, auth, WIQL generation, and sprint insight logic.