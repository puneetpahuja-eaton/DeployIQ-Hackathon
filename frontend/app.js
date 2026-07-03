const linksInput = document.getElementById("linksInput");
const ingestLinksBtn = document.getElementById("ingestLinksBtn");
const linkResults = document.getElementById("linkResults");

const sourceName = document.getElementById("sourceName");
const textInput = document.getElementById("textInput");
const ingestTextBtn = document.getElementById("ingestTextBtn");
const textResult = document.getElementById("textResult");

const fileInput = document.getElementById("fileInput");
const uploadBtn = document.getElementById("uploadBtn");
const uploadResult = document.getElementById("uploadResult");

const chatWindow = document.getElementById("chatWindow");
const chatInput = document.getElementById("chatInput");
const chatBtn = document.getElementById("chatBtn");

const refreshSourcesBtn = document.getElementById("refreshSourcesBtn");
const sourcesTable = document.getElementById("sourcesTable");

const ghOwner = document.getElementById("ghOwner");
const ghRepo = document.getElementById("ghRepo");
const ghBranch = document.getElementById("ghBranch");
const ghMaxFiles = document.getElementById("ghMaxFiles");
const ghToken = document.getElementById("ghToken");
const ingestGithubBtn = document.getElementById("ingestGithubBtn");
const ghResult = document.getElementById("ghResult");

const confBase = document.getElementById("confBase");
const confEmail = document.getElementById("confEmail");
const confToken = document.getElementById("confToken");
const confCql = document.getElementById("confCql");
const ingestConfluenceBtn = document.getElementById("ingestConfluenceBtn");
const confResult = document.getElementById("confResult");

const refreshAnalyticsBtn = document.getElementById("refreshAnalyticsBtn");
const analyticsResult = document.getElementById("analyticsResult");

const roleInput = document.getElementById("roleInput");
const actorInput = document.getElementById("actorInput");
const cohortInput = document.getElementById("cohortInput");
const rollbackSummary = document.getElementById("rollbackSummary");
const proposeRollbackBtn = document.getElementById("proposeRollbackBtn");
const refreshApprovalsBtn = document.getElementById("refreshApprovalsBtn");
const approvalsResult = document.getElementById("approvalsResult");
const approvalIdInput = document.getElementById("approvalIdInput");
const approvalCommentInput = document.getElementById("approvalCommentInput");
const approveBtn = document.getElementById("approveBtn");
const vetoBtn = document.getElementById("vetoBtn");

function roleHeaders() {
  return {
    "Content-Type": "application/json",
    "X-Role": roleInput?.value?.trim() || "operator",
    "X-Actor": actorInput?.value?.trim() || "deployiq-agent",
  };
}

function addMessage(role, text) {
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  div.textContent = text;
  chatWindow.appendChild(div);
  chatWindow.scrollTop = chatWindow.scrollHeight;
}

