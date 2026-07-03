DeployIQ Agent Dashboard - Clean Installation Guide

This setup guide captures all issues faced in this implementation so new users can avoid them.

Additional design reference:
- See ARCHITECTURE_DESIGN.txt for solution architecture, scenario mapping, and future-state design.

PREREQUISITES
- Windows 10/11
- Git
- Python 3.11
- PostgreSQL 15+
- Ollama

1) CLONE REPOSITORY
- git clone <your-repo-url>
- cd cps-dim-rtos-panelboard/deployiq-agent-dashboard

2) INSTALL PYTHON 3.11
- winget install -e --id Python.Python.3.11
- py -3.11 --version

3) CREATE VENV AND INSTALL DEPENDENCIES
- py -3.11 -m venv .venv
- .\.venv\Scripts\Activate.ps1
- python -m pip install --upgrade pip setuptools wheel
- pip install -r backend/requirements.txt

If PowerShell blocks activation:
- Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser

4) INSTALL POSTGRESQL
- winget install -e --id PostgreSQL.PostgreSQL
- Create DB: deployiq
- Update backend/.env DATABASE_URL if credentials/port differ.

Default DSN:
- postgresql://postgres:postgres@localhost:5432/deployiq

Notes:
- pgvector is optional.
- App falls back to JSONB similarity when pgvector is unavailable.
- If DB_REQUIRED=false and DB is unavailable, app runs in in-memory mode.

5) INSTALL OLLAMA
- winget install -e --id Ollama.Ollama
- Open a new terminal
- ollama --version

If command not recognized:
- & "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" --version

Pull model:
- ollama pull llama3.2:3b
- ollama list
- ollama run llama3.2:3b "hello"

6) CONFIGURE ENV
- Copy-Item backend/.env.example backend/.env

Recommended local-first config in backend/.env:
- MODEL_PROVIDER=ollama
- ENABLE_MODEL_FALLBACK=false
- FALLBACK_MODEL_PROVIDER=gemini
- OLLAMA_BASE_URL=http://localhost:11434
- OLLAMA_MODEL=llama3.2:3b
- DATABASE_URL=postgresql://postgres:postgres@localhost:5432/deployiq
- DB_REQUIRED=false
- AUTO_START_LOCAL_POSTGRES=true
- LOCAL_PG_BIN=C:\Program Files\PostgreSQL\17\bin
- LOCAL_PG_DATA_DIR=.\.pgdata

Optional Gemini config:
- GEMINI_API_KEY=<your-key>
- GEMINI_MODEL=gemini-2.0-flash
- GEMINI_FALLBACK_MODELS=gemini-2.0-flash,gemini-1.5-flash-latest,gemini-1.5-flash
- GEMINI_API_BASE=https://generativelanguage.googleapis.com/v1beta

Optional connectors:
- GITHUB_TOKEN=<github-pat>
- CONFLUENCE_BASE_URL=https://yourcompany.atlassian.net
- CONFLUENCE_EMAIL=<email>
- CONFLUENCE_API_TOKEN=<token>

Private GitHub repositories
- Direct link ingestion for private GitHub repo URLs now uses GitHub API when GITHUB_TOKEN is set.
- If token is missing, API returns status=auth_required with guidance instead of misleading 404 blocked.
- Recommended approach: use GitHub connector panel and provide owner/repo/token explicitly.

Corporate SSL handling:
- Temporary unblock: VERIFY_SSL=false
- Proper fix: REQUESTS_CA_BUNDLE=C:/path/to/company-ca-chain.pem and VERIFY_SSL=true

7) RUN BACKEND
- .\.venv\Scripts\Activate.ps1
- uvicorn backend.app:app --reload --host 0.0.0.0 --port 8090
- UI: http://127.0.0.1:8090
- Health: http://127.0.0.1:8090/api/health

Health status interpretation:
- storage=postgres+pgvector: best mode (persistent DB with vector extension)
- storage=postgres-without-pgvector: good mode (persistent DB, vector fallback logic active)
- storage=in-memory-fallback: degraded mode (DB unreachable/misconfigured)
- Auto-reconnect behavior: if backend starts in in-memory-fallback and DB comes back later, backend now auto-promotes back to Postgres mode on subsequent API calls.
- Auto-start behavior: when DB is unreachable and local cluster path is configured, backend attempts `pg_ctl start` automatically before falling back to in-memory mode.

Optional: Enable pgvector (Windows + PostgreSQL 17)
- Current verified state in this setup:
	- PostgreSQL version: 17.10
	- pgvector extension not installed in server share/extension directory
	- Error seen on CREATE EXTENSION:
		extension "vector" is not available
		Could not open extension control file ...\vector.control
