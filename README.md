# chan-stocks

AI-assisted technical analysis & Chan Theory (缠论) Morning Report platform (Phase 1 CLI/pipeline + Phase 2 FastAPI, MCP server, and Next.js + TradingView Lightweight Charts v5 UI).

## Quick Start

```bash
# Install dependencies
uv sync --extra dev

# Run tests
uv run pytest -v

# Generate Morning Report (Markdown + HTML + JSON + PNG charts)
uv run chan-stocks run --charts all --print

# Start FastAPI backend
uv run chan-stocks serve --port 8000

# Start interactive Next.js UI (in a second terminal)
cd web && npm install && npm run dev

# Start local MCP server (stdio)
uv run chan-stocks mcp
```

See [docs/SPEC.md](docs/SPEC.md) for the full specification.
