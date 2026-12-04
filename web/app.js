(() => {
  const state = {
    csrf: "",
    es: null,
    config: null,
    auditEntries: [],
    approvals: [],
    activeTab: "dashboard",
  };

  const $ = (id) => document.getElementById(id);

  function showToast(msg, ms = 3400) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.add("hidden"), ms);
  }

  async function api(url, opts = {}) {
    const headers = Object.assign({}, opts.headers || {});
    if (opts.method && opts.method !== "GET" && state.csrf) {
      headers["X-CSRF-Token"] = state.csrf;
    }
    const res = await fetch(url, Object.assign({}, opts, { headers }));
    if (res.status === 401) {
      showLogin();
      throw new Error("unauthorized");
    }
    return res;
  }

  async function refreshAuthInfo() {
    try {
      const r = await fetch("/api/auth/info");
      if (r.ok) {
        const d = await r.json();
        $("totpLoginWrap").classList.toggle("hidden", !d.totp_required);
      }
    } catch {}
  }

  function showLogin() {
    if (state.es) {
      state.es.close();
      state.es = null;
    }
    $("appView").classList.add("hidden");
    $("loginView").classList.remove("hidden");
    refreshAuthInfo();
  }

  function showApp() {
    $("loginView").classList.add("hidden");
    $("appView").classList.remove("hidden");
  }

  // --- Sparkline SVG renderer ---
  function renderSparkline(svgEl, values, color) {
    const w = 240, h = 52, pad = 4;
    if (!values || values.length === 0) {
      svgEl.innerHTML = "";
      return;
    }
    const pts = values.map((v, i) => {
      const x = values.length === 1 ? w : (i / (values.length - 1)) * w;
      const y = h - pad - (Math.max(0, Math.min(100, v)) / 100) * (h - pad * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    svgEl.innerHTML = `<polyline fill="none" stroke="${color}" stroke-width="2" points="${pts.join(" ")}" />`;
  }

  // --- Render status & system ---
  function renderStatus(data) {
    const mcpOk = data.mcp_health && data.mcp_health.ok;
    const mcpData = (data.mcp_health && data.mcp_health.data) || {};
    $("statMcp").textContent = mcpOk ? "RUNNING" : "DOWN";
    $("statMcp").className = "card-val " + (mcpOk ? "ok-txt" : "err-txt");
    const vis = mcpData.tools_visible != null ? `${mcpData.tools_visible}/${mcpData.tools}` : (mcpData.tools ?? "—");
    $("statMcpMeta").textContent = `Port ${data.config_summary.server_port} · Active tools ${vis} · mcp ${mcpData.mcp_version ?? "—"}`;

    $("statWatchdog").textContent = data.watchdog_alive ? "ALIVE" : "DEAD / STALE";
    $("statWatchdog").className = "card-val " + (data.watchdog_alive ? "ok-txt" : "err-txt");
    const age = data.heartbeat_age_sec != null ? `${data.heartbeat_age_sec}s ago` : "—";
    $("statWatchdogMeta").textContent = `PID ${(data.state && data.state.watchdog_pid) || "—"} · beat ${age}`;

    $("statTunnel").textContent = `${data.config_summary.mode.toUpperCase()} (${data.config_summary.expose})`;
    $("pubUrlText").textContent = data.public_url || "(none)";

    const sc = data.config_summary.access_scope || { mode: "full" };
    const modeMap = { full: "FULL ACCESS", project: "PROJECT ONLY", app: "APPS ONLY", combined: "PROJECT + APPS" };
    $("statScope").textContent = modeMap[sc.mode] || "FULL ACCESS";
    $("statScope").className = "card-val " + (sc.mode === "full" ? "" : "ok-txt");

    if (typeof data.autostart_enabled === "boolean") {
      $("autostartToggle").checked = data.autostart_enabled;
      $("autostartLabel").textContent = `Windows Autostart: ${data.autostart_enabled ? "ON" : "OFF"}`;
    }
  }

  function renderSystem(payload) {
    const cur = payload.current || {};
    const hist = payload.history || [];
    $("cpuVal").textContent = `${cur.cpu_pct ?? 0}%`;
    $("ramVal").textContent = `${cur.ram_pct ?? 0}%`;
    $("resSummary").textContent = `RAM free ${cur.ram_free_gb ?? "—"} / ${cur.ram_total_gb ?? "—"} GB`;
    $("sysTime").textContent = cur.ts || "—";

    renderSparkline($("cpuSpark"), hist.map((x) => x.cpu_pct), "#38bdf8");
    renderSparkline($("ramSpark"), hist.map((x) => x.ram_pct), "#22c55e");

    const diskBox = $("diskList");
    const disks = cur.disks || {};
    const keys = Object.keys(disks);
    if (!keys.length) {
      diskBox.textContent = "No disk data available.";
      return;
    }
    diskBox.innerHTML = keys.map((k) => {
      const d = disks[k];
      return `<div class="disk-item">
        <div><strong>${k}:\\</strong> — ${d.free_gb} GB free / ${d.total_gb} GB (${d.used_pct}% used)</div>
        <div class="disk-bar"><div class="disk-fill" style="width:${d.used_pct}%"></div></div>
      </div>`;
    }).join("");
  }

  function appendLiveLog(item) {
    const box = $("liveLogBox");
    const row = document.createElement("div");
    row.className = "log-line";
    const ts = document.createElement("span");
    ts.className = "log-ts";
    ts.textContent = item.timestamp || "";
    const tool = document.createElement("span");
    tool.className = "log-tool";
    tool.textContent = item.tool || "log";
    const det = document.createElement("span");
    det.textContent = item.detail || "";
    row.append(ts, tool, det);
    box.appendChild(row);
    while (box.children.length > 150) box.removeChild(box.firstChild);
    box.scrollTop = box.scrollHeight;
  }

  // --- Approvals tab (F-204) ---
  function renderApprovals(payload) {
    const items = payload.items || [];
    state.approvals = items;
    const pending = items.filter((i) => i.status === "pending");
    const badge = $("aprNavBadge");
    badge.textContent = String(pending.length);
    badge.classList.toggle("hidden", pending.length === 0);

    const listEl = $("pendingAprList");
    listEl.innerHTML = "";
    if (!pending.length) {
      listEl.innerHTML = `<div class="muted">No pending approval requests.</div>`;
    } else {
      const nowSec = Date.now() / 1000;
      for (const it of pending) {
        const card = document.createElement("div");
        card.className = "apr-card";
        const left = Math.max(0, Math.round((it.expires_ts || nowSec) - nowSec));

        const head = document.createElement("div");
        head.className = "apr-head";
        const title = document.createElement("strong");
        title.textContent = `${it.tool} (${it.id})`;
        const meta = document.createElement("span");
        meta.className = "muted";
        meta.textContent = `${it.created_at} · ~${left}s left`;
        head.append(title, meta);

        const imp = document.createElement("div");
        imp.className = "apr-impact";
        imp.textContent = it.impact || "";

        const pre = document.createElement("pre");
        pre.className = "apr-args";
        pre.textContent = JSON.stringify(it.args || {}, null, 2);

        const btns = document.createElement("div");
        btns.className = "controls";
        const okBtn = document.createElement("button");
        okBtn.className = "btn ok";
        okBtn.textContent = "Approve";
        okBtn.addEventListener("click", () => decideApproval(it.id, "approve"));
        const noBtn = document.createElement("button");
        noBtn.className = "btn danger";
        noBtn.textContent = "Deny";
        noBtn.addEventListener("click", () => decideApproval(it.id, "deny"));
        btns.append(okBtn, noBtn);

        card.append(head, imp, pre, btns);
        listEl.appendChild(card);
      }
    }

    const histBody = $("aprHistoryBody");
    histBody.innerHTML = "";
    const decided = items.filter((i) => i.status !== "pending").slice(0, 30);
    if (!decided.length) {
      histBody.innerHTML = `<tr><td colspan="4" class="muted">No approval history yet.</td></tr>`;
    } else {
      for (const it of decided) {
        const tr = document.createElement("tr");
        const td1 = document.createElement("td");
        td1.className = "mono";
        td1.textContent = it.decided_at || it.created_at || "";
        const td2 = document.createElement("td");
        td2.textContent = it.tool;
        const td3 = document.createElement("td");
        const b = document.createElement("span");
        b.className = "badge " + (it.status === "approved" ? "ok-bg" : "err-bg");
        b.textContent = it.status.toUpperCase();
        td3.appendChild(b);
        const td4 = document.createElement("td");
        td4.textContent = it.impact || "";
        tr.append(td1, td2, td3, td4);
        histBody.appendChild(tr);
      }
    }
  }

  async function loadApprovals() {
    const r = await api("/api/approvals");
    renderApprovals(await r.json());
  }

  async function decideApproval(id, decision) {
    const r = await api(`/api/approvals/${encodeURIComponent(id)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision }),
    });
    const d = await r.json();
    if (!r.ok) showToast(`Failed: ${d.error || r.status}`);
    else showToast(`Approval ${id}: ${decision.toUpperCase()}`);
    await loadApprovals();
  }

  // --- Tools policy tab (F-201) ---
  async function loadTools() {
    const r = await api("/api/tools");
    const data = await r.json();
    const tbody = $("toolsBody");
    tbody.innerHTML = "";
    for (const t of data.tools || []) {
      const tr = document.createElement("tr");
      const tdName = document.createElement("td");
      tdName.className = "mono";
      tdName.textContent = t.name;

      const tdCat = document.createElement("td");
      tdCat.textContent = t.category;

      const tdType = document.createElement("td");
      const b = document.createElement("span");
      b.className = "badge " + (t.read_only ? "ok-bg" : "warn-bg");
      b.textContent = t.read_only ? "Read-only" : "Destructive";
      tdType.appendChild(b);

      const tdCalls = document.createElement("td");
      tdCalls.textContent = String(t.calls_7d ?? 0);

      const tdPol = document.createElement("td");
      const sel = document.createElement("select");
      for (const opt of ["allow", "ask", "deny"]) {
        const o = document.createElement("option");
        o.value = opt;
        o.textContent = opt;
        if (t.policy === opt) o.selected = true;
        sel.appendChild(o);
      }
      sel.addEventListener("change", async () => {
        const rr = await api("/api/tools/policy", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ tool: t.name, policy: sel.value }),
        });
        if (rr.ok) showToast(`${t.name} -> ${sel.value} (hot-reload)`);
        else showToast("Failed to update tool policy.");
      });
      tdPol.appendChild(sel);

      tr.append(tdName, tdCat, tdType, tdCalls, tdPol);
      tbody.appendChild(tr);
    }
  }

  async function applyPreset(preset) {
    const r = await api("/api/tools/policy", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ preset }),
    });
    if (r.ok) {
      showToast(`Preset '${preset}' applied (hot-reload).`);
      await loadTools();
    }
  }

  // --- Security & Undo tab ---
  async function loadSecurityTab() {
    await loadConfig();
    const sec = (state.config && state.config.security) || {};
    const scope = sec.access_scope || { mode: "full", allowed_projects: [], allowed_apps: [], restrict_global_gui: true };
    const radio = document.querySelector(`input[name="scopeMode"][value="${scope.mode || "full"}"]`);
    if (radio) radio.checked = true;
    $("scopeProjects").value = (scope.allowed_projects || []).join("\n");
    $("scopeApps").value = (scope.allowed_apps || []).join("\n");
    $("scopeRestrictGui").checked = scope.restrict_global_gui !== false;

    $("secAllowlist").value = (sec.path_allowlist || []).join("\n");
    $("secDenylist").value = (sec.path_denylist || []).join("\n");
    $("secCmdDeny").value = (sec.command_denylist_regex || []).join("\n");
    const rl = sec.rate_limit || {};
    $("rlMin").value = rl.per_minute ?? 60;
    $("rlHour").value = rl.per_hour ?? 300;
    $("rlDay").value = rl.per_day ?? 2000;
    $("secReqApr").checked = Boolean(sec.require_approval);
    $("secAprTimeout").value = sec.approval_timeout_seconds ?? 300;
    $("secUndoEnabled").checked = Boolean(sec.undo_enabled);
    $("secUndoMax").value = sec.undo_max_snapshots ?? 20;

    const totpOn = Boolean(state.config && state.config.admin && state.config.admin.totp);
    const tb = $("totpStatusBadge");
    tb.textContent = totpOn ? "ENABLED" : "DISABLED";
    tb.className = "badge " + (totpOn ? "ok-bg" : "warn-bg");

    await loadUndo();
  }

  async function saveSecurity(ev) {
    ev.preventDefault();
    const lines = (id) => $(id).value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    const payload = structuredClone(state.config || {});
    payload.security = Object.assign({}, payload.security || {}, {
      path_allowlist: lines("secAllowlist"),
      path_denylist: lines("secDenylist"),
      command_denylist_regex: lines("secCmdDeny"),
      rate_limit: {
        per_minute: Number($("rlMin").value || 0),
        per_hour: Number($("rlHour").value || 0),
        per_day: Number($("rlDay").value || 0),
      },
      require_approval: $("secReqApr").checked,
      approval_timeout_seconds: Number($("secAprTimeout").value || 300),
      undo_enabled: $("secUndoEnabled").checked,
      undo_max_snapshots: Number($("secUndoMax").value || 20),
    });
    const r = await api("/api/config", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const d = await r.json();
    if (!r.ok) showToast(`Failed to save guardrails: ${d.error || r.status}`);
    else {
      state.config = d.config;
      showToast("Guardrails saved (hot-reload).");
    }
  }

  async function loadUndo() {
    const r = await api("/api/undo");
    const data = await r.json();
    const tbody = $("undoBody");
    tbody.innerHTML = "";
    const items = data.items || [];
    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="4" class="muted">No undo snapshots yet.</td></tr>`;
      return;
    }
    for (const it of items) {
      const tr = document.createElement("tr");
      const td1 = document.createElement("td");
      td1.className = "mono";
      td1.textContent = it.timestamp;
      const td2 = document.createElement("td");
      td2.textContent = it.action;
      const td3 = document.createElement("td");
      td3.className = "mono";
      td3.textContent = it.original_path;
      const td4 = document.createElement("td");
      const diffBtn = document.createElement("button");
      diffBtn.className = "btn-mini";
      diffBtn.textContent = "Diff";
      diffBtn.style.marginRight = "6px";
      diffBtn.addEventListener("click", async () => {
        const rr = await api(`/api/undo/${encodeURIComponent(it.id)}/diff`);
        const dd = await rr.json();
        const pre = $("undoDiffPre");
        pre.classList.remove("hidden");
        pre.textContent = dd.diff || "(no differences)";
      });
      const btn = document.createElement("button");
      btn.className = "btn-mini";
      btn.textContent = it.restored ? "Restored" : "Restore";
      btn.addEventListener("click", async () => {
        if (!confirm(`Restore '${it.original_path}' from snapshot ${it.id}?`)) return;
        const rr = await api(`/api/undo/${encodeURIComponent(it.id)}`, { method: "POST" });
        const dd = await rr.json();
        showToast(rr.ok ? dd.message : `Restore failed: ${dd.error}`);
        await loadUndo();
      });
      td4.append(diffBtn, btn);
      tr.append(td1, td2, td3, td4);
      tbody.appendChild(tr);
    }
  }

  // --- SSE ---
  function startSSE() {
    if (state.es) state.es.close();
    const es = new EventSource("/api/events");
    state.es = es;
    es.onopen = () => {
      $("sseDot").className = "dot live";
      $("sseLabel").textContent = "Live SSE connected";
    };
    es.onerror = () => {
      $("sseDot").className = "dot err";
      $("sseLabel").textContent = "SSE disconnected — reconnecting...";
    };
    es.addEventListener("status", (ev) => renderStatus(JSON.parse(ev.data)));
    es.addEventListener("system", (ev) => renderSystem(JSON.parse(ev.data)));
    es.addEventListener("log", (ev) => appendLiveLog(JSON.parse(ev.data)));
    es.addEventListener("approvals", (ev) => renderApprovals(JSON.parse(ev.data)));
  }

  // --- Settings tab ---
  function getByPath(obj, path) {
    return path.split(".").reduce((acc, p) => (acc ? acc[p] : undefined), obj);
  }
  function setByPath(obj, path, val) {
    const parts = path.split(".");
    let cur = obj;
    for (let i = 0; i < parts.length - 1; i++) {
      if (!cur[parts[i]] || typeof cur[parts[i]] !== "object") cur[parts[i]] = {};
      cur = cur[parts[i]];
    }
    cur[parts[parts.length - 1]] = val;
  }

  async function loadConfig() {
    const r = await api("/api/config");
    const cfg = await r.json();
    state.config = cfg;
    const form = $("settingsForm");
    form.querySelectorAll("[name]").forEach((el) => {
      const v = getByPath(cfg, el.name);
      if (el.type === "checkbox") el.checked = Boolean(v);
      else if (v !== undefined) el.value = String(v);
    });
  }

  async function saveConfig(ev) {
    ev.preventDefault();
    const form = $("settingsForm");
    const payload = structuredClone(state.config || {});
    form.querySelectorAll("[name]").forEach((el) => {
      let val;
      if (el.type === "checkbox") val = el.checked;
      else if (el.type === "number") val = Number(el.value);
      else val = el.value;
      setByPath(payload, el.name, val);
    });
    const r = await api("/api/config", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await r.json();
    if (!r.ok) {
      showToast(`Save failed: ${data.error || r.status}`);
      return;
    }
    state.config = data.config;
    if (data.restart_required) {
      $("restartBanner").classList.remove("hidden");
      showToast("Settings saved (restart required).");
    } else {
      $("restartBanner").classList.add("hidden");
      showToast("Settings saved (hot-reload).");
    }
  }

  // --- Platform & capabilities (Settings tab) ---
  let autostartEnabled = false;

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatUptime(val) {
    if (val == null || val === "") return "—";
    if (typeof val !== "number") return String(val);
    const total = Math.max(0, Math.floor(val));
    const d = Math.floor(total / 86400);
    const h = Math.floor((total % 86400) / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    if (d) return `${d}d ${h}h ${m}m`;
    if (h) return `${h}h ${m}m`;
    if (m) return `${m}m ${s}s`;
    return `${s}s`;
  }

  function renderRuntimeInfo(rows) {
    $("runtimeInfo").innerHTML = rows.map((row) =>
      `<div class="kv-row">
        <span class="kv-key">${escapeHtml(row[0])}</span>
        <span class="kv-val">${escapeHtml(row[1])}</span>
      </div>`
    ).join("");
  }

  async function loadPlatform() {
    const grid = $("capsGrid");
    const summaryEl = $("capsSummary");
    try {
      const r = await api("/api/platform");
      const data = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);

      const p = data.platform || {};
      const caps = Array.isArray(data.capabilities) ? data.capabilities : [];

      let summary = data.summary || {};
      if (!Object.keys(summary).length) {
        summary = {};
        for (const c of caps) {
          const k = String(c.state || "unsupported");
          summary[k] = (summary[k] || 0) + 1;
        }
      }
      const order = ["available", "needs-package", "needs-grant", "unsupported"];
      const parts = order
        .filter((k) => Number(summary[k]) > 0)
        .map((k) => `${Number(summary[k])} ${k}`);
      Object.keys(summary).forEach((k) => {
        if (!order.includes(k) && Number(summary[k]) > 0) parts.push(`${Number(summary[k])} ${k}`);
      });
      summaryEl.textContent = parts.length ? parts.join(" · ") : "No capabilities reported.";

      if (!caps.length) {
        grid.innerHTML = `<div class="muted">No capabilities reported by the backend.</div>`;
      } else {
        grid.innerHTML = caps.map((c) => {
          const state = String(c.state || "unsupported");
          const stateClass = "state-" + state.replace(/[^a-z0-9-]/gi, "");
          const reason = c.reason ? escapeHtml(c.reason) : "";
          const fix = c.remediation ? ` → ${escapeHtml(c.remediation)}` : "";
          return `<div class="caps-row">
            <span class="caps-name">${escapeHtml(c.name)}</span>
            <span class="state-badge ${stateClass}">${escapeHtml(state)}</span>
            <span class="caps-reason">${reason}${fix}</span>
          </div>`;
        }).join("");
      }

      // Ports/PID/uptime/autostart are not guaranteed in /api/platform;
      // /api/status always reports them, so fall back to it.
      let status = {};
      try {
        const sr = await api("/api/status");
        if (sr.ok) status = await sr.json();
      } catch {}
      const cs = status.config_summary || {};
      const st = status.state || {};
      const pick = (...vals) => {
        for (const v of vals) {
          if (v !== undefined && v !== null && v !== "") return v;
        }
        return "—";
      };
      const auto = typeof p.autostart_enabled === "boolean"
        ? p.autostart_enabled
        : (typeof status.autostart_enabled === "boolean" ? status.autostart_enabled : null);
      autostartEnabled = auto === true;

      renderRuntimeInfo([
        ["Platform", `${pick(p.label, p.name)} (${pick(p.family, p.name)})`],
        ["Python", pick(p.python)],
        ["Venv", pick(p.venv)],
        ["Server Port", pick(p.server_port, p.mcp_port, cs.server_port)],
        ["Admin Port", pick(p.admin_port, cs.admin_port)],
        ["PID", pick(p.pid, p.admin_pid, st.admin_pid)],
        ["Uptime", formatUptime(pick(p.uptime, p.uptime_seconds, st.uptime, st.uptime_seconds))],
        ["Autostart", auto === null ? "—" : (auto ? "ON" : "OFF")],
        ["Launcher", pick(p.launcher)],
      ]);
    } catch (err) {
      summaryEl.textContent = "";
      grid.innerHTML = `<div class="muted">Failed to load platform: ${escapeHtml(err && err.message ? err.message : "unknown error")}</div>`;
      $("runtimeInfo").innerHTML = `<div class="muted">Runtime info unavailable.</div>`;
    }
  }

  async function runService(action) {
    const r = await api(`/api/service/${encodeURIComponent(action)}`, { method: "POST" });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) showToast(`Service ${action} failed: ${d.error || r.status}`);
    else showToast(d.message || `Service ${action} sent.`);
  }

  // --- Audit tab ---
  async function loadAudit() {
    const q = encodeURIComponent($("auditQuery").value.trim());
    const tool = encodeURIComponent($("auditTool").value);
    const limit = encodeURIComponent($("auditLimit").value || "200");
    const r = await api(`/api/logs/audit?limit=${limit}&q=${q}&tool=${tool}`);
    const data = await r.json();
    state.auditEntries = data.entries || [];

    const sel = $("auditTool");
    const curVal = sel.value;
    sel.innerHTML = `<option value="">All tools</option>` +
      (data.tools || []).map((t) => `<option value="${t}">${t}</option>`).join("");
    sel.value = curVal;

    const body = $("auditBody");
    body.innerHTML = "";
    if (!state.auditEntries.length) {
      body.innerHTML = `<tr><td colspan="3" class="muted">No matching entries.</td></tr>`;
      return;
    }
    for (const item of state.auditEntries) {
      const tr = document.createElement("tr");
      const td1 = document.createElement("td");
      td1.className = "mono";
      td1.textContent = item.timestamp;
      const td2 = document.createElement("td");
      td2.innerHTML = `<span class="log-tool"></span>`;
      td2.firstChild.textContent = item.tool;
      const td3 = document.createElement("td");
      td3.className = "mono";
      td3.textContent = item.detail;
      tr.append(td1, td2, td3);
      body.appendChild(tr);
    }
  }

  // --- System logs tab ---
  async function loadSysLog() {
    const name = $("logFileSelect").value;
    const lines = $("logLinesInput").value || "150";
    const r = await api(`/api/logs/${encodeURIComponent(name)}?lines=${encodeURIComponent(lines)}`);
    const data = await r.json();
    $("sysLogPre").textContent = (data.lines || []).join("\n") || "(empty)";
  }

  // --- Control actions ---
  async function runControl(action) {
    if (action === "stop" && !confirm("Stop MCP Server, Tunnel, and Dashboard?")) return;
    const r = await api(`/api/control/${action}`, { method: "POST" });
    const data = await r.json();
    showToast(data.message || `Action '${action}' sent.`);
    if (action === "restart") $("restartBanner").classList.add("hidden");
  }

  // --- Gallery, Jobs, Commands, Prompts, Memory, Tasks, External MCP ---
  async function loadShots() {
    const r = await api("/api/shots");
    const data = await r.json();
    const grid = $("shotsGrid");
    grid.innerHTML = "";
    const items = data.items || [];
    if (!items.length) {
      grid.innerHTML = `<div class="muted">No screenshots in shots/ yet.</div>`;
      return;
    }
    for (const s of items) {
      const card = document.createElement("div");
      card.className = "shot-card";
      const img = document.createElement("img");
      img.src = s.url;
      img.alt = s.name;
      img.addEventListener("click", () => window.open(s.url, "_blank"));
      const meta = document.createElement("div");
      meta.className = "shot-meta";
      const lbl = document.createElement("span");
      lbl.textContent = `${s.name} (${s.size_kb} KB)`;
      const del = document.createElement("button");
      del.className = "btn-mini";
      del.textContent = "Delete";
      del.addEventListener("click", async () => {
        await api(`/api/shots/${encodeURIComponent(s.name)}`, { method: "DELETE" });
        await loadShots();
      });
      meta.append(lbl, del);
      card.append(img, meta);
      grid.appendChild(card);
    }
  }

  async function loadJobs() {
    const r = await api("/api/jobs");
    const data = await r.json();
    const tbody = $("jobsBody");
    tbody.innerHTML = "";
    const items = data.items || [];
    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="3" class="muted">No background jobs yet.</td></tr>`;
      return;
    }
    for (const j of items) {
      const tr = document.createElement("tr");
      const td1 = document.createElement("td");
      td1.className = "mono";
      td1.textContent = `${j.id} — ${j.label || ""}`;
      const td2 = document.createElement("td");
      td2.textContent = `${j.status} (${j.exit_code ?? "…"})`;
      const td3 = document.createElement("td");
      const vBtn = document.createElement("button");
      vBtn.className = "btn-mini";
      vBtn.textContent = "Log";
      vBtn.addEventListener("click", async () => {
        const rr = await api(`/api/jobs/${encodeURIComponent(j.id)}`);
        const d = await rr.json();
        $("jobOutPre").classList.remove("hidden");
        $("jobOutPre").textContent = d.output_tail || "(no output yet)";
      });
      td3.appendChild(vBtn);
      if (j.status === "running") {
        const sBtn = document.createElement("button");
        sBtn.className = "btn-mini";
        sBtn.textContent = "Stop";
        sBtn.style.marginLeft = "6px";
        sBtn.addEventListener("click", async () => {
          await api(`/api/jobs/${encodeURIComponent(j.id)}/stop`, { method: "POST" });
          await loadJobs();
        });
        td3.appendChild(sBtn);
      }
      tr.append(td1, td2, td3);
      tbody.appendChild(tr);
    }
  }

  async function loadRecentCommands() {
    const r = await api("/api/commands/recent");
    const data = await r.json();
    const tbody = $("cmdsBody");
    tbody.innerHTML = "";
    const items = data.items || [];
    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="3" class="muted">No run_command history yet.</td></tr>`;
      return;
    }
    for (const c of items) {
      const tr = document.createElement("tr");
      const td1 = document.createElement("td");
      td1.className = "mono";
      td1.textContent = c.timestamp;
      const td2 = document.createElement("td");
      td2.className = "mono";
      td2.textContent = c.command;
      const td3 = document.createElement("td");
      const btn = document.createElement("button");
      btn.className = "btn-mini";
      btn.textContent = "Re-Run";
      btn.addEventListener("click", async () => {
        const rr = await api("/api/commands/rerun", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(c),
        });
        const d = await rr.json();
        showToast(rr.ok ? `Running as ${d.job.id}` : `Failed: ${d.error}`);
        await loadJobs();
      });
      td3.appendChild(btn);
      tr.append(td1, td2, td3);
      tbody.appendChild(tr);
    }
  }

  async function loadPrompts() {
    const r = await api("/api/prompts");
    const data = await r.json();
    const box = $("promptsList");
    box.innerHTML = "";
    const items = data.items || [];
    if (!items.length) {
      box.innerHTML = `<div class="muted">No saved prompts yet.</div>`;
      return;
    }
    for (const p of items.slice().reverse()) {
      const card = document.createElement("div");
      card.className = "prompt-card";
      const head = document.createElement("div");
      head.className = "apr-head";
      const title = document.createElement("strong");
      title.textContent = p.title;
      const btns = document.createElement("div");
      btns.className = "controls";
      const cp = document.createElement("button");
      cp.className = "btn-mini";
      cp.textContent = "Copy";
      cp.addEventListener("click", () => {
        navigator.clipboard.writeText(p.text);
        showToast("Prompt copied to clipboard.");
      });
      const del = document.createElement("button");
      del.className = "btn-mini";
      del.textContent = "Delete";
      del.addEventListener("click", async () => {
        await api(`/api/prompts/${encodeURIComponent(p.id)}`, { method: "DELETE" });
        await loadPrompts();
      });
      btns.append(cp, del);
      head.append(title, btns);
      const body = document.createElement("div");
      body.className = "muted";
      body.style.whiteSpace = "pre-wrap";
      body.textContent = p.text;
      card.append(head, body);
      box.appendChild(card);
    }
  }

  async function loadMemory() {
    const r = await api("/api/memory");
    const d = await r.json();
    $("memoryText").value = d.content || "";
  }

  async function loadTasks() {
    const r = await api("/api/tasks");
    const data = await r.json();
    const tbody = $("tasksBody");
    tbody.innerHTML = "";
    const items = data.items || [];
    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="5" class="muted">No scheduled tasks yet.</td></tr>`;
      return;
    }
    for (const t of items) {
      const tr = document.createElement("tr");
      const td1 = document.createElement("td");
      td1.textContent = t.name;
      const td2 = document.createElement("td");
      td2.textContent = t.schedule_type === "daily" ? `Daily ${t.daily_time}` : `Every ${t.interval_minutes}m`;
      const td3 = document.createElement("td");
      td3.className = "mono";
      td3.textContent = t.command;
      const td4 = document.createElement("td");
      td4.className = "mono";
      td4.textContent = t.last_run_at ? `${t.last_run_at} (exit=${t.last_exit_code})` : "never";
      const td5 = document.createElement("td");
      const runBtn = document.createElement("button");
      runBtn.className = "btn-mini";
      runBtn.textContent = "Run";
      runBtn.addEventListener("click", async () => {
        const rr = await api(`/api/tasks/${encodeURIComponent(t.id)}/run`, { method: "POST" });
        const dd = await rr.json();
        showToast(rr.ok ? `Task started (${dd.job.id})` : `Failed: ${dd.error}`);
      });
      const delBtn = document.createElement("button");
      delBtn.className = "btn-mini";
      delBtn.textContent = "Delete";
      delBtn.style.marginLeft = "6px";
      delBtn.addEventListener("click", async () => {
        await api(`/api/tasks/${encodeURIComponent(t.id)}`, { method: "DELETE" });
        await loadTasks();
      });
      td5.append(runBtn, delBtn);
      tr.append(td1, td2, td3, td4, td5);
      tbody.appendChild(tr);
    }
  }

  async function loadMcpExternal() {
    const r = await api("/api/mcp-servers");
    const data = await r.json();
    const tbody = $("mcpExtBody");
    tbody.innerHTML = "";
    const servers = data.servers || [];
    if (!servers.length) {
      tbody.innerHTML = `<tr><td colspan="5" class="muted">No external MCP servers configured yet. Add one above to bridge another app.</td></tr>`;
      return;
    }
    for (const s of servers) {
      const tr = document.createElement("tr");
      const td1 = document.createElement("td");
      td1.innerHTML = `<strong></strong><div class="muted mono"></div>`;
      td1.querySelector("strong").textContent = s.name;
      td1.querySelector(".muted").textContent = s.id;

      const td2 = document.createElement("td");
      td2.textContent = s.transport;

      const td3 = document.createElement("td");
      td3.className = "mono";
      td3.textContent = s.transport === "stdio" ? `${s.command} ${(s.args || []).join(" ")}`.trim() : s.url;

      const td4 = document.createElement("td");
      const b = document.createElement("span");
      b.className = "badge " + (s.enabled ? "ok-bg" : "warn-bg");
      b.textContent = s.enabled ? "ON" : "OFF";
      td4.appendChild(b);

      const td5 = document.createElement("td");
      const togBtn = document.createElement("button");
      togBtn.className = "btn-mini";
      togBtn.textContent = s.enabled ? "Disable" : "Enable";
      togBtn.addEventListener("click", async () => {
        await api(`/api/mcp-servers/${encodeURIComponent(s.id)}/toggle`, { method: "POST" });
        await loadMcpExternal();
      });
      const testBtn = document.createElement("button");
      testBtn.className = "btn-mini";
      testBtn.textContent = "Test";
      testBtn.style.marginLeft = "6px";
      testBtn.addEventListener("click", async () => {
        const pre = $("mcpTestPre");
        pre.classList.remove("hidden");
        pre.textContent = `Testing connection to '${s.id}'...`;
        const rr = await api(`/api/mcp-servers/${encodeURIComponent(s.id)}/test`, { method: "POST" });
        const dd = await rr.json();
        pre.textContent = JSON.stringify(dd, null, 2);
      });
      const delBtn = document.createElement("button");
      delBtn.className = "btn-mini";
      delBtn.textContent = "Delete";
      delBtn.style.marginLeft = "6px";
      delBtn.addEventListener("click", async () => {
        if (!confirm(`Delete external MCP server '${s.name}'?`)) return;
        await api(`/api/mcp-servers/${encodeURIComponent(s.id)}`, { method: "DELETE" });
        await loadMcpExternal();
      });
      td5.append(togBtn, testBtn, delBtn);
      tr.append(td1, td2, td3, td4, td5);
      tbody.appendChild(tr);
    }
  }

  // --- Tab routing ---
  const TAB_META = {
    dashboard: ["Dashboard", "Real-time status, resources & live log"],
    approvals: ["Approval Queue", "Live authorization for tools set to 'ask'"],
    tools: ["Tool Policies", "Configure allow / ask / deny per tool with instant hot-reload"],
    mcpext: ["External MCP Hub", "Bridge external MCP servers (Obsidian, Blender, Notion, SQLite, etc.)"],
    connect: ["Connect Gemini Web", "MCP endpoint, live tunnel status and setup steps for gemini.google.com"],
    security: ["Security & Undo", "Access scope, path sandbox, command denylist, rate limit, TOTP & snapshot restore"],
    gallery: ["Gallery, Jobs & Command History", "Screenshot previews, long-running jobs & command re-run"],
    prompts: ["Prompts & Memory", "Reusable prompts, persistent memory.md & session export"],
    tasks: ["Scheduled Tasks", "Local watchdog cron running without Gemini quota"],
    settings: ["Settings", "config.json editor (single source of truth)"],
    audit: ["Audit Log", "Complete history of mutating agent actions"],
    logs: ["System Logs", "Tail server, watchdog, admin & tunnel logs"],
  };

  function tOr(key, fallback) {
    const t = window.I18N ? window.I18N.t : null;
    if (!t) return fallback;
    const v = t(key);
    return v && v !== key ? v : fallback;
  }

  async function copyText(text, noteKey) {
    const note = $("connectCopyNote");
    if (!text) {
      note.textContent = tOr("connect_no_url", "No public URL yet: the tunnel is off or has not been started.");
      note.style.color = "var(--danger, #e5534b)";
      return;
    }
    // The dashboard is usually reached over plain http on a LAN or tailnet IP,
    // which is not a secure context, so navigator.clipboard may be missing or
    // denied. Fall back to a hidden textarea and execCommand.
    const fallbackCopy = () => {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.top = "-1000px";
      document.body.appendChild(ta);
      ta.select();
      ta.setSelectionRange(0, text.length);
      let ok = false;
      try {
        ok = document.execCommand("copy");
      } catch (err) {
        ok = false;
      }
      ta.remove();
      const sel = window.getSelection && window.getSelection();
      if (sel && sel.removeAllRanges) sel.removeAllRanges();
      return ok;
    };

    let ok = false;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        ok = true;
      }
    } catch (err) {
      ok = false;
    }
    if (!ok) ok = fallbackCopy();

    if (ok) {
      note.style.color = "";
      note.textContent = tOr("connect_copied", "Copied to clipboard.");
    } else {
      note.style.color = "var(--danger, #e5534b)";
      note.textContent = "Select the field and press Ctrl+C: clipboard is blocked in this browser.";
    }
  }

  async function loadConnect() {
    let data = {};
    try {
      const r = await api("/api/status?public=1");
      data = await r.json();
    } catch (err) {
      data = {};
    }
    const url = data.mcp_endpoint || "";
    const local = data.mcp_endpoint_local || "";
    $("connectUrl").value = url;
    $("connectUrlLocal").value = local;

    const pub = data.public_health;
    const loc = data.mcp_health;
    const okW = tOr("connect_ok", "ok");
    const downW = tOr("connect_down", "unreachable");
    const offW = tOr("connect_off", "off");

    if (!data.public_url) {
      $("connectPublic").value = offW;
    } else if (pub && pub.ok) {
      const tools = (pub.data && pub.data.tools) || "?";
      $("connectPublic").value = okW + " (" + tools + " tools)";
    } else {
      $("connectPublic").value = downW + (pub && pub.error ? ": " + pub.error : "");
    }
    $("connectLocal").value = loc && loc.ok ? okW : downW;

    const setState = (id, good) => {
      const el = $(id);
      if (!el) return;
      el.classList.toggle("state-ok", good);
      el.classList.toggle("state-err", !good);
    };
    setState("connectPublic", !!(data.public_url && pub && pub.ok));
    setState("connectLocal", !!(loc && loc.ok));

    $("connectCopyBtn").disabled = !url;
    $("connectCopyLocalBtn").disabled = !local;
    $("connectCopyNote").textContent = url ? "" : tOr("connect_no_url", "No public URL yet: the tunnel is off or has not been started.");
  }

  function bindConnectTab() {
    const copyBtn = $("connectCopyBtn");
    if (!copyBtn) return;
    copyBtn.addEventListener("click", () => copyText($("connectUrl").value, "connect_copied"));
    $("connectCopyLocalBtn").addEventListener("click", () => copyText($("connectUrlLocal").value, "connect_copied"));
    $("connectRefreshBtn").addEventListener("click", loadConnect);
  }

  bindConnectTab();

  function renderTabHeader(name) {
    const t = window.I18N ? window.I18N.t : null;
    const titleKey = `tab_${name}_title`;
    const subKey = `tab_${name}_sub`;
    $("pageTitle").textContent = (t && t(titleKey) !== titleKey) ? t(titleKey) : TAB_META[name][0];
    $("pageSub").textContent = (t && t(subKey) !== subKey) ? t(subKey) : TAB_META[name][1];
  }

  function switchTab(name) {
    state.activeTab = name;
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${name}`));
    renderTabHeader(name);
    if (name === "approvals") loadApprovals();
    if (name === "tools") loadTools();
    if (name === "mcpext") loadMcpExternal();
    if (name === "connect") loadConnect();
    if (name === "security") loadSecurityTab();
    if (name === "gallery") { loadShots(); loadJobs(); loadRecentCommands(); }
    if (name === "prompts") { loadPrompts(); loadMemory(); }
    if (name === "tasks") loadTasks();
    if (name === "settings") { loadConfig(); loadPlatform(); }
    if (name === "audit") loadAudit();
    if (name === "logs") loadSysLog();
  }

  window.addEventListener("gpa:langchange", () => {
    renderTabHeader(state.activeTab || "dashboard");
  });

  // --- Bind events ---
  $("loginForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    $("loginError").textContent = "";
    const token = $("tokenInput").value.trim();
    const totp_code = $("totpLoginInput").value.trim();
    const remember_minutes = Number(($("rememberDuration") && $("rememberDuration").value) || 10080);
    const r = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token, totp_code, remember_minutes }),
    });
    if (r.ok) {
      const data = await r.json();
      state.csrf = data.csrf_token || "";
      $("tokenInput").value = "";
      $("totpLoginInput").value = "";
      await bootAuthenticated();
    } else {
      const data = await r.json().catch(() => ({}));
      if (data.totp_required) $("totpLoginWrap").classList.remove("hidden");
      $("loginError").textContent = data.error === "too_many_attempts"
        ? "Too many failed attempts. Try again in 5 minutes."
        : (data.error === "invalid_totp" ? "Invalid 6-digit TOTP code." : "Invalid admin token.");
    }
  });

  $("logoutBtn").addEventListener("click", async () => {
    await api("/api/logout", { method: "POST" }).catch(() => {});
    state.csrf = "";
    showLogin();
  });

  document.querySelectorAll(".nav-btn").forEach((btn) =>
    btn.addEventListener("click", () => switchTab(btn.dataset.tab))
  );
  document.querySelectorAll("[data-ctrl]").forEach((btn) =>
    btn.addEventListener("click", () => runControl(btn.dataset.ctrl))
  );
  document.querySelectorAll("[data-preset]").forEach((btn) =>
    btn.addEventListener("click", () => applyPreset(btn.dataset.preset))
  );

  $("emergencyBtn").addEventListener("click", async () => {
    const ok = confirm(
      "EMERGENCY KILL!\n\nThis will:\n1. Rotate secret-token.txt (invalidates your old Gemini URL immediately)\n2. Turn off Tailscale Funnel/Serve\n3. Stop MCP Server, Watchdog & Dashboard\n\nContinue?"
    );
    if (!ok) return;
    const r = await api("/api/control/emergency", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const d = await r.json();
    showToast(d.message || "Emergency Kill triggered.", 6000);
  });

  $("checkPubBtn").addEventListener("click", async () => {
    $("checkPubBtn").textContent = "Checking...";
    try {
      const r = await api("/api/status?public=1");
      const data = await r.json();
      const ok = data.public_health && data.public_health.ok;
      showToast(ok ? "Public Health: OK" : "Public Health: FAILED / unreachable");
    } finally {
      $("checkPubBtn").textContent = "Check Public";
    }
  });

  $("clearLiveBtn").addEventListener("click", () => { $("liveLogBox").innerHTML = ""; });
  $("refreshAprBtn").addEventListener("click", loadApprovals);
  $("refreshUndoBtn").addEventListener("click", loadUndo);
  $("securityForm").addEventListener("submit", saveSecurity);

  $("autostartToggle").addEventListener("change", async (ev) => {
    const enabled = ev.target.checked;
    $("autostartLabel").textContent = "Saving autostart...";
    try {
      const r = await api("/api/autostart", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled }),
      });
      const d = await r.json();
      if (!r.ok) {
        ev.target.checked = !enabled;
        showToast(`Autostart failed: ${d.error || r.status}`);
      } else {
        $("autostartLabel").textContent = `Windows Autostart: ${d.enabled ? "ON" : "OFF"}`;
        showToast(`Windows Autostart: ${d.enabled ? "ENABLED" : "DISABLED"}`);
      }
    } catch {
      ev.target.checked = !enabled;
    }
  });

  $("scopeForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const lines = (id) => $(id).value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    const modeEl = document.querySelector('input[name="scopeMode"]:checked');
    const mode = modeEl ? modeEl.value : "full";
    const allowed_projects = lines("scopeProjects");
    const allowed_apps = lines("scopeApps");
    if ((mode === "project" || mode === "combined") && !allowed_projects.length) {
      showToast("Add at least 1 project folder first.");
      return;
    }
    if ((mode === "app" || mode === "combined") && !allowed_apps.length) {
      showToast("Add at least 1 application name first.");
      return;
    }
    const payload = structuredClone(state.config || {});
    payload.security = Object.assign({}, payload.security || {}, {
      access_scope: {
        mode,
        allowed_projects,
        allowed_apps,
        restrict_global_gui: $("scopeRestrictGui").checked,
      },
    });
    const r = await api("/api/config", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const d = await r.json();
    if (!r.ok) showToast(`Failed to save scope: ${d.error || r.status}`);
    else {
      state.config = d.config;
      showToast(`Access scope '${mode.toUpperCase()}' active (hot-reload).`);
    }
  });

  $("detectAppsBtn").addEventListener("click", async () => {
    const r = await api("/api/apps/open");
    const d = await r.json();
    const wrap = $("openAppsChips");
    wrap.innerHTML = "";
    for (const appName of d.apps || []) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip-btn";
      btn.textContent = `+ ${appName}`;
      btn.addEventListener("click", () => {
        const cur = $("scopeApps").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
        if (!cur.some((x) => x.toLowerCase() === appName.toLowerCase())) {
          cur.push(appName);
          $("scopeApps").value = cur.join("\n");
        }
      });
      wrap.appendChild(btn);
    }
  });

  $("totpSetupBtn").addEventListener("click", async () => {
    const r = await api("/api/totp/setup", { method: "POST" });
    const d = await r.json();
    if (r.ok) {
      $("totpSecretVal").textContent = d.secret;
      $("totpUriVal").textContent = d.uri;
      $("totpSetupBox").classList.remove("hidden");
    }
  });
  $("totpEnableBtn").addEventListener("click", async () => {
    const code = $("totpVerifyInput").value.trim();
    const r = await api("/api/totp/enable", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code }),
    });
    const d = await r.json();
    if (r.ok) {
      $("totpSetupBox").classList.add("hidden");
      $("totpVerifyInput").value = "";
      showToast("TOTP 2FA enabled!");
      await loadSecurityTab();
    } else {
      showToast(`TOTP verification failed: ${d.error}`);
    }
  });
  $("totpDisableBtn").addEventListener("click", async () => {
    if (!confirm("Disable TOTP 2FA for dashboard login?")) return;
    const r = await api("/api/totp/disable", { method: "POST" });
    if (r.ok) {
      showToast("TOTP 2FA disabled.");
      await loadSecurityTab();
    }
  });

  $("settingsForm").addEventListener("submit", saveConfig);
  $("resetCfgBtn").addEventListener("click", async () => {
    if (!confirm("Reset all settings to defaults?")) return;
    const r = await api("/api/config/reset", { method: "POST" });
    const data = await r.json();
    state.config = data.config;
    await loadConfig();
    showToast("Settings reset to defaults.");
  });

  $("auditSearchBtn").addEventListener("click", loadAudit);
  $("exportJsonBtn").addEventListener("click", () => {
    const blob = new Blob([JSON.stringify(state.auditEntries, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "actions-audit.json";
    a.click();
  });
  $("exportCsvBtn").addEventListener("click", () => {
    const q = encodeURIComponent($("auditQuery").value.trim());
    const tool = encodeURIComponent($("auditTool").value);
    const limit = encodeURIComponent($("auditLimit").value || "200");
    window.location.href = `/api/logs/audit?limit=${limit}&q=${q}&tool=${tool}&format=csv`;
  });

  $("logRefreshBtn").addEventListener("click", loadSysLog);
  $("logFileSelect").addEventListener("change", loadSysLog);

  $("refreshShotsBtn").addEventListener("click", loadShots);
  $("refreshJobsBtn").addEventListener("click", loadJobs);
  $("refreshCmdsBtn").addEventListener("click", loadRecentCommands);
  $("refreshTasksBtn").addEventListener("click", loadTasks);
  $("refreshMcpExtBtn").addEventListener("click", loadMcpExternal);

  $("capsRefreshBtn").addEventListener("click", loadPlatform);
  document.querySelectorAll("[data-svc]").forEach((btn) =>
    btn.addEventListener("click", () => runService(btn.dataset.svc))
  );
  $("autostartToggleBtn").addEventListener("click", async () => {
    const next = !autostartEnabled;
    const r = await api("/api/autostart", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: next }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) showToast(`Autostart failed: ${d.error || r.status}`);
    else showToast(`Autostart ${d.enabled ? "ENABLED" : "DISABLED"}.`);
    await loadPlatform();
  });

  $("mcpExtForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const payload = {
      id: $("extId").value.trim(),
      name: $("extName").value.trim(),
      transport: $("extTransport").value,
      command: $("extCmd").value.trim(),
      args: $("extArgs").value.trim(),
      url: $("extUrl").value.trim(),
      enabled: true,
    };
    const r = await api("/api/mcp-servers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const d = await r.json();
    if (r.ok) {
      $("extId").value = "";
      $("extName").value = "";
      $("extCmd").value = "";
      $("extArgs").value = "";
      $("extUrl").value = "";
      showToast(`External MCP '${d.server.id}' saved (hot-reload).`);
      await loadMcpExternal();
    } else {
      showToast(`Failed to save MCP: ${d.error}`);
    }
  });

  $("promptForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const tags = $("prmTags").value.split(",").map((s) => s.trim()).filter(Boolean);
    const r = await api("/api/prompts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: $("prmTitle").value.trim(), text: $("prmText").value.trim(), tags }),
    });
    if (r.ok) {
      $("prmTitle").value = "";
      $("prmTags").value = "";
      $("prmText").value = "";
      showToast("Prompt saved.");
      await loadPrompts();
    }
  });

  $("saveMemoryBtn").addEventListener("click", async () => {
    const r = await api("/api/memory", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content: $("memoryText").value }),
    });
    if (r.ok) showToast("memory.md saved.");
  });
  $("reloadMemoryBtn").addEventListener("click", loadMemory);

  $("exportObsidianBtn").addEventListener("click", async () => {
    const r = await api("/api/export/obsidian", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ limit: 100 }),
    });
    const d = await r.json();
    showToast(r.ok ? `Exported ${d.count} entries to Markdown` : `Export failed: ${d.error}`);
  });

  $("taskForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const stype = $("tskType").value;
    const val = $("tskVal").value.trim();
    const payload = {
      name: $("tskName").value.trim(),
      command: $("tskCmd").value.trim(),
      schedule_type: stype,
      interval_minutes: stype === "interval" ? Number(val || 60) : 60,
      daily_time: stype === "daily" ? val : "09:00",
    };
    const r = await api("/api/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const d = await r.json();
    if (r.ok) {
      $("tskName").value = "";
      $("tskCmd").value = "";
      showToast("Scheduled task added.");
      await loadTasks();
    } else {
      showToast(`Failed: ${d.error}`);
    }
  });

  async function bootAuthenticated() {
    showApp();
    startSSE();
    const r = await api("/api/logs/audit?limit=15");
    const data = await r.json();
    $("liveLogBox").innerHTML = "";
    (data.entries || []).slice().reverse().forEach(appendLiveLog);
  }

  // Initial session check
  (async () => {
    try {
      const r = await fetch("/api/me");
      if (r.ok) {
        const data = await r.json();
        state.csrf = data.csrf_token || "";
        await bootAuthenticated();
      } else {
        showLogin();
      }
    } catch {
      showLogin();
    }
  })();
})();