- This is optional. App works in postgres-without-pgvector mode.
- To enable pgvector, install extension binaries that match your exact PostgreSQL major version (17) and architecture, then run:
	- CREATE EXTENSION IF NOT EXISTS vector;
	- SELECT extname FROM pg_extension WHERE extname='vector';
- After extension install and SQL enablement, restart backend and verify health shows:
	- storage=postgres+pgvector
	- vector_enabled=true

Practical install path (StackBuilder)
- StackBuilder executable (verified): C:\Program Files\PostgreSQL\17\bin\stackbuilder.exe
- Open it from Start menu or run this in PowerShell:
	- & "C:\Program Files\PostgreSQL\17\bin\stackbuilder.exe"
- In StackBuilder:
	1) Select local PostgreSQL 17 instance
	2) Go to Spatial Extensions / Add-ons (category names may vary)
	3) Choose pgvector package matching PostgreSQL 17 and x64
	4) Install and finish
- Then verify extension files exist:
	- C:\Program Files\PostgreSQL\17\share\extension\vector.control
- Enable in DB:
	- psql "postgresql://postgres:postgres@127.0.0.1:5432/deployiq" -c "CREATE EXTENSION IF NOT EXISTS vector;"
	- psql "postgresql://postgres:postgres@127.0.0.1:5432/deployiq" -c "SELECT extname FROM pg_extension WHERE extname='vector';"

TROUBLESHOOTING
1. ollama not recognized
- Open new terminal after install.
- Use absolute path under AppData\Local\Programs\Ollama.

2. SSL CERTIFICATE_VERIFY_FAILED (self-signed chain)
- Set VERIFY_SSL=false for local dev.
- Then configure REQUESTS_CA_BUNDLE and set VERIFY_SSL=true.

3. Gemini 404 model not found
- Use GEMINI_MODEL=gemini-2.0-flash.
- Keep GEMINI_FALLBACK_MODELS populated.

4. Gemini 429 too many requests
- Switch primary to ollama or enable fallback to ollama.

5. Env changes not applied
- Stop and restart uvicorn. Env loads at startup.

6. PostgreSQL errors
- Verify service status.
- Verify DATABASE_URL credentials and database.
- Keep DB_REQUIRED=false for resilient startup.

7. Health API shows storage=in-memory-fallback with Socket is not connected (10057)
- This means backend started, but PostgreSQL is not reachable on host/port from DATABASE_URL.
- Start PostgreSQL service from Services panel (services.msc), then restart backend.
- Verify host and port in backend/.env DATABASE_URL (default localhost:5432).
- If PostgreSQL was installed with a different port, update DATABASE_URL accordingly.
- If local SSL/proxy policies interfere, keep local DATABASE_URL using localhost and do not route DB through proxy settings.
- Confirm database deployiq exists and user credentials are correct.

8. PostgreSQL is not visible in Services
- PostgreSQL may be installed as binaries only (no Windows service registered).
- Find binaries (adjust version if needed): C:\Program Files\PostgreSQL\<version>\bin
- Example found in this setup: C:\Program Files\PostgreSQL\17\bin
- If initdb path fails, discover actual version first:
	powershell -NoProfile -Command "Get-ChildItem -Path 'C:\Program Files\PostgreSQL' -Directory | Select-Object -ExpandProperty FullName"
- Initialize a local data directory (one-time):
	initdb -D .pgdata -U postgres -A scram-sha-256 -W
- Start DB manually from project root:
	pg_ctl -D .pgdata -l .pgdata\server.log start
- Verify listener:
	pg_isready -h 127.0.0.1 -p 5432
- Create DB if missing:
	createdb -h 127.0.0.1 -p 5432 -U postgres deployiq
- Optional: register as Windows service so it appears in Services:
	pg_ctl register -N postgresql-deployiq -D .pgdata
	net start postgresql-deployiq

Quick recovery script (recommended)
- Run from project root:
	powershell -ExecutionPolicy Bypass -File .\tools\start_postgres_and_verify.ps1
- This starts local PostgreSQL from .pgdata, checks pg_isready, and prints /api/health output.

SECURITY
- Never commit real API keys in backend/.env.example.
- Keep secrets only in backend/.env.
- Rotate/revoke any exposed key immediately.

MANDATORY UPDATE POLICY (FUTURE CHANGES)
For every future fix/feature, update these in the same commit:
1) deployiq-agent-dashboard/backend/requirements.txt
2) deployiq-agent-dashboard/backend/.env.example
3) deployiq-agent-dashboard/README_INSTALL.txt

Final closure checklist:
- Dependency changes reflected in requirements
- Env changes reflected in .env.example
- New issue + fix documented in install/troubleshooting guide
