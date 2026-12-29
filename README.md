# HomeLab Sentinel

AI-powered Windows diagnostics assistant using **MCP** (Model Context Protocol) + **lightweight RAG**.

## Architecture
- **MCP Server** (`mcp_server/`): 4 read-only Windows inspection tools + 2 resources
- **RAG** (`agent/rag.py`): FastEmbed (`BAAI/bge-small-en-v1.5`) + SQLite-vec over `runbooks/*.md`
- **Agent** (`agent/client.py`): OpenAI-compatible local LLM (LM Studio on port 1235) with tool calling + citation-grounded synthesis

## MCP Tools
| Tool | Purpose |
|---|---|
| `get_system_overview` | CPU, RAM, uptime, host info |
| `list_failed_services` | Stopped automatic Windows services + unhealthy Docker containers |
| `get_service_logs(name, lines)` | Docker logs or Windows Event Log entries |
| `get_disk_usage(path)` | Disk usage for `C:/` or allowlisted path |

## Safety
- No `shell=True`; commands passed as argument lists
- Unit name regex validation (`^[a-zA-Z0-9_.@-]{1,64}$`)
- Path allowlist (drive roots + user home)
- Secret redaction in logs
- Read-only by construction — no write/restart tools

## Run
1. Start LM Studio local server on `http://localhost:1235/v1` with `qwen2.5-7b-instruct`
2. `python -m agent.rag`
3. `.\run_agent.ps1 "Is my disk almost full?"`