async function refreshSources() {
  const r = await fetch("/api/sources");
  const data = await r.json();

  sourcesTable.innerHTML = "";
  for (const s of data.sources || []) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${s.source_type}</td>
      <td>${s.source_name}</td>
      <td>${s.status}</td>
      <td>${new Date(s.created_at).toLocaleString()}</td>
    `;
    sourcesTable.appendChild(tr);
  }
}

ingestLinksBtn.addEventListener("click", async () => {
  const links = linksInput.value
    .split("\n")
    .map((x) => x.trim())
    .filter(Boolean);

  if (!links.length) {
    linkResults.textContent = "Please add at least one URL.";
    return;
  }

  linkResults.textContent = "Checking links and indexing...";

  const r = await fetch("/api/ingest/links", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ links }),
  });
  const data = await r.json();
  linkResults.textContent = JSON.stringify(data, null, 2);
  await refreshSources();
});

ingestTextBtn.addEventListener("click", async () => {
  const txt = textInput.value.trim();
  if (!txt) {
    textResult.textContent = "Please add text to ingest.";
    return;
  }

  textResult.textContent = "Indexing text...";
  const r = await fetch("/api/ingest/text", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      source_name: sourceName.value || "manual-input",
      text: txt,
    }),
  });
  const data = await r.json();
  textResult.textContent = JSON.stringify(data, null, 2);
  await refreshSources();
});

uploadBtn.addEventListener("click", async () => {
  const file = fileInput.files[0];
  if (!file) {
    uploadResult.textContent = "Please choose a file first.";
    return;
  }

  uploadResult.textContent = "Uploading and indexing file...";
  const formData = new FormData();
  formData.append("file", file);

  const r = await fetch("/api/ingest/file", {
    method: "POST",
    body: formData,
  });
  const data = await r.json();
  uploadResult.textContent = JSON.stringify(data, null, 2);
  await refreshSources();
});

chatBtn.addEventListener("click", async () => {
  const q = chatInput.value.trim();
  if (!q) {
    return;
  }

  addMessage("user", q);
  chatInput.value = "";

  const r = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message: q, top_k: 6 }),
  });
  const data = await r.json();

  const citations = (data.citations || [])
    .map((c) => `- ${c.source}`)
    .join("\n");

  const responseText = citations
    ? `${data.answer}\n\nSources:\n${citations}`
    : data.answer;

  addMessage("assistant", responseText);
});

refreshSourcesBtn.addEventListener("click", refreshSources);

ingestGithubBtn?.addEventListener("click", async () => {
  if (!ghOwner.value.trim() || !ghRepo.value.trim()) {
    ghResult.textContent = "owner and repo are required";
    return;
  }

  const parsedMax = Number.parseInt((ghMaxFiles?.value || "100").trim(), 10);
  const maxFiles = Number.isFinite(parsedMax) && parsedMax >= 0 ? parsedMax : 100;

  ghResult.textContent = "Ingesting GitHub repository...";
  const r = await fetch("/api/connectors/github/repo", {
    method: "POST",
    headers: roleHeaders(),
    body: JSON.stringify({
      owner: ghOwner.value.trim(),
      repo: ghRepo.value.trim(),
      branch: (ghBranch.value || "main").trim(),
      token: ghToken.value.trim() || null,
      max_files: maxFiles,
    }),
  });
  const data = await r.json();
  ghResult.textContent = JSON.stringify(data, null, 2);
  await refreshSources();
});

ingestConfluenceBtn?.addEventListener("click", async () => {
  if (!confBase.value.trim() || !confEmail.value.trim() || !confToken.value.trim()) {
    confResult.textContent = "base url, email, and api token are required";
    return;
  }

  confResult.textContent = "Ingesting Confluence pages...";
  const r = await fetch("/api/connectors/confluence/search", {
    method: "POST",
    headers: roleHeaders(),
    body: JSON.stringify({
      base_url: confBase.value.trim(),
      email: confEmail.value.trim(),
      api_token: confToken.value.trim(),
      cql: confCql.value.trim() || "type=page order by lastmodified desc",
      limit: 10,
    }),
  });
  const data = await r.json();
  confResult.textContent = JSON.stringify(data, null, 2);
  await refreshSources();
});

async function refreshAnalytics() {
  analyticsResult.textContent = "Loading analytics...";
  const r = await fetch("/api/analytics/overview");
  const data = await r.json();
  analyticsResult.textContent = JSON.stringify(data, null, 2);
}

refreshAnalyticsBtn?.addEventListener("click", refreshAnalytics);

proposeRollbackBtn?.addEventListener("click", async () => {
  if (!cohortInput.value.trim() || !rollbackSummary.value.trim()) {
    approvalsResult.textContent = "cohort and summary are required";
    return;
  }

  approvalsResult.textContent = "Creating rollback approval request...";
  const r = await fetch("/api/decisions/rollback/propose", {
    method: "POST",
    headers: roleHeaders(),
    body: JSON.stringify({
      cohort_name: cohortInput.value.trim(),
      reason: "Autonomous risk threshold crossed",
      risk_delta: 24.0,
      summary: rollbackSummary.value.trim(),
      wait_minutes: 15,
    }),
  });
  const data = await r.json();
  approvalsResult.textContent = JSON.stringify(data, null, 2);
});

async function refreshApprovals() {
  const r = await fetch("/api/approvals?status=pending");
  const data = await r.json();
  approvalsResult.textContent = JSON.stringify(data, null, 2);
}

refreshApprovalsBtn?.addEventListener("click", refreshApprovals);

async function sendApprovalDecision(decision) {
  const approvalId = approvalIdInput?.value?.trim();
  if (!approvalId) {
    approvalsResult.textContent = "approval id is required";
    return;
  }

  const r = await fetch(`/api/approvals/${approvalId}/decision`, {
    method: "POST",
    headers: roleHeaders(),
    body: JSON.stringify({
      decision,
      comment: approvalCommentInput?.value?.trim() || "",
    }),
  });
  const data = await r.json();
  approvalsResult.textContent = JSON.stringify(data, null, 2);
  await refreshApprovals();
}

approveBtn?.addEventListener("click", async () => sendApprovalDecision("approve"));
vetoBtn?.addEventListener("click", async () => sendApprovalDecision("veto"));

refreshSources();
refreshAnalytics();
