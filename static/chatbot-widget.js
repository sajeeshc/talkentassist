(function () {
  "use strict";

  const CONFIG = window.CHATBOT_CONFIG || {};
  const BOT_ID = CONFIG.botId;
  const API_URL = CONFIG.apiUrl || window.location.origin;

  if (!BOT_ID) {
    console.error("Talkent Assist Widget: Missing botId in CHATBOT_CONFIG");
    return;
  }

  let sessionId = sessionStorage.getItem("cb_session") || null;
  let chatMode = "bot"; // bot, waiting, agent
  let visitorWs = null;
  let resolvedMessageShown = false;
  let widgetConfig = {
    primary_color: "#6366f1",
    title: "Chat with us",
    subtitle: "We typically reply within minutes",
    position: "bottom-right",
    welcome_message: "Hi! How can I help you today!",
  };

  // Fetch widget config from server
  fetch(`${API_URL}/widget/${BOT_ID}`)
    .then((r) => r.json())
    .then((data) => {
      if (data.widget_config) {
        widgetConfig = { ...widgetConfig, ...data.widget_config };
      }
      injectStyles();
      createWidget();
    })
    .catch(() => {
      injectStyles();
      createWidget();
    });

  function injectStyles() {
    const style = document.createElement("style");
    style.textContent = `
      #cb-widget-container { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; }
      #cb-widget-container *, #cb-widget-container *::before, #cb-widget-container *::after { box-sizing: border-box; }
      #cb-widget-btn {
        position: fixed; ${widgetConfig.position === "bottom-left" ? "left: 20px" : "right: 20px"}; bottom: 20px;
        width: 60px; height: 60px; border-radius: 50%; background: linear-gradient(135deg, #667eea, #764ba2);
        border: none; cursor: pointer; box-shadow: 0 4px 20px rgba(102,126,234,0.4);
        display: flex; align-items: center; justify-content: center; z-index: 99998;
        transition: transform 0.2s, box-shadow 0.2s;
      }
      #cb-widget-btn:hover { transform: scale(1.08); box-shadow: 0 6px 24px rgba(102,126,234,0.5); }
      #cb-widget-btn svg { width: 28px; height: 28px; fill: white; }
      #cb-chat-window {
        position: fixed; ${widgetConfig.position === "bottom-left" ? "left: 20px" : "right: 20px"}; bottom: 90px;
        width: 380px; height: 540px; border-radius: 12px; overflow: hidden;
        box-shadow: 0 12px 48px rgba(0,0,0,0.15); z-index: 99999;
        display: none; flex-direction: column; background: #fff;
      }
      #cb-chat-window.open { display: flex; }
      #cb-header {
        background: linear-gradient(135deg, #667eea, #764ba2); color: #fff; padding: 16px 18px;
        display: flex; align-items: center; gap: 12px;
        box-shadow: 0 2px 12px rgba(102,126,234,0.3);
      }
      #cb-header-avatar {
        width: 40px; height: 40px; border-radius: 50%;
        background: rgba(255,255,255,0.2); backdrop-filter: blur(4px);
        display: flex; align-items: center; justify-content: center;
        flex-shrink: 0;
      }
      #cb-header-avatar svg { width: 20px; height: 20px; fill: white; }
      #cb-header-info { flex: 1; }
      #cb-header-info h3 { font-size: 15px; font-weight: 700; color: #fff; }
      #cb-header-info p { font-size: 12px; color: rgba(255,255,255,0.85); margin-top: 1px; display: flex; align-items: center; gap: 4px; }
      #cb-header-info p::before { content: ''; display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: #7cfc00; }
      #cb-close { background: none; border: none; color: rgba(255,255,255,0.85); font-size: 24px; cursor: pointer; padding: 4px 8px; border-radius: 50%; transition: background 0.15s; }
      #cb-close:hover { background: rgba(255,255,255,0.15); }
      #cb-messages {
        flex: 1; overflow-y: auto; padding: 20px 16px; display: flex; flex-direction: column; gap: 12px;
        background: linear-gradient(180deg, #e8f4fd 0%, #f7f9fc 40%, #ffffff 100%);
      }
      #cb-messages::-webkit-scrollbar { width: 5px; }
      #cb-messages::-webkit-scrollbar-track { background: transparent; }
      #cb-messages::-webkit-scrollbar-thumb { background: rgba(0,0,0,0.15); border-radius: 10px; }
      .cb-msg-row { display: flex; align-items: flex-end; gap: 8px; margin-bottom: 4px; }
      .cb-msg-row.user { flex-direction: row-reverse; }
      .cb-msg-row.bot .cb-avatar {
        width: 30px; height: 30px; border-radius: 50%;
        background: linear-gradient(135deg, #667eea, #764ba2);
        display: flex; align-items: center; justify-content: center; flex-shrink: 0;
        box-shadow: 0 2px 8px rgba(102,126,234,0.3);
      }
      .cb-msg-row.bot .cb-avatar svg { width: 14px; height: 14px; fill: white; }
      .cb-msg-row.bot.hide-avatar .cb-avatar { visibility: hidden; }
      .cb-msg { max-width: 80%; padding: 14px 18px; font-size: 14px; line-height: 1.7; word-wrap: break-word; animation: cb-fadeIn 0.3s ease; letter-spacing: 0.01em; }
      @keyframes cb-fadeIn { from { opacity: 0; transform: translateY(8px); } to { opacity: 1; transform: translateY(0); } }
      .cb-msg.user {
        background: linear-gradient(135deg, #0084ff, #00a3ff); color: white;
        border-radius: 20px 20px 4px 20px;
        box-shadow: 0 3px 12px rgba(0,132,255,0.25);
        padding: 12px 18px;
      }
      .cb-msg.bot {
        background: #f8f9fa; color: #1a1a2e;
        border-radius: 20px 20px 20px 4px;
        box-shadow: 0 2px 10px rgba(0,0,0,0.06);
        border: 1px solid rgba(0,0,0,0.04);
        padding: 16px 20px;
      }
      .cb-msg.bot p { margin-top: 0; margin-bottom: 8px; padding: 0; }
      .cb-msg.bot p:last-child { margin-bottom: 0; }
      .cb-msg.bot strong { font-weight: 600; color: #111; }
      .cb-msg.bot em { font-style: italic; }
      .cb-msg.bot .cb-h { font-weight: 700; font-size: 14px; color: #0f172a; margin: 10px 0 6px; letter-spacing: -0.01em; }
      .cb-msg.bot .cb-h:first-child { margin-top: 0; }
      .cb-msg.bot ul, .cb-msg.bot ol { margin: 6px 0; padding: 0 0 0 22px; }
      .cb-msg.bot li ul, .cb-msg.bot li ol { margin: 4px 0 2px; }
      .cb-msg.bot ul { list-style: disc; }
      .cb-msg.bot ol { list-style: decimal; }
      .cb-msg.bot li { margin: 4px 0; padding-left: 3px; line-height: 1.55; }
      .cb-msg.bot li::marker { color: #667eea; font-weight: 600; }
      .cb-msg.bot a { color: #2563eb; text-decoration: none; font-weight: 500; border-bottom: 1px solid rgba(37,99,235,0.35); }
      .cb-msg.bot a:hover { border-bottom-color: #2563eb; }
      .cb-msg.bot .cb-inline-code {
        font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
        font-size: 12.5px; background: rgba(102,126,234,0.12); color: #4338ca;
        padding: 2px 6px; border-radius: 5px;
      }
      .cb-msg.bot .cb-code {
        margin: 8px 0; padding: 12px 14px; background: #1e293b; color: #e2e8f0;
        border-radius: 10px; overflow-x: auto; font-size: 12.5px; line-height: 1.5;
      }
      .cb-msg.bot .cb-code code {
        font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
        white-space: pre; background: none; color: inherit; padding: 0;
      }
      .cb-msg.bot br { display: block; content: ""; margin: 4px 0; }
      .cb-msg-group { margin-bottom: 8px; }
      .cb-time {
        font-size: 11px; color: #65676b; padding: 4px 12px 2px;
        text-align: center;
      }
      .cb-typing-row { display: flex; align-items: flex-end; gap: 8px; }
      .cb-typing-row .cb-avatar {
        width: 30px; height: 30px; border-radius: 50%;
        background: linear-gradient(135deg, #667eea, #764ba2);
        display: flex; align-items: center; justify-content: center; flex-shrink: 0;
        box-shadow: 0 2px 8px rgba(102,126,234,0.3);
      }
      .cb-typing-row .cb-avatar svg { width: 14px; height: 14px; fill: white; }
      .cb-typing { background: #fff; padding: 10px 16px; border-radius: 20px; display: inline-flex; gap: 5px; box-shadow: 0 2px 10px rgba(0,0,0,0.06); border: 1px solid rgba(0,0,0,0.04); }
      .cb-typing span { display: inline-block; width: 8px; height: 8px; background: #bcc0c4; border-radius: 50%; animation: cb-bounce 1.4s infinite; }
      .cb-typing span:nth-child(2) { animation-delay: 0.2s; }
      .cb-typing span:nth-child(3) { animation-delay: 0.4s; }
      @keyframes cb-bounce { 0%, 80%, 100% { transform: translateY(0); } 40% { transform: translateY(-5px); } }
      #cb-input-area {
        display: flex; padding: 8px 12px; gap: 8px;
        border-top: 1px solid #e4e6eb; background: #fff; align-items: center;
      }
      #cb-input {
        flex: 1; border: 1px solid #ccd0d5; border-radius: 20px; padding: 9px 16px;
        font-size: 14px; outline: none; resize: none; background: #f0f2f5;
        transition: border-color 0.15s, background 0.15s;
      }
      #cb-input:focus { border-color: #0084ff; background: #fff; }
      #cb-input::placeholder { color: #8a8d91; }
      #cb-send {
        width: 36px; height: 36px; background: none; border: none; border-radius: 50%;
        cursor: pointer; display: flex; align-items: center; justify-content: center;
        transition: background 0.15s;
      }
      #cb-send:hover { background: #f0f2f5; }
      #cb-send svg { width: 20px; height: 20px; fill: #0084ff; }
      #cb-send:disabled svg { fill: #bcc0c4; }
      #cb-send:disabled { cursor: not-allowed; }
      #cb-powered { text-align: center; padding: 4px; font-size: 10px; color: #8a8d91; background: #fff; }
      #cb-powered a { color: #8a8d91; text-decoration: none; }
      #cb-powered a:hover { text-decoration: underline; }
      @media (max-width: 480px) {
        #cb-chat-window { width: calc(100vw - 16px); height: calc(100vh - 100px); left: 8px; right: 8px; bottom: 80px; border-radius: 12px; }
      }
    `;
    document.head.appendChild(style);
  }

  function createWidget() {
    const container = document.createElement("div");
    container.id = "cb-widget-container";
    container.innerHTML = `
      <button id="cb-widget-btn" aria-label="Open chat">
        <svg viewBox="0 0 24 24"><path d="M20 2H4c-1.1 0-2 .9-2 2v18l4-4h14c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2zm0 14H5.2L4 17.2V4h16v12z"/></svg>
      </button>
      <div id="cb-chat-window">
        <div id="cb-header">
          <div id="cb-header-avatar">
            <svg viewBox="0 0 24 24"><path d="M20 2H4c-1.1 0-2 .9-2 2v18l4-4h14c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2zm0 14H5.2L4 17.2V4h16v12z"/></svg>
          </div>
          <div id="cb-header-info">
            <h3>${escapeHtml(widgetConfig.title)}</h3>
            <p>Active now</p>
          </div>
          <button id="cb-close">&times;</button>
        </div>
        <div id="cb-messages"></div>
        <div id="cb-input-area">
          <input id="cb-input" type="text" placeholder="Aa" autocomplete="off" />
          <button id="cb-send"><svg viewBox="0 0 24 24"><path d="M2.01 21L23 12 2.01 3 2 10l15 2-15 2z"/></svg></button>
        </div>
        <div id="cb-powered">Powered by Talkent Assist</div>
      </div>
    `;
    document.body.appendChild(container);

    const btn = document.getElementById("cb-widget-btn");
    const chatWindow = document.getElementById("cb-chat-window");
    const closeBtn = document.getElementById("cb-close");
    const input = document.getElementById("cb-input");
    const sendBtn = document.getElementById("cb-send");
    const messages = document.getElementById("cb-messages");

    let leadCaptured = sessionStorage.getItem("cb_lead_captured") === "true";

    btn.addEventListener("click", () => {
      chatWindow.classList.toggle("open");
      if (chatWindow.classList.contains("open") && messages.children.length === 0) {
        addMessage(widgetConfig.welcome_message, "bot");
      }
      input.focus();
    });

    closeBtn.addEventListener("click", () => chatWindow.classList.remove("open"));

    sendBtn.addEventListener("click", sendMessage);
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendMessage();
      }
    });

    async function sendMessage() {
      const text = input.value.trim();
      if (!text) return;

      input.value = "";
      addMessage(text, "user");
      sendBtn.disabled = true;

      // If in agent/waiting mode, send via WebSocket or REST
      if (chatMode === "agent" || chatMode === "waiting") {
        if (visitorWs && visitorWs.readyState === WebSocket.OPEN) {
          visitorWs.send(JSON.stringify({ type: "message", content: text }));
        } else {
          // REST fallback: send via chat endpoint (will be forwarded to agent)
          fetch(`${API_URL}/api/chat/${BOT_ID}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ message: text, session_id: sessionId, language: navigator.language }),
          }).catch(() => {});
        }
        showTypingIndicator();
        sendBtn.disabled = false;
        input.focus();
        return;
      }

      const typing = showTyping();

      try {
        const res = await fetch(`${API_URL}/api/chat/${BOT_ID}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message: text, session_id: sessionId, language: navigator.language }),
        });
        const data = await res.json();
        sessionId = data.session_id;
        sessionStorage.setItem("cb_session", sessionId);
        removeTyping(typing);
        addMessage(data.reply, "bot");

        // Show lead capture form after first bot reply
        if (!leadCaptured) {
          showLeadForm();
        }

        // Check if handoff was triggered
        if (data.handoff && data.status === "waiting") {
          chatMode = "waiting";
          resolvedMessageShown = false; // Reset for potential future resolution
          connectVisitorWebSocket();
          startPolling(); // Fallback polling in case WebSocket fails
          showStatusBanner("Connecting you to a team member...");
          showTypingIndicator();
        }
      } catch (err) {
        removeTyping(typing);
        addMessage("Sorry, something went wrong. Please try again.", "bot");
      }

      sendBtn.disabled = false;
      input.focus();
    }

    let pollInterval = null;
    let seenMessageIds = new Set();

    function connectVisitorWebSocket() {
      if (!sessionId) return;
      if (visitorWs && visitorWs.readyState === WebSocket.OPEN) return;
      const wsProtocol = window.location.protocol === "https:" ? "wss:" : "ws:";
      const wsUrl = `${wsProtocol}//${new URL(API_URL).host}/api/livechat/ws/visitor/${sessionId}`;
      visitorWs = new WebSocket(wsUrl);

      visitorWs.onmessage = (event) => {
        const data = JSON.parse(event.data);
        if (data.type === "agent_message") {
          chatMode = "agent";
          // Use content hash for deduplication across WebSocket and polling
          const contentKey = `content_${data.content}`;
          if (!seenMessageIds.has(contentKey)) {
            seenMessageIds.add(contentKey);
            addMessage(data.content, "bot");
          }
          hideStatusBanner();
        } else if (data.type === "status_change") {
          chatMode = data.status;
          if (data.status === "bot" && !resolvedMessageShown) {
            resolvedMessageShown = true;
            hideStatusBanner();
            stopPolling();
            addMessage("This conversation has been resolved. You're now chatting with our AI assistant again. Feel free to ask anything!", "bot");
            showResolvedBanner();
          }
        }
      };

      visitorWs.onclose = () => {
        visitorWs = null;
        if (chatMode === "waiting" || chatMode === "agent") {
          startPolling();
          setTimeout(connectVisitorWebSocket, 5000);
        }
      };

      visitorWs.onerror = () => {
        visitorWs = null;
        startPolling();
      };
    }

    function startPolling() {
      if (pollInterval) return;
      pollForMessages(); // immediate first poll
      pollInterval = setInterval(pollForMessages, 3000);
    }

    function stopPolling() {
      if (pollInterval) { clearInterval(pollInterval); pollInterval = null; }
    }

    async function pollForMessages() {
      if (!sessionId) return;
      try {
        const res = await fetch(`${API_URL}/api/livechat/messages/${sessionId}`);
        if (!res.ok) return;
        const data = await res.json();

        if (data.messages && data.messages.length > 0) {
          for (const msg of data.messages) {
            // Use both ID and content key for deduplication
            const contentKey = `content_${msg.content}`;
            if (seenMessageIds.has(msg.id) || seenMessageIds.has(contentKey)) continue;
            seenMessageIds.add(msg.id);
            seenMessageIds.add(contentKey);
            chatMode = "agent";
            addMessage(msg.content, "bot");
            hideStatusBanner();
          }
        }

        // Check if conversation returned to bot mode (agent resolved)
        if (data.status === "bot" && chatMode !== "bot" && !resolvedMessageShown) {
          chatMode = "bot";
          resolvedMessageShown = true;
          hideStatusBanner();
          stopPolling();
          addMessage("This conversation has been resolved. You're now chatting with our AI assistant again. Feel free to ask anything!", "bot");
          showResolvedBanner();
        }
      } catch (e) {
        // Polling failed, will retry on next interval
      }
    }

    function showStatusBanner(text) {
      let banner = document.getElementById("cb-status-banner");
      if (!banner) {
        banner = document.createElement("div");
        banner.id = "cb-status-banner";
        banner.style.cssText = "padding:8px 16px;background:#fef3c7;color:#92400e;font-size:12px;text-align:center;font-weight:500;";
        const header = document.getElementById("cb-header");
        header.parentNode.insertBefore(banner, header.nextSibling);
      }
      banner.textContent = text;
      banner.style.display = "block";
    }

    function showResolvedBanner() {
      let banner = document.getElementById("cb-status-banner");
      if (!banner) {
        banner = document.createElement("div");
        banner.id = "cb-status-banner";
        const header = document.getElementById("cb-header");
        header.parentNode.insertBefore(banner, header.nextSibling);
      }
      banner.style.cssText = "padding:8px 16px;background:#d1fae5;color:#065f46;font-size:12px;text-align:center;font-weight:500;";
      banner.textContent = "✓ Conversation resolved";
      banner.style.display = "block";
      setTimeout(() => { banner.style.display = "none"; }, 5000);
    }

    function hideStatusBanner() {
      const banner = document.getElementById("cb-status-banner");
      if (banner) banner.style.display = "none";
      hideTypingIndicator();
    }

    function showTypingIndicator() {
      let indicator = document.getElementById("cb-typing-indicator");
      if (indicator) return;
      indicator = document.createElement("div");
      indicator.id = "cb-typing-indicator";
      indicator.className = "cb-msg-row bot";
      indicator.innerHTML = `
        <div class="cb-avatar"><svg viewBox="0 0 24 24"><path d="M20 2H4c-1.1 0-2 .9-2 2v18l4-4h14c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2zm0 14H5.2L4 17.2V4h16v12z"/></svg></div>
        <div class="cb-msg bot" style="padding:12px 16px;display:flex;gap:4px;align-items:center;">
          <span class="cb-dot" style="width:8px;height:8px;border-radius:50%;background:#94a3b8;animation:cbBounce 1.4s infinite ease-in-out both;animation-delay:0s;"></span>
          <span class="cb-dot" style="width:8px;height:8px;border-radius:50%;background:#94a3b8;animation:cbBounce 1.4s infinite ease-in-out both;animation-delay:0.2s;"></span>
          <span class="cb-dot" style="width:8px;height:8px;border-radius:50%;background:#94a3b8;animation:cbBounce 1.4s infinite ease-in-out both;animation-delay:0.4s;"></span>
        </div>
      `;
      // Add animation keyframes if not already present
      if (!document.getElementById("cb-typing-style")) {
        const style = document.createElement("style");
        style.id = "cb-typing-style";
        style.textContent = `@keyframes cbBounce { 0%, 80%, 100% { transform: scale(0); } 40% { transform: scale(1); } }`;
        document.head.appendChild(style);
      }
      messages.appendChild(indicator);
      messages.scrollTop = messages.scrollHeight;
    }

    function hideTypingIndicator() {
      const indicator = document.getElementById("cb-typing-indicator");
      if (indicator) indicator.remove();
    }

    function addMessage(text, sender) {
      hideTypingIndicator();
      const row = document.createElement("div");
      row.className = `cb-msg-row ${sender}`;
      if (sender === "bot") {
        row.innerHTML = `<div class="cb-avatar"><svg viewBox="0 0 24 24"><path d="M20 2H4c-1.1 0-2 .9-2 2v18l4-4h14c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2zm0 14H5.2L4 17.2V4h16v12z"/></svg></div>`;
      }
      const bubble = document.createElement("div");
      bubble.className = `cb-msg ${sender}`;
      if (sender === "bot") {
        bubble.innerHTML = formatBotMessage(text);
      } else {
        bubble.textContent = text;
      }
      row.appendChild(bubble);
      messages.appendChild(row);
      messages.scrollTop = messages.scrollHeight;
    }

    function formatBotMessage(text) {
      // Escape HTML first so model output can never inject markup.
      const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

      // Protect fenced code blocks and inline code from other formatting.
      const codeStore = [];
      let src = text.replace(/```(\w+)?\n?([\s\S]*?)```/g, (_, lang, code) => {
        codeStore.push(`<pre class="cb-code"><code>${esc(code.replace(/\n$/, ''))}</code></pre>`);
        return `\u0000CODE${codeStore.length - 1}\u0000`;
      });
      const inlineStore = [];
      src = src.replace(/`([^`\n]+)`/g, (_, code) => {
        inlineStore.push(`<code class="cb-inline-code">${esc(code)}</code>`);
        return `\u0000INL${inlineStore.length - 1}\u0000`;
      });

      const lines = esc(src).split('\n');
      let html = '';
      // Stack of open lists so numbered items keep counting even when they
      // contain bulleted sub-items (indentation drives nesting).
      const stack = [];

      const inline = (s) => s
        .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
        .replace(/\*([^*]+)\*/g, '<em>$1</em>')
        .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
          '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
        // Bare URLs become clickable too.
        .replace(/(^|[^"'>])(https?:\/\/[^\s<]+)/g,
          '$1<a href="$2" target="_blank" rel="noopener noreferrer">$2</a>');

      const indentOf = (s) => s.match(/^[ \t]*/)[0].replace(/\t/g, '  ').length;
      const closeAllLists = () => {
        while (stack.length) { const f = stack.pop(); html += `</li></${f.type}>`; }
      };
      const addItem = (type, indent, content) => {
        while (stack.length && stack[stack.length - 1].indent > indent) {
          const f = stack.pop(); html += `</li></${f.type}>`;
        }
        const top = stack[stack.length - 1];
        if (!top || top.indent < indent) {
          stack.push({ type, indent }); html += `<${type}><li>${content}`;
        } else if (top.type !== type) {
          stack.pop(); html += `</li></${top.type}><${type}><li>${content}`;
          stack.push({ type, indent });
        } else {
          html += `</li><li>${content}`;
        }
      };

      for (const raw of lines) {
        if (!raw.trim()) continue; // blank lines don't break nested lists

        let m;
        if (/^\u0000CODE\d+\u0000$/.test(raw.trim())) {
          closeAllLists();
          html += raw.trim();
        } else if ((m = raw.match(/^\s*#{1,3}\s+(.*)$/))) {
          closeAllLists();
          html += `<div class="cb-h">${inline(m[1].trim())}</div>`;
        } else if ((m = raw.match(/^\s*\d+\.\s+(.*)$/))) {
          addItem('ol', indentOf(raw), inline(m[1].trim()));
        } else if ((m = raw.match(/^\s*[-*]\s+(.*)$/))) {
          addItem('ul', indentOf(raw), inline(m[1].trim()));
        } else {
          closeAllLists();
          html += `<p>${inline(raw.trim())}</p>`;
        }
      }
      closeAllLists();

      // Restore protected code.
      html = html
        .replace(/\u0000CODE(\d+)\u0000/g, (_, i) => codeStore[i])
        .replace(/\u0000INL(\d+)\u0000/g, (_, i) => inlineStore[i]);

      return html;
    }

    function showTyping() {
      const row = document.createElement("div");
      row.className = "cb-typing-row";
      row.innerHTML = `<div class="cb-avatar"><svg viewBox="0 0 24 24"><path d="M20 2H4c-1.1 0-2 .9-2 2v18l4-4h14c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2zm0 14H5.2L4 17.2V4h16v12z"/></svg></div><div class="cb-typing"><span></span><span></span><span></span></div>`;
      messages.appendChild(row);
      messages.scrollTop = messages.scrollHeight;
      return row;
    }

    function removeTyping(el) {
      if (el && el.parentNode) el.parentNode.removeChild(el);
    }

    function showLeadForm() {
      const form = document.createElement("div");
      form.id = "cb-lead-form";
      form.className = "cb-msg-row bot";
      form.innerHTML = `
        <div class="cb-avatar"><svg viewBox="0 0 24 24"><path d="M20 2H4c-1.1 0-2 .9-2 2v18l4-4h14c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2zm0 14H5.2L4 17.2V4h16v12z"/></svg></div>
        <div class="cb-msg bot" style="padding:12px;">
          <p style="margin:0 0 8px;font-weight:600;font-size:13px;">Before we start, may I know your details?</p>
          <div style="display:flex;flex-direction:column;gap:6px;">
            <input id="cb-lead-name" type="text" placeholder="Your name" style="padding:8px 10px;border:1px solid #e2e8f0;border-radius:6px;font-size:13px;outline:none;" />
            <input id="cb-lead-email" type="email" placeholder="Email address" style="padding:8px 10px;border:1px solid #e2e8f0;border-radius:6px;font-size:13px;outline:none;" />
            <input id="cb-lead-phone" type="tel" placeholder="Phone (optional)" style="padding:8px 10px;border:1px solid #e2e8f0;border-radius:6px;font-size:13px;outline:none;" />
            <div style="display:flex;gap:8px;margin-top:4px;">
              <button id="cb-lead-submit" style="flex:1;padding:8px;background:${widgetConfig.primary_color};color:#fff;border:none;border-radius:6px;font-size:13px;font-weight:600;cursor:pointer;">Start Chat</button>
              <button id="cb-lead-skip" style="padding:8px 12px;background:transparent;color:#64748b;border:1px solid #e2e8f0;border-radius:6px;font-size:12px;cursor:pointer;">Skip</button>
            </div>
          </div>
        </div>
      `;
      messages.appendChild(form);
      messages.scrollTop = messages.scrollHeight;

      document.getElementById("cb-lead-submit").addEventListener("click", async () => {
        const name = document.getElementById("cb-lead-name").value.trim();
        const email = document.getElementById("cb-lead-email").value.trim();
        const phone = document.getElementById("cb-lead-phone").value.trim();

        if (!name && !email) {
          document.getElementById("cb-lead-email").style.borderColor = "#ef4444";
          return;
        }

        // Submit lead
        try {
          await fetch(`${API_URL}/api/leads/capture`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              bot_id: BOT_ID,
              name: name || null,
              email: email || null,
              phone: phone || null,
              session_id: sessionId,
              source: "widget",
            }),
          });
        } catch (e) {}

        leadCaptured = true;
        sessionStorage.setItem("cb_lead_captured", "true");
        form.remove();
        addMessage(`Thanks${name ? " " + name : ""}! How can I help you today?`, "bot");
      });

      document.getElementById("cb-lead-skip").addEventListener("click", () => {
        leadCaptured = true;
        sessionStorage.setItem("cb_lead_captured", "true");
        form.remove();
      });
    }
  }

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text;
    return div.innerHTML;
  }
})();
