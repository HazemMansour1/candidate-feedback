# Optional local Langfuse dashboard

Start Docker Desktop in Linux container mode. From the repository root, run

```powershell
uv run --no-sync python integrations/langfuse/local.py start
uv run --no-sync python integrations/langfuse/local.py status
```

The first start downloads images and runs database migrations. Wait for
[health](http://localhost:3000/api/public/health) to report OK, then open
[Langfuse](http://localhost:3000). Sign in as `recruiter@example.com`.
To display your generated password in a private terminal, run

```powershell
uv run --no-sync python integrations/langfuse/local.py password
```

Select **Candidate Feedback**. Step 3.1 sets up an empty project.
The agent does not export traces yet. Use only fictional data for experiments.

Stop the services when finished. This keeps the data in Docker volumes.

```powershell
uv run --no-sync python integrations/langfuse/local.py stop
```

## Local configuration

- The [official Compose guide](https://langfuse.com/self-hosting/deployment/docker-compose)
  covers sizing. This demo uses web, worker, PostgreSQL, ClickHouse, Redis and
  MinIO. It omits the AI gateway because the app calls Ollama directly.
- Only the dashboard and API port is published, on `127.0.0.1:3000`.
  Signups and Langfuse telemetry are disabled. Use a trusted personal machine.
- Keep `%LOCALAPPDATA%\candidate-feedback\langfuse.env` private
  (`~/.config/candidate-feedback/langfuse.env` on Linux and macOS).
  It contains passwords, API keys and encryption material. Keep it with your
  backups. Replacing it will not rotate existing database credentials.
- Avoid sharing the output of Docker inspection or expanded Compose config
  commands. They can include secrets. Monitor free disk space as data grows.
