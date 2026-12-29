# HomeLab Sentinel

AI-powered Windows diagnostics assistant built with Model Context Protocol (MCP) and lightweight RAG.

## Architecture
- MCP Server (`mcp_server/`): 4 read-only tools + 2 resources via FastMCP.
  - `get_system_overview` - CPU, RAM, uptime
  - `list_failed_services` - stopped Automatic Windows services + unhealthy Docker containers
  - `get_service_logs(name, lines)` - Docker logs or Windows Event Log entries
  - `get_disk_usage(path)` - disk usage for C:/ or allowlisted paths
  - Resources: `system://overview`, `system://disk`
- RAG (`agent/rag.py`): chunks `runbooks/*.md` by heading, embeds with FastEmbed (`BAAI/bge-small-en-v1.5`), stores vectors in SQLite (`sqlite-vec`), retrieves top-4 chunks.
- Agent (`agent/client.py`): OpenAI-compatible client via LM Studio (`http://127.0.0.1:1235/v1`), tool calling with a 3-call cap, and evidence-backed synthesis with `[tool:...]` and `[runbook:...]` citations.

## Safety Boundary
- No `shell=True`; all commands passed as argument lists.
- Service names validated by regex.
- Path allowlist (drive roots and user home).
- Read-only by design - no restart/write tools in v1.

## Run
1. Start LM Studio Local API server on `http://127.0.0.1:1235/v1` with `qwen2.5-7b-instruct-1m`.
2. Activate venv:
   `.\.venv\Scripts\Activate.ps1`
3. Install deps:
   `pip install -r requirements.txt`
4. Build index:
   `python -m agent.rag`
5. Verify tools:
   `python scripts\verify_tools.py`
6. Ask a question:
   `.\run_agent.ps1 "Is my disk almost full?"`

## Demo Scenarios
- Healthy disk: `.\run_agent.ps1 "Is my disk almost full?"`
- CPU fault: run `python scripts\demo_break.py` in one terminal, then `.\run_agent.ps1 "Is anything wrong with my machine?"` in another.
