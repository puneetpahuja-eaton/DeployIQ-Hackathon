# DeployIQ Multi-Agent Architecture Design

## System Name
DeployIQ - Multi-Agent Operational Intelligence and Decision Platform

## Design Goal
Create a unified AI-driven platform that ingests product knowledge and live telemetry, detects downtime risk and alarm flooding, generates evidence-based recommendations, reduces unnecessary human involvement, and synchronizes decisions across customers, support, operations, engineering, and vendors.

## Architecture Style
Layered multi-agent architecture with a central orchestrator, shared persistent memory, retrieval-augmented reasoning, and governed decision workflow.

## Actors
1. Operator
2. Approver/Admin
3. Support Engineer
4. Reliability/Operations Engineer
5. Vendor Engineer
6. Customer Success / Customer

## Primary Inputs
1. Telemetry and product events
2. GitHub repositories (private/public)
3. Confluence pages
4. Documentation URLs
5. Uploaded files and manual notes

## Core Components

### 1. Presentation Layer
- Web dashboard for ingestion, chat, analytics, and approvals.
- Role-aware actions through headers (viewer/operator/approver/admin).

### 2. Orchestrator Agent
- Central coordinator that routes requests to the right specialized agents.
- Maintains workflow order from event ingestion to recommendation and approval.

### 3. Specialized Agents
- Ingestion Agent: pulls and normalizes data from GitHub, Confluence, docs URLs, files, and text.
- Incident Detection Agent: identifies early downtime risk from critical/error event patterns.
- Correlation and Prioritization Agent: clusters repetitive alarms, scores urgency/impact, flags alarm floods.
- Recommendation Agent: combines live signals plus retrieved knowledge to suggest actions.
- Governance/Human-in-Loop Agent: decides whether action is auto-recommended or requires approval.
- Customer Communication Agent: converts technical recommendations into customer-safe next steps.
- Stakeholder Sync Agent: creates aligned summaries for support, operations, engineering, and vendor teams.

### 4. Shared Services
- Retrieval Engine: chunks content and retrieves top relevant evidence for each query/incident.
- Context Builder: composes structured prompt context from telemetry plus docs plus code knowledge.
- LLM Router: routes reasoning to Ollama (primary), with optional Gemini/OpenAI-compatible fallback.
- Policy Engine: applies risk thresholds and governance rules.
- Analytics Engine: computes downtime-risk event counts, active devices, alarm-flood indicators, pending decisions.

### 5. Persistence Layer (PostgreSQL)
- sources table: indexed source metadata
- chunks table: searchable chunked content
- telemetry_events table: event history
- chat_messages table: interaction history
- approval_requests table: governed decision requests
- approval_decisions table: human decision trail
- Runs in postgres-without-pgvector mode using JSONB embedding fallback when pgvector is disabled.

## Main End-to-End Flow
1. Event occurs in product/device.
2. Telemetry event is ingested and stored.
3. Detection and prioritization agents evaluate severity, volume, and trend.
4. Orchestrator triggers retrieval of related knowledge from docs/code/runbooks.
5. Recommendation agent generates probable cause and next best action.
6. Governance agent classifies action risk:
   - low risk: direct recommendation to operator/customer
   - high risk: create approval request for human approver
7. After approval or direct action, stakeholder sync agent publishes role-specific summaries.
8. Dashboard shows updated analytics, decision status, and cited evidence.

## How Problem Statements Are Addressed
### 1. Downtime of products
- Detected from recent critical/error telemetry patterns and surfaced with evidence-backed recommendations.

### 2. Flooding of alarms
- Alarm events are clustered and prioritized to reduce noise and improve triage speed.

### 3. Reduce human in loop
- AI prepares evidence and suggested actions; humans are invoked mainly for high-impact approvals.

### 4. Offer decisions directly to customer
- Customer-safe recommendations with supporting rationale are generated from retrieved evidence.

### 5. Synchronization across multiple stakeholders and vendors
- A single evidence base plus role-specific summaries keeps all teams aligned on current status and actions.

## Outputs Produced by System
1. Risk metrics (downtime risk events, alarm flood indicators).
2. AI recommendations (monitor, rollback, escalate, workaround).
3. Approval status (pending, approved, vetoed, executed).
4. Stakeholder-specific sync summaries.
5. Customer-facing action guidance with evidence context.

## Non-Functional and Operational Notes
1. Supports private GitHub ingestion via token.
2. Supports Confluence authenticated ingestion.
3. Supports DB auto-start and fallback resilience patterns.
4. Designed for hackathon demo now, extensible to production with event bus and incident correlation services later.
