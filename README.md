# Archon

**Architecture Generation & Structural Conformance Platform**

Archon is an automated architectural intelligence platform that checks existing Python codebases for structural violations (layering breaches, circular dependencies, architectural drift), classifies modules semantically, generates software architectures from SRS requirements, and powers the Archon Copilot IDE.

---

## Core Capabilities

- **Conformance Checking (`conformance/`)**: Deterministic AST dependency extraction (`extraction.py`), NetworkX graph building and Tarjan SCC cycle detection (`graph.py`), and JSON-contract rule validation (`checker.py`) with health scoring and vis-network reporting (`visualize.py`).
- **Studio & Self-Healing (`conformance/studio/`, `conformance/healing/`)**: FastAPI conformance studio service, blueprint/architecture conversion, and guarded automated violation healing.
- **CLI & Local Runner (`cli/`, `cli/runner/`)**: `archon` CLI (`check`, `self-check`, `runner`, `tui`, CI approval gate, and CI heal) plus a local aiohttp WebSocket PTY runner on `127.0.0.1:7337`.
- **Archon Copilot IDE (`copilot_ide/`)**:
  - **Next.js Frontend (`frontend/`)**: RAG explorer, Code IDE, ArcGen Studio, Conformance Studio, and Evaluation Dashboard.
  - **Orchestrator Service (`services/orchestrator_service/`)**: Unified FastAPI gateway mounting `conformance/` and `cli/` in-process, providing workspace/GitHub/terminal/agent routers, CI approval bots, and bundled SCIP AST indexing + lexical search fallback when standalone `ingestion-service` / `rag-service` containers are not deployed.
  - **ArcGen Service (`services/arcgen_service/`)**: Separate FastAPI microservice (`google-adk` + `litellm`) for SRS-to-architecture synthesis and ATAM/MAAD tradeoff evaluation.
  - **RAG, Ingestion & Evaluation (`services/rag_service/`, `services/ingestion_service/`, `services/evaluation_service/`)**: Hybrid BM25 + ChromaDB + Cross-Encoder search, OpenAPI/Markdown/SCIP chunking, and opt-in `eval` Docker Compose profile.

---

## Quick Start

### 1. Installation (Conformance Engine & CLI)

```bash
pip install -r requirements.txt
pip install -e .
```

### 2. Verify Self-Conformance

```bash
archon self-check
```

### 3. Check a Codebase

```bash
archon check test_codebases/ecommerce_platform -o audit_report.html
```

More CLI flags and commands are documented in [docs/cli_commands.md](docs/cli_commands.md).

### 4. Start Archon Copilot IDE Stack

```bash
cd copilot_ide
docker compose up -d
# Optional evaluation service profile:
docker compose --profile eval up -d
```

- Web UI: `http://localhost:3000`
- Orchestrator + Conformance API: `http://localhost:8000`
- RAG Service: `http://localhost:8001`
- Ingestion Service: `http://localhost:8002`
- ArcGen Service: `http://localhost:8004`

---

## Project Structure

```text
Archon/
├── conformance/                  # Core AST extraction, graph/cycle engine, checker, schemas, fixtures, studio, healing
├── cli/                          # Top-level `archon` CLI, TUI, approval gate, CI heal, and local runner (`cli/runner/`)
├── copilot_ide/                  # Next.js frontend + FastAPI microservices + Azure/ops/eval scripts + benchmarks + docs
├── context/                      # Repository map (CODEBASE_MAP.md)
├── docs/                         # CLI command reference (`cli_commands.md`)
├── experiments/                  # Classifier evaluation harness (`classifier_eval/`)
├── jenkins/                      # Jenkins CI container & JCasC configuration
├── kube-pred/                    # Runtime Kubernetes/Prometheus anomaly detection module
├── test_codebases/               # Sample codebases (e.g. ecommerce_platform)
├── Jenkinsfile                   # CI pipeline (self-check, test suites, audit, Azure deploy)
├── pyproject.toml                # Python package definition (`archon` console script)
└── requirements.txt              # Root Python dependencies
```
