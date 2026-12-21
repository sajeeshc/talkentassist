const API = window.location.origin + "/api";
let token = localStorage.getItem("cb_token");
let currentUser = null;
let bots = [];

// ---- Auth ----
function headers() {
  return { "Content-Type": "application/json", Authorization: `Bearer ${token}` };
}

async function api(path, options = {}) {
  const res = await fetch(`${API}${path}`, { headers: headers(), ...options });
  if (res.status === 401) { logout(); throw new Error("Unauthorized"); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || "Request failed");
  return data;
}

async function login() {
  const email = document.getElementById("login-email").value;
  const password = document.getElementById("login-password").value;
  try {
    const data = await fetch(`${API}/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    }).then((r) => r.json());
    if (data.access_token) {
      token = data.access_token;
      localStorage.setItem("cb_token", token);
      currentUser = data.user;
      showDashboard();
    } else {
      showAuthError(data.detail || "Login failed");
    }
  } catch (e) {
    showAuthError("Connection error");
  }
}

async function register() {
  const email = document.getElementById("reg-email").value;
  const password = document.getElementById("reg-password").value;
  const company = document.getElementById("reg-company").value;
  // Check for referral code in URL
  const urlParams = new URLSearchParams(window.location.search);
  const refCode = urlParams.get("ref") || null;
  try {
    const data = await fetch(`${API}/auth/register`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password, company_name: company || null, referral_code: refCode }),
    }).then((r) => r.json());
    if (data.access_token) {
      token = data.access_token;
      localStorage.setItem("cb_token", token);
      currentUser = data.user;
      showDashboard();
      // Show onboarding for new users
      if (!data.user.onboarding_completed) {
        setTimeout(() => showOnboarding(), 500);
      }
    } else {
      showAuthError(data.detail || "Registration failed");
    }
  } catch (e) {
    showAuthError("Connection error");
  }
}

function logout() {
  localStorage.removeItem("cb_token");
  token = null;
  currentUser = null;
  document.getElementById("auth-screen").style.display = "flex";
  document.getElementById("dashboard").style.display = "none";
}

function showLogin() {
  document.getElementById("login-form").style.display = "block";
  document.getElementById("register-form").style.display = "none";
}

function showRegister() {
  document.getElementById("login-form").style.display = "none";
  document.getElementById("register-form").style.display = "block";
}

function showAuthError(msg) {
  const el = document.getElementById("auth-error");
  el.textContent = msg;
  el.style.display = "block";
}

// ---- Dashboard ----
async function showDashboard() {
  document.getElementById("auth-screen").style.display = "none";
  document.getElementById("dashboard").style.display = "flex";

  if (!currentUser) {
    try {
      currentUser = await api("/auth/me");
    } catch {
      logout();
      return;
    }
  }

  document.getElementById("user-email").textContent = currentUser.email;

  // Show admin nav if user is admin
  const adminNav = document.getElementById("admin-nav");
  if (adminNav) {
    adminNav.style.display = currentUser.is_admin ? "block" : "none";
  }

  loadOverview();
  loadBots();
}

function showSection(name, skipPush) {
  document.querySelectorAll(".section").forEach((s) => (s.style.display = "none"));
  document.getElementById(`section-${name}`).style.display = "block";
  document.querySelectorAll(".nav-link").forEach((l) => l.classList.remove("active"));
  document.querySelector(`[data-section="${name}"]`).classList.add("active");

  if (!skipPush) window.location.hash = name;

  // Track SPA page view
  fetch(`${API}/analytics/track`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path: `/dashboard/${name}` }),
  }).catch(() => {});

  if (name === "overview") loadOverview();
  if (name === "bots") loadBots();
  if (name === "billing") loadPlans();
  if (name === "referrals") loadReferralInfo();
  if (name === "admin") loadAdminData();
  if (name === "leads") loadLeads();
  if (name === "broadcasts") loadBroadcasts();
  if (name === "settings") loadSettings();
  if (name === "livechat") { loadLiveChat(); startLiveChatPolling(); } else { stopLiveChatPolling(); }
}

// ---- Overview ----
async function loadOverview() {
  try {
    const [usage, analytics] = await Promise.all([api("/analytics/usage"), api("/analytics/dashboard")]);

    document.getElementById("stat-messages").textContent = `${usage.messages_used} / ${usage.messages_limit}`;
    document.getElementById("stat-bots").textContent = `${usage.bots_used} / ${usage.bots_limit}`;
    document.getElementById("stat-leads").textContent = analytics.leads_captured || 0;
    document.getElementById("usage-bar").style.width = `${usage.usage_percentage}%`;
    document.getElementById("stat-conversations").textContent = analytics.total_conversations;

    // Render conversations chart
    renderConversationsChart(analytics.daily_conversations || []);

    // Render recent leads
    renderRecentLeads(analytics.recent_leads || []);
  } catch (e) {
    console.error("Failed to load overview:", e);
  }
}

function renderConversationsChart(data) {
  const chartBars = document.getElementById("chart-bars");
  const chartLabels = document.getElementById("chart-labels");
  
  // Get last 14 days
  const days = [];
  const today = new Date();
  for (let i = 13; i >= 0; i--) {
    const d = new Date(today);
    d.setDate(d.getDate() - i);
    days.push(d.toISOString().split("T")[0]);
  }

  // Map data to days
  const dataMap = {};
  data.forEach(d => dataMap[d.date] = d.count);
  
  const values = days.map(day => dataMap[day] || 0);
  const maxValue = Math.max(...values, 1);

  // Render bars with staggered animation
  chartBars.innerHTML = values.map((v, i) => `
    <div class="chart-bar-wrapper">
      <div class="chart-bar" style="height: 0%; transition-delay: ${i * 0.05}s;" data-height="${(v / maxValue) * 100}%" data-value="${v}">
        <span class="chart-bar-value" style="animation-delay: ${0.2 + i * 0.05}s;">0</span>
      </div>
    </div>
  `).join("");
  
  // Apply heights and animate values after render
  requestAnimationFrame(() => {
    requestAnimationFrame(() => {
      chartBars.querySelectorAll('.chart-bar').forEach((bar, i) => {
        bar.style.height = bar.dataset.height;
        // Animate counting
        const targetValue = parseInt(bar.dataset.value);
        const valueEl = bar.querySelector('.chart-bar-value');
        if (targetValue > 0) {
          setTimeout(() => animateValue(valueEl, 0, targetValue, 600), 200 + i * 50);
        }
      });
    });
  });

  // Render labels (show day/month for 14 days)
  chartLabels.innerHTML = days.map((day, i) => {
    const d = new Date(day + "T00:00:00");
    // Show every other label to avoid crowding
    const label = (i % 2 === 0 || i === days.length - 1) ? `${d.getDate()}/${d.getMonth() + 1}` : '';
    return `<span>${label}</span>`;
  }).join("");
}

// Animate number counting up
function animateValue(el, start, end, duration) {
  const range = end - start;
  const startTime = performance.now();
  
  function update(currentTime) {
    const elapsed = currentTime - startTime;
    const progress = Math.min(elapsed / duration, 1);
    // Ease out cubic
    const easeOut = 1 - Math.pow(1 - progress, 3);
    const current = Math.round(start + range * easeOut);
    el.textContent = current;
    if (progress < 1) requestAnimationFrame(update);
  }
  requestAnimationFrame(update);
}

function renderRecentLeads(leads) {
  const container = document.getElementById("recent-leads-list");
  
  if (!leads || leads.length === 0) {
    container.innerHTML = '<p class="empty-state">No leads captured yet</p>';
    return;
  }

  container.innerHTML = `
    <table class="leads-table compact">
      <thead>
        <tr>
          <th>Name</th>
          <th>Email</th>
          <th>Date</th>
          <th>Status</th>
        </tr>
      </thead>
      <tbody>
        ${leads.slice(0, 5).map(lead => `
          <tr>
            <td>${escapeHtml(lead.name || "-")}</td>
            <td>${escapeHtml(lead.email || "-")}</td>
            <td>${lead.created_at ? formatDate(lead.created_at) : "-"}</td>
            <td><span class="lead-status status-${lead.status || 'new'}">${lead.status || "new"}</span></td>
          </tr>
        `).join("")}
      </tbody>
    </table>
  `;
}

function formatDate(isoString) {
  const d = new Date(isoString);
  const now = new Date();
  const diffMs = now - d;
  const diffMins = Math.floor(diffMs / 60000);
  const diffHours = Math.floor(diffMs / 3600000);
  const diffDays = Math.floor(diffMs / 86400000);

  if (diffMins < 1) return "Just now";
  if (diffMins < 60) return `${diffMins}m ago`;
  if (diffHours < 24) return `${diffHours}h ago`;
  if (diffDays < 7) return `${diffDays}d ago`;
  return d.toLocaleDateString();
}

// ---- Bots ----
async function loadBots() {
  try {
    bots = await api("/bots/");
    const container = document.getElementById("bots-list");

    if (bots.length === 0) {
      container.innerHTML = '<div class="card" style="text-align:center;padding:48px"><h3>No bots yet</h3><p style="color:#64748b;margin:8px 0 16px">Create your first AI chatbot to get started</p><button onclick="showCreateBot()" class="btn-primary" style="width:auto;padding:10px 24px">+ Create Bot</button></div>';
      return;
    }

    container.innerHTML = bots
      .map(
        (b) => `
      <div class="bot-card">
        <div class="bot-card-header">
          <div class="bot-icon">🤖</div>
          <div class="bot-status"><span class="status-dot"></span>Active</div>
        </div>
        <h3>${escapeHtml(b.name)}</h3>
        <p class="bot-desc">${escapeHtml(b.description || "No description")}</p>
        <div class="bot-tags">
          <span class="bot-model">${b.model}</span>
          ${b.whatsapp_connected ? '<span class="bot-model bot-tag-wa">📱 WhatsApp</span>' : ''}
        </div>
        <div class="bot-actions">
          <button onclick="editBot('${b.id}')" class="btn-secondary">✏️ Edit</button>
          <button onclick="showBotEmbed('${b.id}')" class="btn-secondary">🔗 Embed</button>
          <button onclick="deleteBot('${b.id}')" class="btn-danger">🗑️ Delete</button>
        </div>
      </div>
    `
      )
      .join("");

    // Update selects
    updateBotSelects();
  } catch (e) {
    console.error("Failed to load bots:", e);
  }
}

function updateBotSelects() {
  populateCustomDropdown('conv-bot-dropdown', 'conv-bot-select', bots, loadConversations);
  populateCustomDropdown('embed-bot-dropdown', 'embed-bot-select', bots, showEmbedCode);
}

async function showCreateBot() {
  try {
    const usage = await api("/analytics/usage");
    if (usage.bots_used >= usage.bots_limit) {
      showLimitModal(usage.bots_limit);
      return;
    }
  } catch (e) {
    // If usage check fails, allow creation attempt (server will still enforce)
  }
  document.getElementById("bot-modal-title").textContent = "Create Bot";
  document.getElementById("bot-edit-id").value = "";
  document.getElementById("bot-name").value = "";
  document.getElementById("bot-description").value = "";
  document.getElementById("bot-prompt").value = "You are a helpful assistant. Answer questions clearly and concisely.";
  document.getElementById("bot-model").value = "gpt-4o-mini";
  document.getElementById("bot-temperature").value = "0.7";
  document.getElementById("bot-max-tokens").value = "1000";
  document.getElementById("bot-kb-only").checked = false;
  document.getElementById("bot-wa-phone-id").value = "";
  document.getElementById("bot-wa-token").value = "";
  document.getElementById("bot-wa-verify").value = "";
  document.getElementById("wa-webhook-url").textContent = window.location.origin + "/api/webhooks/whatsapp";
  renderKbEntries(null);
  const installSec = document.querySelector("#bot-modal .install-section");
  if (installSec) installSec.style.display = "none";
  document.getElementById("bot-modal").style.display = "flex";
}

function editBot(id) {
  const bot = bots.find((b) => b.id === id);
  if (!bot) return;
  document.getElementById("bot-modal-title").textContent = "Edit Bot";
  document.getElementById("bot-edit-id").value = id;
  document.getElementById("bot-name").value = bot.name;
  document.getElementById("bot-description").value = bot.description || "";
  document.getElementById("bot-prompt").value = bot.system_prompt;
  document.getElementById("bot-model").value = bot.model;
  document.getElementById("bot-temperature").value = bot.temperature;
  document.getElementById("bot-max-tokens").value = bot.max_tokens;
  document.getElementById("bot-kb-only").checked = bot.kb_only_mode || false;
  document.getElementById("bot-wa-phone-id").value = bot.whatsapp_phone_id || "";
  document.getElementById("bot-wa-token").value = "";
  document.getElementById("bot-wa-verify").value = "";
  document.getElementById("bot-webhook-url").value = bot.webhook_url || "";
  document.getElementById("bot-lead-capture").checked = bot.lead_capture_enabled !== false;
  document.getElementById("wa-webhook-url").textContent = window.location.origin + "/api/webhooks/whatsapp";
  renderKbEntries(bot.knowledge_base);
  const installSec = document.querySelector("#bot-modal .install-section");
  if (installSec) installSec.style.display = "block";
  document.getElementById("bot-modal").style.display = "flex";
  // Initialize install tab with embed code
  showInstallTab("embed");
}

function closeBotModal() {
  document.getElementById("bot-modal").style.display = "none";
}

async function saveBot() {
  const id = document.getElementById("bot-edit-id").value;
  const data = {
    name: document.getElementById("bot-name").value,
    description: document.getElementById("bot-description").value || null,
    system_prompt: document.getElementById("bot-prompt").value,
    model: document.getElementById("bot-model").value,
    temperature: parseFloat(document.getElementById("bot-temperature").value),
    max_tokens: Math.max(100, Math.min(4000, parseInt(document.getElementById("bot-max-tokens").value) || 1000)),
    kb_only_mode: document.getElementById("bot-kb-only").checked,
    lead_capture_enabled: document.getElementById("bot-lead-capture").checked,
  };

  // WhatsApp fields (only include if user entered new values)
  const waPhoneId = document.getElementById("bot-wa-phone-id").value.trim();
  const waToken = document.getElementById("bot-wa-token").value.trim();
  const waVerify = document.getElementById("bot-wa-verify").value.trim();
  
  // Only send WhatsApp fields if user is setting/updating them
  if (waPhoneId) data.whatsapp_phone_id = waPhoneId;
  if (waToken) data.whatsapp_api_token = waToken;
  if (waVerify) data.whatsapp_verify_token = waVerify;

  // Lead webhook
  const webhookUrl = document.getElementById("bot-webhook-url").value.trim();
  if (webhookUrl) data.webhook_url = webhookUrl;

  console.log("Saving bot:", data);

  try {
    if (id) {
      await api(`/bots/${id}`, { method: "PUT", body: JSON.stringify(data) });
    } else {
      await api("/bots/", { method: "POST", body: JSON.stringify(data) });
    }
    closeBotModal();
    loadBots();
    showToast("Bot saved successfully!", "success");
  } catch (e) {
    showToast(e.message || "Failed to save bot", "error", 6000);
  }
}

async function deleteBot(id) {
  const confirmed = await showConfirmModal(
    '🗑️',
    'Delete Bot',
    'Are you sure you want to delete this bot? All conversations and knowledge base entries will be permanently removed.',
    'Delete Bot',
    'Cancel',
    true
  );
  if (!confirmed) return;
  try {
    await api(`/bots/${id}`, { method: "DELETE" });
    loadBots();
  } catch (e) {
    showInfoModal('❌', 'Error', 'Failed to delete bot. Please try again.');
  }
}

function showBotEmbed(id) {
  const code = `<!-- Talkent Assist Widget -->\n<script>\n  window.CHATBOT_CONFIG = { botId: "${id}", apiUrl: "${window.location.origin}" };\n</script>\n<script src="${window.location.origin}/static/chatbot-widget.js" defer><\/script>`;
  const overlay = document.createElement("div");
  overlay.className = "modal";
  overlay.innerHTML = `
    <div class="modal-content" style="width:560px;padding:36px;">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:20px;">
        <h2 style="font-size:18px;font-weight:700;display:flex;align-items:center;gap:10px;">
          <span style="width:36px;height:36px;border-radius:8px;background:linear-gradient(135deg,#667eea,#764ba2);display:flex;align-items:center;justify-content:center;font-size:16px;">🔗</span>
          Embed Code
        </h2>
        <button onclick="this.closest('.modal').remove()" class="btn-close">&times;</button>
      </div>
      <p style="color:#64748b;font-size:13px;margin-bottom:14px;">Copy this code and paste it into your website's HTML before the closing <code>&lt;/body&gt;</code> tag.</p>
      <pre class="embed-code" id="embed-modal-code" onclick="copyEmbedCode(this)" style="position:relative;">${escapeHtml(code)}</pre>
      <div style="display:flex;gap:10px;margin-top:16px;justify-content:flex-end;">
        <button onclick="copyEmbedCode(document.getElementById('embed-modal-code'));this.textContent='✓ Copied!';setTimeout(()=>this.textContent='Copy Code',2000)" class="btn-primary" style="width:auto;padding:10px 20px;font-size:13px;">Copy Code</button>
        <button onclick="this.closest('.modal').remove()" class="btn-secondary" style="padding:10px 20px;font-size:13px;">Close</button>
      </div>
    </div>
  `;
  document.body.appendChild(overlay);
  overlay.addEventListener("click", (e) => { if (e.target === overlay) overlay.remove(); });
}

function copyEmbedCode(el) {
  const text = el.textContent;
  navigator.clipboard.writeText(text).catch(() => {});
}

// ---- Conversations ----
async function loadConversations() {
  const botId = document.getElementById("conv-bot-select").value;
  if (!botId) return;

  try {
    const convs = await api(`/bots/${botId}/conversations`);
    const container = document.getElementById("conversations-list");

    if (convs.length === 0) {
      container.innerHTML = '<p style="color:#64748b">No conversations yet</p>';
      return;
    }

    container.innerHTML = convs
      .map(
        (c) => `
      <div class="conv-item" onclick="viewConversation('${c.id}')">
        <div class="conv-info">
          <h4>${escapeHtml(c.visitor_name || "Anonymous")} ${c.visitor_email ? `(${escapeHtml(c.visitor_email)})` : ""}</h4>
          <p>${c.channel} • ${c.message_count} messages</p>
        </div>
        <div class="conv-meta">${new Date(c.created_at).toLocaleDateString()}</div>
      </div>
    `
      )
      .join("");
  } catch (e) {
    console.error("Failed to load conversations:", e);
  }
}

async function viewConversation(id) {
  try {
    const conv = await api(`/conversations/${id}`);
    const container = document.getElementById("conv-messages");
    container.innerHTML = conv.messages
      .map(
        (m) => `
      <div class="conv-msg ${m.role}">
        <strong>${m.role === "user" ? "Visitor" : "Bot"}:</strong>
        ${escapeHtml(m.content)}
      </div>
    `
      )
      .join("");
    document.getElementById("conv-modal").style.display = "flex";
  } catch (e) {
    console.error("Failed to load conversation:", e);
  }
}

function closeConvModal() {
  document.getElementById("conv-modal").style.display = "none";
}

// ---- Billing ----
let billingProvider = "dev";
let billingCurrency = "USD";

function isLocalDevelopmentHost() {
  const host = window.location.hostname;
  return host === "localhost" || host === "127.0.0.1";
}

function formatPlanPrice(price) {
  const currency = billingCurrency || "USD";
  const locale = currency === "INR" ? "en-IN" : "en-US";
  try {
    return new Intl.NumberFormat(locale, {
      style: "currency",
      currency,
      maximumFractionDigits: 0,
    }).format(price);
  } catch {
    return `${currency} ${price}`;
  }
}

function billingButtonLabel(planName = "") {
  if (billingProvider === "razorpay" || billingProvider === "stripe") {
    return planName ? `Upgrade to ${escapeHtml(planName)}` : "Upgrade Plan";
  }
  if (!isLocalDevelopmentHost()) return "Configure Billing";
  return "Activate (Dev)";
}

async function loadPlans() {
  try {
    const [plansData, sub] = await Promise.all([api("/billing/plans"), api("/billing/subscription")]);
    const plans = plansData.plans || plansData;
    billingProvider = plansData.billing_provider || (plansData.razorpay_configured ? "razorpay" : plansData.stripe_configured ? "stripe" : "dev");
    billingCurrency = plansData.currency || "USD";

    // Update subscription status card
    updateSubscriptionStatusCard(sub);

    const container = document.getElementById("plans-grid");
    container.innerHTML = Object.entries(plans)
      .map(
        ([key, plan]) => `
      <div class="plan-card ${sub.plan === key ? "current" : ""}">
        <h3>${plan.name}</h3>
        <div class="price">${formatPlanPrice(plan.price)}<span>/month</span></div>
        <ul>${plan.features.map((f) => `<li>${escapeHtml(f)}</li>`).join("")}</ul>
        ${sub.plan === key ? '<button class="btn-secondary" disabled>Current Plan</button>' : key === "free" ? "" : `<button class="btn-primary" style="width:auto;padding:10px 24px" onclick="upgradePlan('${key}')">${billingButtonLabel(plan.name)}</button>`}
      </div>
    `
      )
      .join("");
  } catch (e) {
    console.error("Failed to load plans:", e);
  }
}

function updateSubscriptionStatusCard(sub) {
  const card = document.getElementById("subscription-status-card");
  const planBadge = document.getElementById("sub-plan-badge");
  const statusBadge = document.getElementById("sub-status-badge");
  const periodInfo = document.getElementById("sub-period-info");
  const cancelWarning = document.getElementById("sub-cancel-warning");
  const cancelBtn = document.getElementById("btn-cancel-sub");
  const reactivateBtn = document.getElementById("btn-reactivate-sub");

  if (!sub) {
    card.style.display = "none";
    return;
  }

  // Always show the card so plan/status/expiry is visible at a glance, including on the Free plan.
  card.style.display = "block";

  // Plan badge
  const planNames = { free: "Free", starter: "Starter", pro: "Pro", business: "Business", enterprise: "Enterprise" };
  planBadge.textContent = planNames[sub.plan] || sub.plan;
  planBadge.className = "status-badge status-active";
  planBadge.style.background = sub.plan === "free" ? "#94a3b8" : "#6366f1";
  planBadge.style.color = "white";

  const isExpired = sub.status === "expired";
  const isFree = sub.plan === "free" && !isExpired;
  const isCancelled = sub.status === "cancelled";
  const isPending = (sub.status || "").startsWith("pending_");
  const isPastDue = sub.status === "past_due";

  // Status badge
  statusBadge.textContent = isExpired
    ? "Expired"
    : isFree
      ? "No Active Subscription"
      : isPending
        ? "Payment Pending"
        : isCancelled
          ? "Cancelling"
          : isPastDue
            ? "Past Due"
            : "Active";
  statusBadge.style.background = isExpired ? "#fef3c7" : isFree ? "#f1f5f9" : isPending ? "#e0e7ff" : isCancelled ? "#fef3c7" : isPastDue ? "#fee2e2" : "#dcfce7";
  statusBadge.style.color = isExpired ? "#92400e" : isFree ? "#64748b" : isPending ? "#4338ca" : isCancelled ? "#92400e" : isPastDue ? "#dc2626" : "#166534";

  // Period info
  if (isExpired) {
    const formattedDate = sub.current_period_end
      ? new Date(sub.current_period_end).toLocaleDateString("en-US", { month: "long", day: "numeric", year: "numeric" })
      : null;
    periodInfo.textContent = formattedDate
      ? `Expired on ${formattedDate}. You're now on the Free plan.`
      : "Your subscription has expired. You're now on the Free plan.";
    periodInfo.style.color = "#92400e";
  } else if (isFree) {
    periodInfo.textContent = "Upgrade anytime to unlock more messages, bots, and features.";
    periodInfo.style.color = "#64748b";
  } else if (sub.current_period_end) {
    const endDate = new Date(sub.current_period_end);
    const formattedDate = endDate.toLocaleDateString("en-US", { month: "long", day: "numeric", year: "numeric" });
    if (isCancelled) {
      periodInfo.textContent = `Access until: ${formattedDate}`;
      periodInfo.style.color = "#f59e0b";
    } else if (isPending) {
      periodInfo.textContent = "Awaiting payment confirmation...";
      periodInfo.style.color = "#4338ca";
    } else {
      periodInfo.textContent = `Next billing date: ${formattedDate}`;
      periodInfo.style.color = "#64748b";
    }
  } else {
    periodInfo.textContent = "";
  }

  // Cancel warning
  if (isCancelled) {
    cancelWarning.style.display = "block";
    cancelWarning.innerHTML = "⚠️ Your subscription will be cancelled at the end of the billing period. You'll be downgraded to the Free plan.";
  } else {
    cancelWarning.style.display = "none";
  }

  // Action buttons — only relevant for an existing paid subscription
  if (isExpired || isFree || isPending) {
    cancelBtn.style.display = "none";
    reactivateBtn.style.display = "none";
  } else if (isCancelled) {
    cancelBtn.style.display = "none";
    reactivateBtn.style.display = "block";
  } else {
    cancelBtn.style.display = "block";
    reactivateBtn.style.display = "none";
  }
}

async function cancelSubscription() {
  const confirmed = await showConfirmModal(
    "⚠️",
    "Cancel Subscription",
    "Are you sure you want to cancel your subscription? You'll keep access until the end of your billing period, then be downgraded to the Free plan.",
    "Yes, Cancel",
    "Keep Subscription",
    true
  );
  
  if (!confirmed) return;

  try {
    await api("/billing/cancel", { method: "POST" });
    showInfoModal("✅", "Subscription Cancelled", "Your subscription has been cancelled. You'll retain access until the end of your billing period.", "success");
    await loadPlans();
  } catch (e) {
    showInfoModal("❌", "Cancellation Failed", e.message || "Failed to cancel subscription. Please try again.", "error");
  }
}

async function reactivateSubscription() {
  try {
    await api("/billing/reactivate", { method: "POST" });
    showInfoModal("🎉", "Subscription Reactivated", "Your subscription has been reactivated. You'll continue to be billed normally.", "success");
    await loadPlans();
  } catch (e) {
    showInfoModal("❌", "Reactivation Failed", e.message || "Failed to reactivate subscription. Please subscribe to a new plan.", "error");
  }
}

async function upgradePlan(plan) {
  try {
    if (billingProvider === "dev" && !isLocalDevelopmentHost()) {
      showInfoModal(
        '⚠️',
        'Billing Not Configured',
        'Razorpay/Stripe is not configured on this environment. Please add billing keys in server settings before activating a paid plan.',
        'warning'
      );
      return;
    }

    const endpoint = billingProvider === "dev" ? "/billing/upgrade-dev" : "/billing/checkout";
    const data = await api(endpoint, {
      method: "POST",
      body: JSON.stringify({ plan }),
    });
    if (data.provider === "razorpay") {
      openRazorpayCheckout(data);
    } else if (data.checkout_url) {
      window.location.href = data.checkout_url;
    } else if (data.plan) {
      showInfoModal('🎉', 'Upgrade Successful!', `You've been upgraded to the <strong>${data.plan}</strong> plan. Enjoy your new features!`, 'success');
      loadPlans();
    }
  } catch (e) {
    const msg = e.message || "Failed to process upgrade";
    showInfoModal('❌', 'Upgrade Failed', msg, 'error');
  }
}

function openRazorpayCheckout(checkout) {
  if (!window.Razorpay) {
    showInfoModal('⚠️', 'Payment Unavailable', 'Razorpay Checkout could not be loaded. Please check your internet connection and try again.', 'warning');
    return;
  }

  const options = {
    key: checkout.key_id,
    subscription_id: checkout.subscription_id,
    name: checkout.name || "Talkent Assist",
    description: checkout.description || "Monthly subscription",
    prefill: checkout.prefill || {},
    theme: { color: "#667eea" },
    handler: async function (response) {
      try {
        const verified = await api("/billing/razorpay/verify", {
          method: "POST",
          body: JSON.stringify({
            plan: checkout.plan,
            razorpay_payment_id: response.razorpay_payment_id,
            razorpay_subscription_id: response.razorpay_subscription_id,
            razorpay_signature: response.razorpay_signature,
          }),
        });
        showInfoModal('🎉', 'Payment Successful!', `You've been upgraded to the <strong>${verified.plan}</strong> plan. Thank you for your purchase!`, 'success');
        await loadPlans();
        await loadOverview();
      } catch (e) {
        showInfoModal('❌', 'Payment Failed', e.message || 'Payment verification failed. Please contact support if you were charged.', 'error');
      }
    },
    modal: {
      ondismiss: function () {
        loadPlans();
      },
    },
  };

  const razorpayCheckout = new Razorpay(options);
  razorpayCheckout.open();
}

// ---- Embed ----
function showEmbedCode() {
  const botId = document.getElementById("embed-bot-select").value;
  const el = document.getElementById("embed-code");
  if (!botId) {
    el.style.display = "none";
    return;
  }
  el.style.display = "block";
  el.textContent = `<!-- Talkent Assist Widget -->\n<script>\n  window.CHATBOT_CONFIG = { botId: "${botId}", apiUrl: "${window.location.origin}" };\n</script>\n<script src="${window.location.origin}/static/chatbot-widget.js" defer><\/script>`;
}

// ---- Billing Tabs ----
function switchBillingTab(tab) {
  document.querySelectorAll("#section-billing .admin-tab").forEach(t => t.classList.remove("active"));
  document.querySelector(`#section-billing [data-tab="${tab}"]`).classList.add("active");
  document.querySelectorAll(".billing-tab-content").forEach(c => c.style.display = "none");
  document.getElementById(`billing-tab-${tab}`).style.display = "block";

  if (tab === "payments") loadPaymentHistory();
  if (tab === "subhistory") loadSubscriptionHistory();
  if (tab === "apikeys") loadApiKeys();
}

// ---- Subscription History ----
async function loadSubscriptionHistory() {
  try {
    const data = await api("/billing/subscription/history");
    const tbody = document.getElementById("subscription-history-body");
    const emptyEl = document.getElementById("subscription-history-empty");
    const tableEl = document.getElementById("subscription-history-table");

    if (!data.events || data.events.length === 0) {
      tableEl.style.display = "none";
      emptyEl.style.display = "block";
      return;
    }

    tableEl.style.display = "table";
    emptyEl.style.display = "none";

    const eventLabels = {
      upgraded: { label: "Upgraded", color: "#22c55e", icon: "⬆️" },
      downgraded: { label: "Downgraded", color: "#f59e0b", icon: "⬇️" },
      cancelled: { label: "Cancelled", color: "#ef4444", icon: "❌" },
      reactivated: { label: "Reactivated", color: "#6366f1", icon: "🔄" },
      expired: { label: "Expired", color: "#64748b", icon: "⏰" },
      created: { label: "Created", color: "#22c55e", icon: "✨" },
    };

    const planNames = { free: "Free", starter: "Starter", pro: "Pro", business: "Business", enterprise: "Enterprise" };

    tbody.innerHTML = data.events.map(e => {
      const evt = eventLabels[e.event_type] || { label: e.event_type, color: "#64748b", icon: "📝" };
      const statusColors = {
        active: { bg: "#dcfce7", color: "#166534" },
        cancelled: { bg: "#fef3c7", color: "#92400e" },
        expired: { bg: "#f1f5f9", color: "#64748b" },
      };
      const statusStyle = statusColors[e.status] || statusColors.active;
      
      return `
        <tr>
          <td>${new Date(e.created_at).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", hour: "2-digit", minute: "2-digit" })}</td>
          <td><span style="color:${evt.color};font-weight:500">${evt.icon} ${evt.label}</span></td>
          <td>${e.from_plan ? planNames[e.from_plan] || e.from_plan : "—"}</td>
          <td>${e.to_plan ? planNames[e.to_plan] || e.to_plan : "—"}</td>
          <td><span class="status-badge" style="background:${statusStyle.bg};color:${statusStyle.color}">${e.status}</span></td>
        </tr>
      `;
    }).join("");
  } catch (e) {
    console.error("Failed to load subscription history:", e);
  }
}

// ---- Payment History ----
let paymentHistoryPage = 1;
let paymentHistoryData = [];

async function loadPaymentHistory(page = 1) {
  paymentHistoryPage = page;
  try {
    const data = await api(`/billing/payments?page=${page}&per_page=10`);
    paymentHistoryData = data.payments;
    const tbody = document.getElementById("payment-history-body");
    const emptyEl = document.getElementById("payment-history-empty");
    const tableEl = document.getElementById("payment-history-table");

    if (data.payments.length === 0) {
      tableEl.style.display = "none";
      emptyEl.style.display = "block";
      document.getElementById("payment-history-pagination").innerHTML = "";
      return;
    }

    tableEl.style.display = "table";
    emptyEl.style.display = "none";

    tbody.innerHTML = data.payments.map((p, index) => `
      <tr class="clickable-row" onclick="showPaymentDetails(${index})">
        <td>${new Date(p.created_at).toLocaleDateString()}</td>
        <td>${escapeHtml(p.plan_name)}</td>
        <td>${formatCurrency(p.amount, p.currency)}</td>
        <td><span class="status-badge status-${p.status}">${p.status}</span></td>
        <td>${p.provider}</td>
      </tr>
    `).join("");

    renderPagination("payment-history-pagination", data.total, page, 10, loadPaymentHistory);
  } catch (e) {
    console.error("Failed to load payment history:", e);
  }
}

function showPaymentDetails(index) {
  const p = paymentHistoryData[index];
  if (!p) return;

  const content = document.getElementById("customer-payment-detail-content");
  content.innerHTML = `
    <div class="payment-detail-card">
      <div class="payment-detail-header">
        <div class="payment-amount">${formatCurrency(p.amount, p.currency)}</div>
        <span class="status-badge status-${p.status}">${p.status}</span>
      </div>

      <div class="payment-detail-grid">
        <div class="payment-detail-item">
          <label>Plan</label>
          <span>${escapeHtml(p.plan_name)}</span>
        </div>
        <div class="payment-detail-item">
          <label>Date</label>
          <span>${new Date(p.created_at).toLocaleString()}</span>
        </div>
        <div class="payment-detail-item">
          <label>Provider</label>
          <span>${p.provider.charAt(0).toUpperCase() + p.provider.slice(1)}</span>
        </div>
        ${p.provider_payment_id ? `
        <div class="payment-detail-item">
          <label>Transaction ID</label>
          <span class="transaction-id">${p.provider_payment_id}</span>
        </div>
        ` : ''}
        ${p.description ? `
        <div class="payment-detail-item full-width">
          <label>Description</label>
          <span>${escapeHtml(p.description)}</span>
        </div>
        ` : ''}
        ${p.failure_reason ? `
        <div class="payment-detail-item full-width">
          <label>Failure Reason</label>
          <span class="failure-text">${escapeHtml(p.failure_reason)}</span>
        </div>
        ` : ''}
      </div>
    </div>
  `;

  document.getElementById("customer-payment-detail-modal").style.display = "flex";
}

function closeCustomerPaymentDetailModal() {
  document.getElementById("customer-payment-detail-modal").style.display = "none";
}

function formatCurrency(amount, currency = "INR") {
  const locale = currency === "INR" ? "en-IN" : "en-US";
  try {
    return new Intl.NumberFormat(locale, {
      style: "currency",
      currency: currency,
      maximumFractionDigits: 0,
    }).format(amount);
  } catch {
    return `${currency} ${amount}`;
  }
}

function renderPagination(containerId, total, currentPage, perPage, loadFn) {
  const container = document.getElementById(containerId);
  const totalPages = Math.ceil(total / perPage);
  if (totalPages <= 1) {
    container.innerHTML = "";
    return;
  }

  let html = '<div class="pagination-controls">';
  if (currentPage > 1) {
    html += `<button onclick="${loadFn.name}(${currentPage - 1})" class="btn-secondary" style="padding:6px 12px">← Prev</button>`;
  }
  html += `<span style="padding:0 12px;color:#64748b">Page ${currentPage} of ${totalPages}</span>`;
  if (currentPage < totalPages) {
    html += `<button onclick="${loadFn.name}(${currentPage + 1})" class="btn-secondary" style="padding:6px 12px">Next →</button>`;
  }
  html += '</div>';
  container.innerHTML = html;
}

// ---- API Keys Management ----
let currentUserPlan = "free";

async function loadApiKeys() {
  const upgradeNotice = document.getElementById("api-keys-upgrade-notice");
  const container = document.getElementById("api-keys-container");
  const createBtn = document.querySelector('#billing-tab-apikeys .btn-primary');
  
  // Check if user has Business/Enterprise plan
  try {
    const sub = await api("/billing/subscription");
    currentUserPlan = sub.plan || "free";
    
    if (!["business", "enterprise"].includes(currentUserPlan)) {
      upgradeNotice.style.display = "block";
      container.style.display = "none";
      if (createBtn) createBtn.style.display = "none";
      return;
    }
    
    upgradeNotice.style.display = "none";
    container.style.display = "block";
    if (createBtn) createBtn.style.display = "inline-flex";
  } catch (e) {
    console.error("Failed to get subscription:", e);
  }
  
  // Load API keys
  try {
    const keys = await api("/auth/api-keys");
    const tbody = document.getElementById("api-keys-body");
    const emptyEl = document.getElementById("api-keys-empty");
    const tableEl = document.getElementById("api-keys-table");
    
    if (keys.length === 0) {
      tableEl.style.display = "none";
      emptyEl.style.display = "block";
      return;
    }
    
    tableEl.style.display = "table";
    emptyEl.style.display = "none";
    
    tbody.innerHTML = keys.map(k => `
      <tr>
        <td><strong>${escapeHtml(k.name)}</strong></td>
        <td><code style="background:#f1f5f9;padding:4px 8px;border-radius:4px;font-size:12px">${k.key_preview}</code></td>
        <td>${new Date(k.created_at).toLocaleDateString()}</td>
        <td>${k.last_used_at ? new Date(k.last_used_at).toLocaleDateString() : '<span style="color:#94a3b8">Never</span>'}</td>
        <td>${k.is_active ? '<span class="status-badge status-active">Active</span>' : '<span class="status-badge status-cancelled">Revoked</span>'}</td>
        <td>
          ${k.is_active ? `<button class="btn-danger" style="padding:6px 12px;font-size:12px" onclick="revokeApiKey('${k.id}', '${escapeHtml(k.name)}')">Revoke</button>` : ''}
        </td>
      </tr>
    `).join("");
  } catch (e) {
    console.error("Failed to load API keys:", e);
  }
}

function showCreateApiKeyModal() {
  const modal = document.createElement("div");
  modal.className = "modal";
  modal.id = "create-api-key-modal";
  modal.innerHTML = `
    <div class="modal-content" style="max-width:480px">
      <div class="modal-header">
        <h2>Create API Key</h2>
        <button class="btn-icon" onclick="closeCreateApiKeyModal()">×</button>
      </div>
      <form onsubmit="createApiKey(event)">
        <label>Key Name</label>
        <input type="text" id="api-key-name" placeholder="e.g., Production Server" required maxlength="100">
        <p style="font-size:12px;color:#64748b;margin:8px 0 24px">Give your key a name to remember what it's used for.</p>
        <div style="display:flex;gap:12px;justify-content:flex-end">
          <button type="button" class="btn-secondary" onclick="closeCreateApiKeyModal()">Cancel</button>
          <button type="submit" class="btn-primary">Create Key</button>
        </div>
      </form>
    </div>
  `;
  document.body.appendChild(modal);
  document.getElementById("api-key-name").focus();
}

function closeCreateApiKeyModal() {
  const modal = document.getElementById("create-api-key-modal");
  if (modal) modal.remove();
}

async function createApiKey(e) {
  e.preventDefault();
  const name = document.getElementById("api-key-name").value.trim();
  if (!name) return;
  
  try {
    const result = await api("/auth/api-keys", "POST", { name });
    closeCreateApiKeyModal();
    
    // Show the key (only visible once)
    showNewApiKeyModal(result.key, result.name);
    loadApiKeys();
  } catch (e) {
    alert(e.message || "Failed to create API key");
  }
}

function showNewApiKeyModal(key, name) {
  const modal = document.createElement("div");
  modal.className = "modal";
  modal.id = "new-api-key-modal";
  modal.innerHTML = `
    <div class="modal-content" style="max-width:560px">
      <div class="modal-header">
        <h2>🔑 API Key Created</h2>
        <button class="btn-icon" onclick="closeNewApiKeyModal()">×</button>
      </div>
      <div style="background:#fef3c7;border:1px solid #f59e0b;border-radius:8px;padding:16px;margin-bottom:20px">
        <strong style="color:#92400e">⚠️ Save this key now!</strong>
        <p style="margin:8px 0 0;color:#92400e;font-size:14px">This is the only time you'll see the full key. Store it securely.</p>
      </div>
      <label>Key Name</label>
      <input type="text" value="${escapeHtml(name)}" readonly style="background:#f8fafc">
      <label style="margin-top:16px">API Key</label>
      <div style="display:flex;gap:8px">
        <input type="text" id="new-api-key-value" value="${key}" readonly style="font-family:monospace;background:#f8fafc">
        <button type="button" class="btn-secondary" onclick="copyApiKey()" style="flex-shrink:0">📋 Copy</button>
      </div>
      <div id="api-key-copied" style="display:none;color:#16a34a;font-size:14px;margin-top:8px">✓ Copied to clipboard!</div>
      <div style="margin-top:24px;text-align:right">
        <button type="button" class="btn-primary" onclick="closeNewApiKeyModal()">Done</button>
      </div>
    </div>
  `;
  document.body.appendChild(modal);
}

function closeNewApiKeyModal() {
  const modal = document.getElementById("new-api-key-modal");
  if (modal) modal.remove();
}

function copyApiKey() {
  const input = document.getElementById("new-api-key-value");
  input.select();
  navigator.clipboard.writeText(input.value);
  document.getElementById("api-key-copied").style.display = "block";
  setTimeout(() => {
    const el = document.getElementById("api-key-copied");
    if (el) el.style.display = "none";
  }, 3000);
}

async function revokeApiKey(keyId, keyName) {
  if (!confirm(`Revoke API key "${keyName}"?\n\nThis will immediately disable the key and any applications using it will stop working.`)) {
    return;
  }
  
  try {
    await api(`/auth/api-keys/${keyId}`, "DELETE");
    loadApiKeys();
  } catch (e) {
    alert(e.message || "Failed to revoke API key");
  }
}

// ---- Admin Functions ----
let adminCustomersPage = 1;
let adminPaymentsPage = 1;

function switchAdminTab(tab) {
  document.querySelectorAll(".admin-tab").forEach(t => t.classList.remove("active"));
  document.querySelector(`[data-tab="${tab}"]`).classList.add("active");
  document.querySelectorAll(".admin-tab-content").forEach(c => c.style.display = "none");
  document.getElementById(`admin-tab-${tab}`).style.display = "block";

  if (tab === "customers") loadAdminCustomers();
  if (tab === "payments") loadAdminPayments();
}

async function loadAdminData() {
  loadAdminCustomers();
}

async function loadAdminCustomers(page = 1) {
  adminCustomersPage = page;
  try {
    const data = await api(`/billing/admin/customers?page=${page}&per_page=20`);
    const tbody = document.getElementById("admin-customers-body");

    tbody.innerHTML = data.customers.map(c => `
      <tr>
        <td>${escapeHtml(c.email)}</td>
        <td>${escapeHtml(c.company_name || "-")}</td>
        <td><span class="plan-badge plan-${c.plan}">${c.plan}</span></td>
        <td>${c.total_payments}</td>
        <td>${formatCurrency(c.total_amount)}</td>
        <td>${new Date(c.created_at).toLocaleDateString()}</td>
        <td><button onclick="viewCustomerPayments('${c.id}', '${escapeHtml(c.email)}')" class="btn-secondary" style="padding:4px 10px;font-size:12px">View</button></td>
      </tr>
    `).join("");

    renderPagination("admin-customers-pagination", data.total, page, 20, loadAdminCustomers);
  } catch (e) {
    console.error("Failed to load customers:", e);
  }
}

async function loadAdminPayments(page = 1, userId = null) {
  adminPaymentsPage = page;
  try {
    let url = `/billing/admin/payments?page=${page}&per_page=20`;
    if (userId) url += `&user_id=${userId}`;

    const data = await api(url);
    const tbody = document.getElementById("admin-payments-body");

    tbody.innerHTML = data.payments.map(p => `
      <tr>
        <td>${new Date(p.created_at).toLocaleDateString()}</td>
        <td>${escapeHtml(p.user_email)}</td>
        <td>${escapeHtml(p.plan_name)}</td>
        <td>${formatCurrency(p.amount, p.currency)}</td>
        <td><span class="status-badge status-${p.status}">${p.status}</span></td>
        <td>${p.provider}</td>
        <td><button onclick="viewPaymentDetail('${p.id}')" class="btn-secondary" style="padding:4px 10px;font-size:12px">Details</button></td>
      </tr>
    `).join("");

    renderPagination("admin-payments-pagination", data.total, page, 20, loadAdminPayments);
  } catch (e) {
    console.error("Failed to load payments:", e);
  }
}

async function viewPaymentDetail(paymentId) {
  try {
    const data = await api(`/billing/admin/payments/${paymentId}`);
    const content = document.getElementById("payment-detail-content");

    content.innerHTML = `
      <div style="display:grid;gap:16px">
        <div class="detail-section">
          <h3 style="font-size:14px;color:#64748b;margin-bottom:8px">Payment Info</h3>
          <div class="detail-grid">
            <div><strong>Amount:</strong> ${formatCurrency(data.payment.amount, data.payment.currency)}</div>
            <div><strong>Status:</strong> <span class="status-badge status-${data.payment.status}">${data.payment.status}</span></div>
            <div><strong>Plan:</strong> ${data.payment.plan_name}</div>
            <div><strong>Provider:</strong> ${data.payment.provider}</div>
            <div><strong>Date:</strong> ${new Date(data.payment.created_at).toLocaleString()}</div>
            ${data.payment.provider_payment_id ? `<div><strong>Payment ID:</strong> <code style="font-size:11px">${data.payment.provider_payment_id}</code></div>` : ""}
            ${data.payment.description ? `<div><strong>Description:</strong> ${escapeHtml(data.payment.description)}</div>` : ""}
            ${data.payment.failure_reason ? `<div><strong>Failure Reason:</strong> <span style="color:#dc2626">${escapeHtml(data.payment.failure_reason)}</span></div>` : ""}
          </div>
        </div>

        <div class="detail-section">
          <h3 style="font-size:14px;color:#64748b;margin-bottom:8px">Customer Info</h3>
          <div class="detail-grid">
            <div><strong>Email:</strong> ${escapeHtml(data.user.email)}</div>
            <div><strong>Company:</strong> ${escapeHtml(data.user.company_name || "-")}</div>
            <div><strong>Joined:</strong> ${new Date(data.user.created_at).toLocaleDateString()}</div>
          </div>
        </div>

        ${data.subscription ? `
        <div class="detail-section">
          <h3 style="font-size:14px;color:#64748b;margin-bottom:8px">Current Subscription</h3>
          <div class="detail-grid">
            <div><strong>Plan:</strong> <span class="plan-badge plan-${data.subscription.plan}">${data.subscription.plan}</span></div>
            <div><strong>Status:</strong> ${data.subscription.status}</div>
            <div><strong>Messages:</strong> ${data.subscription.messages_used} / ${data.subscription.messages_limit}</div>
          </div>
        </div>
        ` : ""}
      </div>
    `;

    document.getElementById("payment-detail-modal").style.display = "flex";
  } catch (e) {
    showInfoModal("❌", "Error", "Failed to load payment details", "error");
  }
}

function closePaymentDetailModal() {
  document.getElementById("payment-detail-modal").style.display = "none";
}

async function viewCustomerPayments(userId, email) {
  const content = document.getElementById("customer-detail-content");
  content.innerHTML = `<p style="text-align:center;padding:20px">Loading...</p>`;
  document.getElementById("customer-detail-modal").style.display = "flex";

  try {
    const data = await api(`/billing/admin/payments?user_id=${userId}&per_page=50`);

    if (data.payments.length === 0) {
      content.innerHTML = `
        <div style="text-align:center;padding:32px;color:#64748b">
          <p>No payments found for ${escapeHtml(email)}</p>
        </div>
      `;
      return;
    }

    content.innerHTML = `
      <p style="margin-bottom:16px;color:#64748b">${data.total} payment(s) for <strong>${escapeHtml(email)}</strong></p>
      <table class="data-table">
        <thead>
          <tr>
            <th>Date</th>
            <th>Plan</th>
            <th>Amount</th>
            <th>Status</th>
            <th>Provider</th>
          </tr>
        </thead>
        <tbody>
          ${data.payments.map(p => `
            <tr>
              <td>${new Date(p.created_at).toLocaleDateString()}</td>
              <td>${escapeHtml(p.plan_name)}</td>
              <td>${formatCurrency(p.amount, p.currency)}</td>
              <td><span class="status-badge status-${p.status}">${p.status}</span></td>
              <td>${p.provider}</td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    `;
  } catch (e) {
    content.innerHTML = `<p style="text-align:center;color:#dc2626;padding:20px">Failed to load payments</p>`;
  }
}

function closeCustomerDetailModal() {
  document.getElementById("customer-detail-modal").style.display = "none";
}

// ---- Knowledge Base ----
function renderKbEntries(kb) {
  const container = document.getElementById("kb-entries");
  if (!kb || !kb.texts || kb.texts.length === 0) {
    container.innerHTML = '<p style="color:#64748b;font-size:13px">No knowledge base entries yet. Add text or upload a file above.</p>';
    return;
  }
  container.innerHTML = `<label style="margin-bottom:8px;display:block">Current Entries (${kb.texts.length})</label>` +
    kb.texts.map((t, i) => `
      <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px 12px;margin-bottom:8px;display:flex;justify-content:space-between;align-items:flex-start;gap:12px">
        <span style="font-size:13px;color:#334155;flex:1;word-break:break-word">${escapeHtml(t.length > 200 ? t.slice(0, 200) + '...' : t)}</span>
        <button onclick="deleteKbEntry(${i})" style="background:#fee2e2;color:#dc2626;border:none;border-radius:4px;padding:4px 8px;cursor:pointer;font-size:12px;flex-shrink:0">✕</button>
      </div>
    `).join("");
}

async function addKbText() {
  const botId = document.getElementById("bot-edit-id").value;
  if (!botId) return alert("Save the bot first, then add knowledge base entries.");
  const text = document.getElementById("kb-text-input").value.trim();
  if (!text) return alert("Enter some text to add.");
  try {
    const bot = await api(`/bots/${botId}/knowledge`, {
      method: "POST",
      body: JSON.stringify({ texts: [text] }),
    });
    document.getElementById("kb-text-input").value = "";
    renderKbEntries(bot.knowledge_base);
    // Update local bots array
    const idx = bots.findIndex(b => b.id === botId);
    if (idx !== -1) bots[idx] = bot;
  } catch (e) {
    alert("Failed to add knowledge entry");
  }
}

async function uploadKbFile() {
  const botId = document.getElementById("bot-edit-id").value;
  if (!botId) return alert("Save the bot first, then upload files.");
  const fileInput = document.getElementById("kb-file-input");
  const file = fileInput.files[0];
  if (!file) return alert("Select a file first.");

  const formData = new FormData();
  formData.append("file", file);
  try {
    const res = await fetch(`${API}/bots/${botId}/knowledge/upload`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: formData,
    });
    const bot = await res.json();
    if (!res.ok) throw new Error(bot.detail || "Upload failed");
    fileInput.value = "";
    renderKbEntries(bot.knowledge_base);
    const idx = bots.findIndex(b => b.id === botId);
    if (idx !== -1) bots[idx] = bot;
  } catch (e) {
    alert(e.message || "Failed to upload file");
  }
}

async function deleteKbEntry(index) {
  const botId = document.getElementById("bot-edit-id").value;
  const confirmed = await showConfirmModal('📚', 'Remove Entry', 'Are you sure you want to remove this knowledge base entry?', 'Remove', 'Cancel', true);
  if (!confirmed) return;
  try {
    const bot = await api(`/bots/${botId}/knowledge/${index}`, { method: "DELETE" });
    renderKbEntries(bot.knowledge_base);
    const idx = bots.findIndex(b => b.id === botId);
    if (idx !== -1) bots[idx] = bot;
  } catch (e) {
    showInfoModal('❌', 'Error', 'Failed to delete entry. Please try again.');
  }
}

// ---- Website Scraper ----
async function scrapeWebsite() {
  const botId = document.getElementById("bot-edit-id").value;
  if (!botId) return showToast("Please save the bot first, then scrape a website.", "warning", 5000);
  const url = document.getElementById("scrape-url-input").value.trim();
  if (!url) return showToast("Enter a website URL to scrape.", "warning");

  const btn = document.getElementById("scrape-btn");
  const status = document.getElementById("scrape-status");
  btn.disabled = true;
  btn.textContent = "⏳ Scraping...";
  status.style.display = "block";
  status.textContent = "Crawling website pages and extracting content...";

  try {
    const maxPages = parseInt(document.getElementById("scrape-max-pages").value) || 10;
    const result = await api(`/bots/${botId}/scrape-url`, {
      method: "POST",
      body: JSON.stringify({ url, max_pages: maxPages }),
    });
    status.innerHTML = `✅ <strong>${result.pages_indexed}</strong> pages indexed with <strong>${result.total_chunks}</strong> knowledge chunks.`;
    status.style.color = "#16a34a";
    document.getElementById("scrape-url-input").value = "";

    // Refresh documents list if available
    if (typeof loadDocuments === "function") loadDocuments(botId);
    // Reload bot to update KB entries
    const bot = await api(`/bots/${botId}`);
    const idx = bots.findIndex(b => b.id === botId);
    if (idx !== -1) bots[idx] = bot;
  } catch (e) {
    status.textContent = "❌ " + (e.message || "Failed to scrape website");
    status.style.color = "#dc2626";
  } finally {
    btn.disabled = false;
    btn.textContent = "🔍 Scrape & Import";
  }
}

// ---- Install / Embed ----
function showInstallTab(tab) {
  const botId = document.getElementById("bot-edit-id").value;
  const baseUrl = window.location.origin;
  const codeEl = document.getElementById("install-code");
  const instrEl = document.getElementById("install-instructions");

  // Update active tab button
  document.querySelectorAll(".install-tab").forEach(b => b.classList.remove("active"));
  document.querySelector(`.install-tab[data-tab="${tab}"]`)?.classList.add("active");

  if (tab === "embed") {
    codeEl.textContent = `<!-- Talkent Assist Widget -->\n<script>\n  window.CHATBOT_CONFIG = { botId: "${botId}", apiUrl: "${baseUrl}" };\n</script>\n<script src="${baseUrl}/static/chatbot-widget.js" defer></script>`;
    instrEl.textContent = "Paste this code before the closing </body> tag on any HTML page.";
  } else if (tab === "wordpress") {
    codeEl.textContent = `Download the plugin file from:\n${baseUrl}/widget/${botId}/wordpress\n\nOr manually add to your theme's functions.php:\n\nfunction talkent_chatbot() {\n  echo '<script>window.CHATBOT_CONFIG={botId:"${botId}",apiUrl:"${baseUrl}"};</script>';\n  echo '<script src="${baseUrl}/static/chatbot-widget.js" defer></script>';\n}\nadd_action('wp_footer', 'talkent_chatbot');`;
    instrEl.innerHTML = '1. Download the plugin file → 2. WordPress Admin → Plugins → Add New → Upload Plugin → Activate<br>Or paste the PHP code into your theme\'s <code>functions.php</code>.';
  } else if (tab === "shopify") {
    codeEl.textContent = `<!-- Add before </body> in theme.liquid -->\n<script>\n  window.CHATBOT_CONFIG = { botId: "${botId}", apiUrl: "${baseUrl}" };\n</script>\n<script src="${baseUrl}/static/chatbot-widget.js" defer></script>`;
    instrEl.innerHTML = '1. Shopify Admin → Online Store → Themes → Edit Code<br>2. Open <code>Layout/theme.liquid</code><br>3. Paste the code before <code>&lt;/body&gt;</code> → Save';
  }
}

function copyInstallCode() {
  const code = document.getElementById("install-code").textContent;
  navigator.clipboard.writeText(code).then(() => {
    showInfoModal('📋', 'Copied!', 'Install code copied to clipboard.', 'success');
  });
}

// ---- Onboarding Wizard ----
function showOnboarding() {
  const overlay = document.createElement("div");
  overlay.className = "modal";
  overlay.id = "onboarding-modal";
  overlay.innerHTML = `
    <div class="modal-content" style="max-width:560px;text-align:center;padding:40px">
      <h2 style="margin:0 0 8px;font-size:24px">🚀 Let's set up your first chatbot!</h2>
      <p style="color:#64748b;margin:0 0 24px">It takes less than 60 seconds. Just paste your website URL.</p>

      <div id="onboard-step-1">
        <div style="text-align:left;margin-bottom:16px">
          <label style="font-weight:600;font-size:14px">Your Website URL</label>
          <input type="url" id="onboard-url" placeholder="https://yourcompany.com" style="width:100%;margin-top:6px;padding:12px;font-size:15px;border-radius:8px;border:1px solid #e2e8f0" />
        </div>
        <div style="text-align:left;margin-bottom:16px">
          <label style="font-weight:600;font-size:14px">Industry</label>
          <select id="onboard-industry" style="width:100%;margin-top:6px;padding:12px;font-size:14px;border-radius:8px;border:1px solid #e2e8f0">
            <option value="e-commerce">🛒 E-commerce / Online Store</option>
            <option value="saas">💻 SaaS / Software</option>
            <option value="restaurant">🍕 Restaurant / Food</option>
            <option value="real-estate">🏠 Real Estate</option>
            <option value="other" selected>📦 Other</option>
          </select>
        </div>
        <div style="text-align:left;margin-bottom:20px">
          <label style="font-weight:600;font-size:14px">Bot Name (optional)</label>
          <input type="text" id="onboard-bot-name" placeholder="e.g. Sales Assistant" style="width:100%;margin-top:6px;padding:12px;font-size:15px;border-radius:8px;border:1px solid #e2e8f0" />
        </div>
        <button onclick="runOnboarding()" class="btn-primary" id="onboard-btn" style="width:100%;padding:14px;font-size:16px;font-weight:600">
          ✨ Create My Bot & Import Website
        </button>
        <button onclick="skipOnboarding()" style="margin-top:12px;background:none;border:none;color:#94a3b8;cursor:pointer;font-size:13px;text-decoration:underline">
          Skip for now, I'll set up later
        </button>
      </div>

      <div id="onboard-progress" style="display:none">
        <div style="margin:20px 0">
          <div class="spinner" style="width:48px;height:48px;border:4px solid #e2e8f0;border-top-color:#667eea;border-radius:50%;animation:spin 1s linear infinite;margin:0 auto"></div>
        </div>
        <p id="onboard-status" style="color:#667eea;font-weight:600">Creating your bot...</p>
      </div>

      <div id="onboard-done" style="display:none">
        <div style="font-size:48px;margin-bottom:12px">🎉</div>
        <h3 style="color:#16a34a;margin:0 0 8px">Your bot is ready!</h3>
        <p id="onboard-result" style="color:#64748b;margin:0 0 20px"></p>
        <div style="background:#f0f4ff;border-radius:8px;padding:16px;margin-bottom:16px;text-align:left">
          <label style="font-size:12px;font-weight:600;color:#4338ca">EMBED CODE</label>
          <pre id="onboard-embed" style="font-size:11px;margin:8px 0 0;overflow-x:auto;white-space:pre-wrap;color:#334155"></pre>
        </div>
        <button onclick="closeOnboarding()" class="btn-primary" style="width:100%;padding:14px;font-size:16px">
          Go to Dashboard →
        </button>
      </div>
    </div>
  `;
  overlay.style.display = "flex";
  document.body.appendChild(overlay);
}

async function runOnboarding() {
  const url = document.getElementById("onboard-url").value.trim();
  const industry = document.getElementById("onboard-industry").value;
  const botName = document.getElementById("onboard-bot-name").value.trim();

  document.getElementById("onboard-step-1").style.display = "none";
  document.getElementById("onboard-progress").style.display = "block";

  const statusEl = document.getElementById("onboard-status");
  statusEl.textContent = url ? "Scraping your website..." : "Creating your bot...";

  try {
    const result = await api("/onboarding/setup", {
      method: "POST",
      body: JSON.stringify({
        website_url: url || null,
        industry,
        bot_name: botName || null,
      }),
    });

    document.getElementById("onboard-progress").style.display = "none";
    document.getElementById("onboard-done").style.display = "block";

    let msg = `Bot "<strong>${result.bot_name}</strong>" created.`;
    if (result.scrape_result && result.scrape_result.pages_indexed) {
      msg += ` Imported ${result.scrape_result.pages_indexed} pages (${result.scrape_result.total_chunks} knowledge chunks).`;
    }
    document.getElementById("onboard-result").innerHTML = msg;
    document.getElementById("onboard-embed").textContent = result.embed_code;

    loadBots();
  } catch (e) {
    statusEl.textContent = "❌ " + (e.message || "Setup failed");
    statusEl.style.color = "#dc2626";
    setTimeout(() => {
      document.getElementById("onboard-progress").style.display = "none";
      document.getElementById("onboard-step-1").style.display = "block";
    }, 3000);
  }
}

async function skipOnboarding() {
  try { await api("/onboarding/skip", { method: "POST" }); } catch {}
  closeOnboarding();
}

function closeOnboarding() {
  const modal = document.getElementById("onboarding-modal");
  if (modal) modal.remove();
}

// ---- Referral System ----
async function loadReferralInfo() {
  try {
    const data = await api("/referral/info");
    const container = document.getElementById("referral-content");
    if (!container) return;
    container.innerHTML = `
      <div style="background:#f0f4ff;border-radius:12px;padding:24px;margin-bottom:16px">
        <h3 style="margin:0 0 8px;font-size:16px">🎁 Your Referral Link</h3>
        <div style="display:flex;gap:8px;align-items:center">
          <input type="text" value="${data.referral_link}" readonly style="flex:1;padding:10px;border-radius:8px;border:1px solid #e2e8f0;font-size:13px;background:#fff" id="referral-link-input" />
          <button onclick="copyReferralLink()" class="btn-primary" style="width:auto;padding:10px 16px;white-space:nowrap">📋 Copy</button>
        </div>
        <p style="font-size:12px;color:#64748b;margin:8px 0 0">Share this link. When someone signs up and upgrades, you both get bonus messages!</p>
      </div>
      <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:12px;text-align:center">
        <div style="background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:16px">
          <div style="font-size:28px;font-weight:700;color:#667eea">${data.total_referrals}</div>
          <div style="font-size:12px;color:#64748b;margin-top:4px">People Referred</div>
        </div>
        <div style="background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:16px">
          <div style="font-size:28px;font-weight:700;color:#48bb78">${data.paid_referrals}</div>
          <div style="font-size:12px;color:#64748b;margin-top:4px">Paid Upgrades</div>
        </div>
        <div style="background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:16px">
          <div style="font-size:28px;font-weight:700;color:#ed8936">${data.rewards_earned * 500}</div>
          <div style="font-size:12px;color:#64748b;margin-top:4px">Bonus Messages Earned</div>
        </div>
      </div>
      <div style="margin-top:16px;background:#fffbeb;border:1px solid #fbbf24;border-radius:8px;padding:12px;font-size:13px">
        <strong>How it works:</strong> Share your link → Friend signs up → They get <strong>200 bonus messages</strong> → When they upgrade to a paid plan, you get <strong>500 bonus messages</strong>!
      </div>
    `;
  } catch (e) {
    console.error("Failed to load referral info:", e);
  }
}

function copyReferralLink() {
  const input = document.getElementById("referral-link-input");
  navigator.clipboard.writeText(input.value).then(() => {
    showInfoModal('📋', 'Copied!', 'Referral link copied to clipboard. Share it with others!', 'success');
  });
}

// ---- Settings ----
async function loadSettings() {
  try {
    const user = await api("/auth/me");
    document.getElementById("daily-digest-toggle").checked = user.daily_digest_enabled;
  } catch (e) {
    console.error("Failed to load settings:", e);
  }
}

async function toggleDailyDigest(enabled) {
  try {
    await api("/auth/settings", {
      method: "PATCH",
      body: JSON.stringify({ daily_digest_enabled: enabled })
    });
    showInfoModal(
      enabled ? "✅" : "🔕",
      enabled ? "Daily Digest Enabled" : "Daily Digest Disabled",
      enabled 
        ? "You'll receive daily email reports with your chatbot performance."
        : "You won't receive daily digest emails anymore.",
      "success"
    );
  } catch (e) {
    // Revert toggle on error
    document.getElementById("daily-digest-toggle").checked = !enabled;
    showInfoModal("❌", "Failed to Update", e.message || "Could not update settings. Please try again.", "error");
  }
}

// ---- Helpers ----
function showConfirmModal(icon, title, message, confirmText, cancelText, isDanger) {
  return new Promise((resolve) => {
    const overlay = document.createElement("div");
    overlay.className = "modal";
    const btnStyle = isDanger
      ? 'background:linear-gradient(135deg,#ef4444,#dc2626);box-shadow:0 4px 14px rgba(239,68,68,0.35);'
      : 'background:linear-gradient(135deg,#667eea,#764ba2);box-shadow:0 4px 14px rgba(102,126,234,0.35);';
    const iconBg = isDanger
      ? 'background:linear-gradient(135deg,#fef2f2,#fee2e2);'
      : 'background:linear-gradient(135deg,#ebf0ff,#e0e7ff);';
    overlay.innerHTML = `
      <div class="modal-content" style="width:420px;text-align:center;padding:40px 36px;">
        <div style="width:64px;height:64px;margin:0 auto 20px;border-radius:50%;${iconBg}display:flex;align-items:center;justify-content:center;font-size:28px;">${icon}</div>
        <h2 style="font-size:20px;font-weight:700;margin-bottom:8px;">${title}</h2>
        <p style="color:#64748b;font-size:14px;line-height:1.6;margin-bottom:24px;">${message}</p>
        <div style="display:flex;gap:10px;justify-content:center;">
          <button id="confirm-modal-yes" class="btn-primary" style="width:auto;padding:12px 24px;font-size:14px;${btnStyle}">${confirmText || 'Confirm'}</button>
          <button id="confirm-modal-no" class="btn-secondary" style="padding:12px 24px;font-size:14px;">${cancelText || 'Cancel'}</button>
        </div>
      </div>
    `;
    document.body.appendChild(overlay);
    overlay.querySelector('#confirm-modal-yes').onclick = () => { overlay.remove(); resolve(true); };
    overlay.querySelector('#confirm-modal-no').onclick = () => { overlay.remove(); resolve(false); };
    overlay.addEventListener("click", (e) => { if (e.target === overlay) { overlay.remove(); resolve(false); } });
  });
}

// ---- Toast Notification System ----
function showToast(message, type = 'info', duration = 4000) {
  const styles = {
    success: { bg: 'linear-gradient(135deg,#10b981,#059669)', icon: '✓' },
    error: { bg: 'linear-gradient(135deg,#ef4444,#dc2626)', icon: '✕' },
    warning: { bg: 'linear-gradient(135deg,#f59e0b,#d97706)', icon: '⚠' },
    info: { bg: 'linear-gradient(135deg,#667eea,#764ba2)', icon: 'ℹ' }
  };
  const style = styles[type] || styles.info;
  
  // Create toast container if doesn't exist
  let container = document.getElementById('toast-container');
  if (!container) {
    container = document.createElement('div');
    container.id = 'toast-container';
    container.style.cssText = 'position:fixed;top:24px;right:24px;z-index:100000;display:flex;flex-direction:column;gap:12px;pointer-events:none;';
    document.body.appendChild(container);
  }
  
  const toast = document.createElement('div');
  toast.style.cssText = `
    background:${style.bg};color:#fff;padding:14px 20px;border-radius:12px;
    box-shadow:0 10px 40px rgba(0,0,0,0.2),0 4px 12px rgba(0,0,0,0.1);
    display:flex;align-items:center;gap:12px;font-size:14px;font-weight:500;
    transform:translateX(120%);transition:transform 0.4s cubic-bezier(0.34,1.56,0.64,1);
    pointer-events:auto;max-width:360px;backdrop-filter:blur(10px);
  `;
  toast.innerHTML = `
    <span style="width:28px;height:28px;background:rgba(255,255,255,0.2);border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:14px;font-weight:700;">${style.icon}</span>
    <span style="flex:1;line-height:1.4;">${message}</span>
    <button onclick="this.parentElement.remove()" style="background:none;border:none;color:rgba(255,255,255,0.7);cursor:pointer;font-size:18px;padding:0;margin-left:8px;">&times;</button>
  `;
  container.appendChild(toast);
  
  // Animate in
  requestAnimationFrame(() => {
    toast.style.transform = 'translateX(0)';
  });
  
  // Auto remove
  setTimeout(() => {
    toast.style.transform = 'translateX(120%)';
    setTimeout(() => toast.remove(), 400);
  }, duration);
}

function showInfoModal(icon, title, message, type = 'error') {
  const styles = {
    success: { bg: 'linear-gradient(135deg,#ecfdf5,#d1fae5)', btn: 'background:linear-gradient(135deg,#10b981,#059669);box-shadow:0 4px 14px rgba(16,185,129,0.35);' },
    error: { bg: 'linear-gradient(135deg,#fef2f2,#fee2e2)', btn: 'background:linear-gradient(135deg,#ef4444,#dc2626);box-shadow:0 4px 14px rgba(239,68,68,0.35);' },
    warning: { bg: 'linear-gradient(135deg,#fef3c7,#fde68a)', btn: 'background:linear-gradient(135deg,#f59e0b,#d97706);box-shadow:0 4px 14px rgba(245,158,11,0.35);' },
    info: { bg: 'linear-gradient(135deg,#eff6ff,#dbeafe)', btn: 'background:linear-gradient(135deg,#667eea,#764ba2);box-shadow:0 4px 14px rgba(102,126,234,0.35);' }
  };
  const style = styles[type] || styles.error;
  const overlay = document.createElement("div");
  overlay.className = "modal";
  overlay.innerHTML = `
    <div class="modal-content" style="width:400px;text-align:center;padding:40px 36px;">
      <div style="width:64px;height:64px;margin:0 auto 20px;border-radius:50%;${style.bg};display:flex;align-items:center;justify-content:center;font-size:28px;">${icon}</div>
      <h2 style="font-size:20px;font-weight:700;margin-bottom:8px;">${title}</h2>
      <p style="color:#64748b;font-size:14px;line-height:1.6;margin-bottom:24px;">${message}</p>
      <button onclick="this.closest('.modal').remove()" class="btn-primary" style="width:auto;padding:12px 24px;font-size:14px;${style.btn}">OK</button>
    </div>
  `;
  document.body.appendChild(overlay);
  overlay.addEventListener("click", (e) => { if (e.target === overlay) overlay.remove(); });
}

function showLimitModal(limit) {
  const overlay = document.createElement("div");
  overlay.className = "modal";
  overlay.innerHTML = `
    <div class="modal-content" style="width:420px;text-align:center;padding:40px 36px;">
      <div style="width:64px;height:64px;margin:0 auto 20px;border-radius:50%;background:linear-gradient(135deg,#fef3c7,#fde68a);display:flex;align-items:center;justify-content:center;font-size:28px;">⚠️</div>
      <h2 style="font-size:20px;font-weight:700;margin-bottom:8px;">Bot Limit Reached</h2>
      <p style="color:#64748b;font-size:14px;line-height:1.6;margin-bottom:24px;">
        You've reached the maximum of <strong style="color:#1e293b;">${limit} chatbot${limit > 1 ? 's' : ''}</strong> on your current plan.<br>Upgrade to unlock more bots and features.
      </p>
      <div style="display:flex;gap:10px;justify-content:center;">
        <button onclick="this.closest('.modal').remove();showSection('billing')" class="btn-primary" style="width:auto;padding:12px 24px;font-size:14px;">Upgrade Plan</button>
        <button onclick="this.closest('.modal').remove()" class="btn-secondary" style="padding:12px 24px;font-size:14px;">Maybe Later</button>
      </div>
    </div>
  `;
  document.body.appendChild(overlay);
  overlay.addEventListener("click", (e) => { if (e.target === overlay) overlay.remove(); });
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text || "";
  return div.innerHTML;
}

// ---- Custom Dropdown ----
function populateCustomDropdown(dropdownId, hiddenInputId, items, onSelect) {
  const dropdown = document.getElementById(dropdownId);
  if (!dropdown) return;
  const menu = dropdown.querySelector('.custom-dropdown-menu');
  const trigger = dropdown.querySelector('.custom-dropdown-trigger');
  const hiddenInput = document.getElementById(hiddenInputId);

  menu.innerHTML = items.map(b =>
    `<div class="custom-dropdown-item" data-value="${b.id}">${escapeHtml(b.name)}</div>`
  ).join('');

  // Reset state
  trigger.innerHTML = `<span class="dd-placeholder">Select a bot...</span><span class="dd-arrow"><svg viewBox="0 0 12 12"><path d="M6 8.5L1.5 4h9L6 8.5z"/></svg></span>`;
  if (hiddenInput) hiddenInput.value = '';

  menu.querySelectorAll('.custom-dropdown-item').forEach(item => {
    item.addEventListener('click', () => {
      const val = item.dataset.value;
      const label = item.textContent;
      trigger.innerHTML = `<span>${escapeHtml(label)}</span><span class="dd-arrow"><svg viewBox="0 0 12 12"><path d="M6 8.5L1.5 4h9L6 8.5z"/></svg></span>`;
      if (hiddenInput) hiddenInput.value = val;
      menu.querySelectorAll('.custom-dropdown-item').forEach(i => i.classList.remove('selected'));
      item.classList.add('selected');
      closeAllDropdowns();
      if (onSelect) onSelect();
    });
  });
}

function toggleDropdown(dropdownId) {
  const dropdown = document.getElementById(dropdownId);
  const trigger = dropdown.querySelector('.custom-dropdown-trigger');
  const menu = dropdown.querySelector('.custom-dropdown-menu');
  const isOpen = menu.classList.contains('open');
  closeAllDropdowns();
  if (!isOpen) {
    trigger.classList.add('open');
    menu.classList.add('open');
  }
}

function closeAllDropdowns() {
  document.querySelectorAll('.custom-dropdown-menu.open').forEach(m => m.classList.remove('open'));
  document.querySelectorAll('.custom-dropdown-trigger.open').forEach(t => t.classList.remove('open'));
}

document.addEventListener('click', (e) => {
  if (!e.target.closest('.custom-dropdown')) closeAllDropdowns();
});

// ---- Hash routing ----
window.addEventListener("hashchange", () => {
  const section = window.location.hash.replace("#", "") || "overview";
  if (token && document.getElementById(`section-${section}`)) {
    showSection(section, true);
  }
});

// ---- Live Chat ----
let agentWs = null;
let currentLiveChatConvId = null;
let livechatPollingInterval = null;
let livechatSectionPolling = null;

function startLiveChatPolling() {
  stopLiveChatPolling();
  livechatSectionPolling = setInterval(() => loadLiveChat(), 5000);
}

function stopLiveChatPolling() {
  if (livechatSectionPolling) {
    clearInterval(livechatSectionPolling);
    livechatSectionPolling = null;
  }
}

function connectAgentWebSocket() {
  if (agentWs && agentWs.readyState === WebSocket.OPEN) return;
  const wsProtocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  const wsUrl = `${wsProtocol}//${window.location.host}/api/livechat/ws/agent/${token}`;
  agentWs = new WebSocket(wsUrl);

  agentWs.onmessage = (event) => {
    const data = JSON.parse(event.data);
    if (data.type === "handoff_request") {
      updateLiveChatBadge();
      loadLiveChat();
      // Play notification sound or show browser notification
      if (Notification.permission === "granted") {
        new Notification("New handoff request", { body: `${data.visitor_name} needs assistance` });
      }
    } else if (data.type === "visitor_message") {
      if (data.conversation_id === currentLiveChatConvId) {
        appendLiveChatMessage(data.content, "user");
      }
      updateLiveChatBadge();
    }
  };

  agentWs.onclose = () => {
    setTimeout(connectAgentWebSocket, 3000);
  };
}

async function loadLiveChat() {
  try {
    const data = await api("/livechat/pending");
    const list = document.getElementById("livechat-list");
    const conversations = data.conversations || [];

    updateLiveChatBadge(conversations.length);

    if (conversations.length === 0) {
      list.innerHTML = '<div class="livechat-empty">No pending conversations</div>';
      return;
    }

    list.innerHTML = conversations.map(c => `
      <div class="livechat-item ${c.id === currentLiveChatConvId ? 'active' : ''}" onclick="openLiveChat('${c.id}')">
        <div class="livechat-item-header">
          <span class="livechat-item-name">${escapeHtml(c.visitor_name)}</span>
          <span class="livechat-item-status ${c.status}">${c.status === 'waiting' ? '⏳ Waiting' : '🟢 Active'}</span>
        </div>
        <div class="livechat-item-preview">${escapeHtml(c.last_message || 'No messages')}</div>
        <div class="livechat-item-time">${timeAgo(c.updated_at)} ${c.visitor_online ? '• 🟢 Online' : ''}</div>
      </div>
    `).join("");
  } catch (e) {
    console.error("Failed to load live chat:", e);
  }
}

function updateLiveChatBadge(count) {
  const badge = document.getElementById("livechat-badge");
  if (count === undefined) {
    api("/livechat/pending").then(d => {
      const c = (d.conversations || []).length;
      badge.textContent = c;
      badge.style.display = c > 0 ? "inline" : "none";
    }).catch(() => {});
    return;
  }
  badge.textContent = count;
  badge.style.display = count > 0 ? "inline" : "none";
}

async function openLiveChat(conversationId) {
  currentLiveChatConvId = conversationId;
  document.getElementById("livechat-chat").style.display = "flex";
  document.querySelector(".livechat-placeholder").style.display = "none";

  // Highlight active item
  document.querySelectorAll(".livechat-item").forEach(el => el.classList.remove("active"));
  event.currentTarget?.classList.add("active");

  try {
    const data = await api(`/livechat/conversation/${conversationId}`);
    document.getElementById("livechat-visitor-name").textContent = data.visitor_name;
    document.getElementById("livechat-visitor-status").textContent = data.status === "agent" ? "Connected" : "Waiting";
    document.getElementById("livechat-visitor-status").className = "livechat-status" + (data.status === "agent" ? " online" : "");

    const messagesEl = document.getElementById("livechat-messages");
    messagesEl.innerHTML = data.messages.map(m => `
      <div class="livechat-msg ${m.role}">${escapeHtml(m.content)}</div>
    `).join("");
    messagesEl.scrollTop = messagesEl.scrollHeight;
  } catch (e) {
    console.error("Failed to load conversation:", e);
  }
}

function sendAgentMessage() {
  const input = document.getElementById("livechat-input");
  const content = input.value.trim();
  if (!content || !currentLiveChatConvId) return;

  input.value = "";
  appendLiveChatMessage(content, "agent");

  if (agentWs && agentWs.readyState === WebSocket.OPEN) {
    agentWs.send(JSON.stringify({
      type: "agent_message",
      conversation_id: currentLiveChatConvId,
      content: content,
    }));
  } else {
    // REST fallback if WebSocket not connected
    api(`/livechat/send/${currentLiveChatConvId}`, {
      method: "POST",
      body: JSON.stringify({ content }),
    }).catch(e => console.error("Failed to send agent message:", e));
  }
}

function appendLiveChatMessage(content, role) {
  const messagesEl = document.getElementById("livechat-messages");
  const div = document.createElement("div");
  div.className = `livechat-msg ${role}`;
  div.textContent = content;
  messagesEl.appendChild(div);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

async function resolveConversation() {
  if (!currentLiveChatConvId) return;
  try {
    await api(`/livechat/resolve/${currentLiveChatConvId}`, { method: "POST" });
    currentLiveChatConvId = null;
    document.getElementById("livechat-chat").style.display = "none";
    document.querySelector(".livechat-placeholder").style.display = "block";
    loadLiveChat();
  } catch (e) {
    console.error("Failed to resolve:", e);
  }
}

function timeAgo(isoDate) {
  const diff = (Date.now() - new Date(isoDate).getTime()) / 1000;
  if (diff < 60) return "Just now";
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return `${Math.floor(diff / 86400)}d ago`;
}

// ---- Init ----
if (token) {
  showDashboard();
  connectAgentWebSocket();
  // Request notification permission
  if (Notification.permission === "default") {
    Notification.requestPermission();
  }
  // Poll for live chat updates every 10 seconds
  livechatPollingInterval = setInterval(() => updateLiveChatBadge(), 10000);
  const initSection = window.location.hash.replace("#", "") || "overview";
  if (document.getElementById(`section-${initSection}`)) {
    showSection(initSection, true);
  }
}

// ==================== WHATSAPP CAMPAIGNS ====================

async function loadBroadcasts() {
  const sel = document.getElementById("bc-bot");
  try {
    const bots = await api("/bots/");
    if (!bots.length) { sel.innerHTML = '<option value="">No bots yet — create one first</option>'; return; }
    sel.innerHTML = bots.map(b => `<option value="${b.id}">${escapeHtml(b.name || "Untitled bot")}</option>`).join("");
    const recips = document.getElementById("bc-recipients");
    if (recips && !recips._wired) { recips.addEventListener("input", updateBroadcastCount); recips._wired = true; }
    const contacts = document.getElementById("bc-saved-contacts");
    if (contacts && !contacts._wired) {
      contacts.addEventListener("change", updateSavedContactCount);
      contacts._wired = true;
    }
    await loadBroadcastQuota();
    await loadBroadcastHistory();
  } catch (e) { console.error("loadBroadcasts:", e); }
}

function currentBroadcastBotId() {
  return document.getElementById("bc-bot").value;
}

async function loadBroadcastQuota() {
  const botId = currentBroadcastBotId();
  if (!botId) return;
  try {
    const q = await api(`/whatsapp/${botId}/broadcast/quota`);
    const remaining = q.remaining ?? 0;
    document.getElementById("bc-quota").innerHTML =
      `Broadcast quota this cycle: <strong>${q.broadcast_used} / ${q.broadcast_limit}</strong> used · <strong>${remaining}</strong> remaining`;
    const warn = document.getElementById("bc-not-connected");
    const sendBtn = document.getElementById("bc-send");
    if (!q.whatsapp_connected) {
      warn.style.display = "block";
      sendBtn.disabled = true; sendBtn.style.opacity = "0.5"; sendBtn.style.cursor = "not-allowed";
    } else {
      warn.style.display = "none";
      sendBtn.disabled = false; sendBtn.style.opacity = "1"; sendBtn.style.cursor = "pointer";
    }
  } catch (e) { console.error("loadBroadcastQuota:", e); }
}

function switchBroadcastTab(tab) {
  document.querySelectorAll("#section-broadcasts .admin-tab").forEach(t =>
    t.classList.toggle("active", t.dataset.tab === tab));
  document.getElementById("broadcast-tab-compose").style.display = tab === "compose" ? "block" : "none";
  document.getElementById("broadcast-tab-contacts").style.display = tab === "contacts" ? "block" : "none";
  document.getElementById("broadcast-tab-optouts").style.display = tab === "optouts" ? "block" : "none";
  if (tab === "contacts") { loadContacts(); wireCsvDropZone(); }
  if (tab === "optouts") loadOptOuts();
}

function switchRecipientSource() {
  const saved = document.getElementById("bc-recipient-source").value === "saved";
  document.getElementById("bc-paste-source").style.display = saved ? "none" : "block";
  document.getElementById("bc-saved-source").style.display = saved ? "block" : "none";
  if (saved) loadBroadcastContacts();
  updateBroadcastCount();
}

function parseBroadcastRecipients() {
  const raw = document.getElementById("bc-recipients").value || "";
  const recipients = [];
  for (const line of raw.split("\n")) {
    const parts = line.split(",").map(s => s.trim());
    if (!parts.length || !parts[0]) continue;
    const [phone, ...params] = parts;
    recipients.push({ phone, params: params.filter(p => p !== "") });
  }
  return recipients;
}

function updateBroadcastCount() {
  const n = document.getElementById("bc-recipient-source").value === "saved"
    ? document.querySelectorAll("#bc-saved-contacts .bc-contact-check:checked:not(:disabled)").length
    : parseBroadcastRecipients().length;
  document.getElementById("bc-count").textContent = n ? `${n} recipient${n === 1 ? "" : "s"}` : "";
}

function updateSavedContactCount() {
  const n = document.querySelectorAll("#bc-saved-contacts .bc-contact-check:checked:not(:disabled)").length;
  const count = document.getElementById("bc-saved-count");
  if (count) count.textContent = `${n} opted-in contact${n === 1 ? "" : "s"} selected`;
  updateBroadcastCount();
}

async function loadContacts() {
  const botId = currentBroadcastBotId();
  const list = document.getElementById("bc-contacts-list");
  if (!botId || !list) return;
  list.innerHTML = '<p style="color:#64748b;font-size:13px">Loading contacts…</p>';
  try {
    const data = await api(`/whatsapp/${botId}/contacts`);
    if (!data.contacts?.length) {
      list.innerHTML = '<p style="color:#64748b;font-size:13px">No saved contacts yet. Import a CSV above.</p>';
      return;
    }
    list.innerHTML = `
      <div style="font-size:13px;color:#64748b;margin-bottom:10px">${data.total} saved contacts</div>
      <div style="overflow-x:auto"><table class="data-table" style="width:100%">
        <thead><tr><th>Name</th><th>Phone</th><th>Consent</th><th>Source</th><th>Recorded</th><th></th></tr></thead>
        <tbody>${data.contacts.map(c => `
          <tr>
            <td>${escapeHtml(c.name || "—")}</td>
            <td style="font-family:monospace">${escapeHtml(c.phone)}</td>
            <td><span class="status-badge ${c.opted_in ? "status-active" : "status-cancelled"}">${c.opted_in ? "Opted in" : "Not eligible"}</span></td>
            <td>${escapeHtml(c.consent_source || "—")}</td>
            <td>${c.consented_at ? escapeHtml(new Date(c.consented_at).toLocaleDateString()) : "—"}</td>
            <td><button type="button" class="btn-secondary" style="padding:5px 10px;font-size:12px" onclick="deleteContact('${encodeURIComponent(c.id)}')">Delete</button></td>
          </tr>`).join("")}</tbody>
      </table></div>`;
  } catch (e) {
    list.innerHTML = warnBox(e.message || "Could not load contacts.");
  }
}

async function loadBroadcastContacts() {
  const botId = currentBroadcastBotId();
  const list = document.getElementById("bc-saved-contacts");
  if (!botId || !list) return;
  list.innerHTML = '<p style="color:#64748b;font-size:13px">Loading contacts…</p>';
  try {
    const data = await api(`/whatsapp/${botId}/contacts`);
    if (!data.contacts?.length) {
      list.innerHTML = '<p style="color:#64748b;font-size:13px">No contacts yet. Import a CSV in the Contacts tab.</p>';
      updateSavedContactCount();
      return;
    }
    list.innerHTML = data.contacts.map(c => `
      <label style="display:flex;align-items:center;gap:9px;padding:8px;border-bottom:1px solid #f1f5f9;font-size:13px;${c.opted_in ? "cursor:pointer" : "opacity:.55"}">
        <input class="bc-contact-check" type="checkbox" value="${escapeHtml(c.id)}" ${c.opted_in ? "" : "disabled"} />
        <span><strong>${escapeHtml(c.name || c.phone)}</strong>${c.name ? ` <span style="color:#64748b">${escapeHtml(c.phone)}</span>` : ""}</span>
        ${c.opted_in ? '<span style="margin-left:auto;color:#15803d;font-size:11px">Opted in</span>' : '<span style="margin-left:auto;color:#b45309;font-size:11px">Not eligible</span>'}
      </label>`).join("");
    updateSavedContactCount();
  } catch (e) {
    list.innerHTML = warnBox(e.message || "Could not load contacts.");
  }
}

function updateCsvFileName() {
  const input = document.getElementById("bc-csv-file");
  const label = document.getElementById("bc-csv-drop");
  const nameEl = document.getElementById("bc-csv-filename");
  const file = input.files?.[0];
  if (file) {
    nameEl.textContent = file.name;
    label.classList.add("has-file");
  } else {
    nameEl.textContent = "Choose a CSV file";
    label.classList.remove("has-file");
  }
}

function wireCsvDropZone() {
  const label = document.getElementById("bc-csv-drop");
  const input = document.getElementById("bc-csv-file");
  if (!label || label._wired) return;
  label._wired = true;
  ["dragenter", "dragover"].forEach(evt =>
    label.addEventListener(evt, (e) => { e.preventDefault(); label.classList.add("dragover"); }));
  ["dragleave", "drop"].forEach(evt =>
    label.addEventListener(evt, (e) => { e.preventDefault(); label.classList.remove("dragover"); }));
  label.addEventListener("drop", (e) => {
    const file = e.dataTransfer?.files?.[0];
    if (file) {
      input.files = e.dataTransfer.files;
      updateCsvFileName();
    }
  });
}

async function importContactsCsv() {
  const botId = currentBroadcastBotId();
  const file = document.getElementById("bc-csv-file").files?.[0];
  const result = document.getElementById("bc-import-result");
  if (!botId) { result.textContent = "Select a bot first."; return; }
  if (!file) { result.textContent = "Choose a CSV file first."; return; }
  if (file.size > 2_000_000) { result.textContent = "CSV must be 2 MB or smaller."; return; }
  result.textContent = "Importing…";
  try {
    const csvText = await file.text();
    const r = await api(`/whatsapp/${botId}/contacts/import`, {
      method: "POST",
      body: JSON.stringify({ csv_text: csvText }),
    });
    result.textContent = `Added ${r.added}, updated ${r.updated}, invalid ${r.invalid}, duplicates ${r.duplicates}, missing consent evidence ${r.consent_missing}.`;
    document.getElementById("bc-csv-file").value = "";
    updateCsvFileName();
    loadContacts();
    if (document.getElementById("bc-recipient-source").value === "saved") loadBroadcastContacts();
  } catch (e) {
    result.textContent = e.message || "CSV import failed.";
  }
}

function downloadContactsCsvTemplate() {
  const csv = "phone,name,opted_in,consent_source,var1,var2\n919895243772,Alex,true,Website signup form,Alex,5000\n918123456789,Priya,false,,Priya,3500\n";
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const a = document.createElement("a");
  a.href = url; a.download = "whatsapp-contacts-template.csv";
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function deleteContact(contactIdEnc) {
  const botId = currentBroadcastBotId();
  if (!botId) return;
  try {
    await api(`/whatsapp/${botId}/contacts/${decodeURIComponent(contactIdEnc)}`, { method: "DELETE" });
    loadContacts();
    if (document.getElementById("bc-recipient-source").value === "saved") loadBroadcastContacts();
  } catch (e) { alert(e.message || "Could not delete contact."); }
}

async function sendBroadcast() {
  const botId = currentBroadcastBotId();
  if (!botId) return;
  const template = document.getElementById("bc-template").value.trim();
  const language = document.getElementById("bc-language").value.trim() || "en";
  const source = document.getElementById("bc-recipient-source").value;
  const recipients = source === "paste" ? parseBroadcastRecipients() : [];
  const contactIds = source === "saved"
    ? [...document.querySelectorAll("#bc-saved-contacts .bc-contact-check:checked:not(:disabled)")].map(el => el.value)
    : [];
  const consent = document.getElementById("bc-consent").checked;
  const scheduleRaw = (document.getElementById("bc-schedule")?.value || "").trim();
  const result = document.getElementById("bc-result");

  if (!template) { result.innerHTML = warnBox("Enter your approved template name."); return; }
  if (!recipients.length && !contactIds.length) { result.innerHTML = warnBox("Add or select at least one recipient."); return; }
  if (!consent) { result.innerHTML = warnBox("Please confirm recipients have opted in before sending."); return; }

  let scheduledAt = null;
  if (scheduleRaw) {
    const dt = new Date(scheduleRaw);
    if (Number.isNaN(dt.getTime()) || dt.getTime() <= Date.now()) {
      result.innerHTML = warnBox("Scheduled date & time must be in the future.");
      return;
    }
    scheduledAt = dt.toISOString();
  }

  const btn = document.getElementById("bc-send");
  btn.disabled = true; const label = btn.textContent; btn.textContent = scheduledAt ? "Scheduling…" : "Sending…";
  try {
    const r = await api(`/whatsapp/${botId}/broadcast`, {
      method: "POST",
      body: JSON.stringify({ template_name: template, language, recipients, contact_ids: contactIds, scheduled_at: scheduledAt }),
    });
    if (r.status === "scheduled") {
      const when = r.scheduled_at ? new Date(r.scheduled_at).toLocaleString() : scheduleRaw;
      result.innerHTML = `
        <div class="card" style="border-left:4px solid #0ea5e9">
          <strong>Campaign scheduled for ${escapeHtml(when)}.</strong>
          <div style="margin-top:8px;font-size:14px;color:#334155">
            Recipients: <strong>${r.valid_recipients}</strong> ·
            Skipped (opted out): <strong>${(r.skipped_opted_out || []).length}</strong> ·
            Skipped (no consent record): <strong>${(r.skipped_not_opted_in || []).length}</strong> ·
            Invalid: <strong>${(r.invalid_numbers || []).length}</strong>
          </div>
        </div>`;
      if (document.getElementById("bc-schedule")) document.getElementById("bc-schedule").value = "";
      loadBroadcastQuota();
      loadBroadcastHistory();
      return;
    }
    // Campaign is queued and sent in the background — poll for progress.
    result.innerHTML = `
      <div class="card" style="border-left:4px solid #6366f1">
        <strong>Campaign queued.</strong>
        <div style="margin-top:8px;font-size:14px;color:#334155">
          Recipients: <strong>${r.valid_recipients}</strong> ·
          Skipped (opted out): <strong>${(r.skipped_opted_out || []).length}</strong> ·
          Skipped (no consent record): <strong>${(r.skipped_not_opted_in || []).length}</strong> ·
          Invalid: <strong>${(r.invalid_numbers || []).length}</strong>
        </div>
        <div id="bc-progress" style="margin-top:8px;font-size:13px;color:#64748b">Sending… <span id="bc-progress-val"></span></div>
      </div>`;
    pollBroadcastStatus(botId, r.broadcast_id);
    loadBroadcastQuota();
    loadBroadcastHistory();
  } catch (e) {
    result.innerHTML = warnBox(e.message || "Send failed.");
  } finally {
    btn.disabled = false; btn.textContent = label;
  }
}

async function loadBroadcastHistory() {
  const botId = currentBroadcastBotId();
  const box = document.getElementById("bc-history");
  if (!botId || !box) return;
  try {
    const data = await api(`/whatsapp/${botId}/broadcasts`);
    const items = data.broadcasts || [];
    if (!items.length) {
      box.innerHTML = '<p style="color:#64748b;font-size:13px">No campaigns yet.</p>';
      return;
    }
    box.innerHTML = items.map(b => {
      const when = b.scheduled_at
        ? `Scheduled: ${new Date(b.scheduled_at).toLocaleString()}`
        : (b.created_at ? new Date(b.created_at).toLocaleString() : "");
      const cancelBtn = b.status === "scheduled"
        ? `<button type="button" class="btn-secondary" style="padding:4px 10px;font-size:12px" onclick="cancelScheduledBroadcast('${encodeURIComponent(b.id)}')">Cancel</button>`
        : "";
      return `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;padding:10px 12px;border:1px solid #e2e8f0;border-radius:8px;margin-bottom:8px;font-size:13px">
          <div>
            <strong>${escapeHtml(b.template)}</strong>
            <span style="margin-left:8px;padding:2px 8px;border-radius:999px;background:#f1f5f9;color:#334155;font-size:11px;text-transform:uppercase">${escapeHtml(b.status)}</span>
            <div style="color:#64748b;font-size:12px;margin-top:4px">Total: ${b.total} · Sent: ${b.sent} · Failed: ${b.failed}${when ? ` · ${escapeHtml(when)}` : ""}</div>
          </div>
          ${cancelBtn}
        </div>`;
    }).join("");
  } catch (e) {
    box.innerHTML = warnBox(e.message || "Could not load campaigns.");
  }
}

async function cancelScheduledBroadcast(broadcastIdEnc) {
  const botId = currentBroadcastBotId();
  if (!botId) return;
  try {
    await api(`/whatsapp/${botId}/broadcast/${decodeURIComponent(broadcastIdEnc)}/cancel`, { method: "POST" });
    loadBroadcastQuota();
    loadBroadcastHistory();
  } catch (e) {
    alert(e.message || "Could not cancel scheduled campaign.");
  }
}

async function pollBroadcastStatus(botId, broadcastId, attempts = 0) {
  if (!broadcastId || attempts > 600) return; // ~5 min cap at 500ms
  try {
    const s = await api(`/whatsapp/${botId}/broadcast/${broadcastId}/status`);
    const done = s.status === "completed" || s.status === "failed";
    const progressEl = document.getElementById("bc-progress");
    if (progressEl) {
      if (done) {
        progressEl.parentElement.style.borderLeftColor = "#10b981";
        progressEl.innerHTML = `<strong style="color:#334155">Done.</strong> Sent: <strong>${s.sent}</strong> · Failed: <strong>${s.failed}</strong> · Skipped (opted out): <strong>${s.skipped_opted_out}</strong> · Skipped (no consent record): <strong>${s.skipped_not_opted_in}</strong> · Invalid: <strong>${s.invalid_count}</strong>`
          + (s.failed ? `<div style="margin-top:6px;font-size:12px;color:#dc2626">${(s.failures || []).slice(0,5).map(f => `${escapeHtml(f.phone)}: ${escapeHtml(String(f.error || "")).slice(0,80)}`).join("<br>")}</div>` : "");
        loadBroadcastQuota();
        return;
      } else {
        document.getElementById("bc-progress-val").textContent = `${s.sent} sent so far…`;
      }
    }
    setTimeout(() => pollBroadcastStatus(botId, broadcastId, attempts + 1), 500);
  } catch (e) {
    // stop polling on error
  }
}

function warnBox(msg) {
  return `<div style="padding:12px 14px;background:#fef3c7;color:#92400e;border-radius:8px;font-size:13px">${escapeHtml(msg)}</div>`;
}

async function loadOptOuts() {
  const botId = currentBroadcastBotId();
  if (!botId) return;
  const list = document.getElementById("bc-optout-list");
  try {
    const data = await api(`/whatsapp/${botId}/opt-outs`);
    if (!data.opt_outs || !data.opt_outs.length) {
      list.innerHTML = '<p style="color:#64748b;font-size:13px">No opt-outs yet.</p>';
      return;
    }
    list.innerHTML = data.opt_outs.map(o => `
      <div style="display:flex;justify-content:space-between;align-items:center;padding:10px 12px;border:1px solid #e2e8f0;border-radius:8px;margin-bottom:8px">
        <div><strong style="font-family:monospace">${escapeHtml(o.phone)}</strong> <span style="color:#94a3b8;font-size:12px">(${escapeHtml(o.reason || "")})</span></div>
        <button class="btn-secondary" style="padding:4px 12px;font-size:12px" onclick="removeOptOut('${encodeURIComponent(o.phone)}')">Remove</button>
      </div>`).join("");
  } catch (e) { console.error("loadOptOuts:", e); }
}

async function addOptOut() {
  const botId = currentBroadcastBotId();
  const phone = document.getElementById("bc-optout-phone").value.trim();
  if (!botId || !phone) return;
  try {
    await api(`/whatsapp/${botId}/opt-outs`, { method: "POST", body: JSON.stringify({ phone }) });
    document.getElementById("bc-optout-phone").value = "";
    loadOptOuts();
  } catch (e) { alert(e.message || "Failed to add opt-out"); }
}

async function removeOptOut(phoneEnc) {
  const botId = currentBroadcastBotId();
  const phone = decodeURIComponent(phoneEnc);
  if (!botId) return;
  try {
    await api(`/whatsapp/${botId}/opt-outs/${encodeURIComponent(phone)}`, { method: "DELETE" });
    loadOptOuts();
  } catch (e) { alert(e.message || "Failed to remove opt-out"); }
}

// ==================== LEADS ====================

async function loadLeads() {
  const statusFilter = document.getElementById('leads-filter-status')?.value || '';
  let url = `/leads?offset=0&limit=100`;
  if (statusFilter) url += `&status=${statusFilter}`;
  try {
    const data = await api(url);
    const leads = data.leads || [];
    renderLeadsStats(leads);
    renderLeadsTable(leads);
  } catch (e) {
    console.error('Load leads error:', e);
  }
}

function renderLeadsStats(leads) {
  const stats = { new: 0, contacted: 0, qualified: 0, converted: 0 };
  leads.forEach(l => { if (stats[l.status] !== undefined) stats[l.status]++; });
  const el = document.getElementById('leads-stats');
  el.innerHTML = `
    <div class="card" style="padding:16px;text-align:center;">
      <div style="font-size:24px;font-weight:700;color:#3b82f6;">${leads.length}</div>
      <div style="font-size:12px;color:#64748b;">Total Leads</div>
    </div>
    <div class="card" style="padding:16px;text-align:center;">
      <div style="font-size:24px;font-weight:700;color:#10b981;">${stats.new}</div>
      <div style="font-size:12px;color:#64748b;">New</div>
    </div>
    <div class="card" style="padding:16px;text-align:center;">
      <div style="font-size:24px;font-weight:700;color:#f59e0b;">${stats.contacted}</div>
      <div style="font-size:12px;color:#64748b;">Contacted</div>
    </div>
    <div class="card" style="padding:16px;text-align:center;">
      <div style="font-size:24px;font-weight:700;color:#8b5cf6;">${stats.converted}</div>
      <div style="font-size:12px;color:#64748b;">Converted</div>
    </div>
  `;
}

function renderLeadsTable(leads) {
  const tbody = document.getElementById('leads-tbody');
  const empty = document.getElementById('leads-empty');
  if (!leads.length) {
    tbody.innerHTML = '';
    empty.style.display = 'block';
    return;
  }
  empty.style.display = 'none';
  const statusColors = { new: '#3b82f6', contacted: '#f59e0b', qualified: '#10b981', converted: '#8b5cf6' };
  tbody.innerHTML = leads.map(l => `
    <tr style="border-bottom:1px solid #f1f5f9;">
      <td style="padding:12px 8px;font-weight:500;">${l.name || '-'}</td>
      <td style="padding:12px 8px;"><a href="mailto:${l.email || ''}" style="color:#3b82f6;">${l.email || '-'}</a></td>
      <td style="padding:12px 8px;">${l.phone || '-'}</td>
      <td style="padding:12px 8px;"><span style="font-size:12px;background:#f1f5f9;padding:2px 8px;border-radius:4px;">${l.source || 'widget'}</span></td>
      <td style="padding:12px 8px;">
        <select onchange="updateLeadStatus('${l.id}', this.value)" style="padding:4px 8px;border:1px solid #e2e8f0;border-radius:4px;font-size:12px;color:${statusColors[l.status] || '#64748b'};">
          <option value="new" ${l.status === 'new' ? 'selected' : ''}>New</option>
          <option value="contacted" ${l.status === 'contacted' ? 'selected' : ''}>Contacted</option>
          <option value="qualified" ${l.status === 'qualified' ? 'selected' : ''}>Qualified</option>
          <option value="converted" ${l.status === 'converted' ? 'selected' : ''}>Converted</option>
        </select>
      </td>
      <td style="padding:12px 8px;font-size:12px;color:#64748b;">${new Date(l.created_at).toLocaleDateString()}</td>
      <td style="padding:12px 8px;">
        <button onclick="deleteLead('${l.id}')" style="background:none;border:none;cursor:pointer;color:#ef4444;font-size:14px;" title="Delete">🗑️</button>
      </td>
    </tr>
  `).join('');
}

async function updateLeadStatus(leadId, status) {
  try {
    await api(`/leads/${leadId}`, {
      method: 'PATCH',
      body: JSON.stringify({ status })
    });
    loadLeads();
  } catch (e) {
    console.error('Update lead error:', e);
  }
}

async function deleteLead(leadId) {
  if (!confirm('Delete this lead?')) return;
  try {
    await api(`/leads/${leadId}`, { method: 'DELETE' });
    loadLeads();
  } catch (e) {
    console.error('Delete lead error:', e);
  }
}

function exportLeads() {
  window.open(`${API}/leads/export?token=${token}`, '_blank');
}
