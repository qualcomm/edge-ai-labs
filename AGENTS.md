# Repository conventions

- Preserve unrelated work and keep changes within the requested repository.
- Use existing requirements and build scripts; keep shared platform code separate from robot configuration.
- Run focused checks and report what was actually verified. Keep tool output concise; inspect detailed logs only on failure.
- Hardware operations require the user's requested checkpoint. Do not infer permission to deploy, start robot drivers, or send motion commands from a setup task.
- Keep agent instructions and skills canonical here and in `.agents/skills`; do not duplicate them for individual agents.
