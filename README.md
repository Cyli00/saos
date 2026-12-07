# saos

Agent-driven optical design workflow: explores and optimizes on `rtc` (float64 ray-tracing core, Windows & macOS), verifies and delivers on Zemax OpticStudio 2024 R1.

```bash
uv sync
uv run saos --help
uv run saos api
uv run saos backends
uv run saos daemon start --backend rtc
```

- Agent workflow skill: [.agents/skills/saos/SKILL.md](.agents/skills/saos/SKILL.md)
- Repo conventions: [AGENTS.md](AGENTS.md)
- Open items: [todo.json](todo.json)
