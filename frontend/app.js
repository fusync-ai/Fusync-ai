/* Fusync AI frontend logic */
(() => {
  const $ = (id) => document.getElementById(id);
  const messagesEl = $("messages");
  const promptInput = $("promptInput");
  const sendBtn = $("sendBtn");
  const attachBtn = $("attachBtn");
  const fileInput = $("fileInput");
  const screenBtn = $("screenBtn");
  const attachmentTray = $("attachmentTray");
  const chatListEl = $("chatList");
  const chatTitleEl = $("chatTitle");
  const chatSubtitleEl = $("chatSubtitle");
  const providerPillText = $("providerPillText");

  let state = {
    conversations: [],
    activeConversationId: null,
    messages: [],
    attachments: [], // {name, kind, mime, data_base64, text}
    isStreaming: false,
    abortController: null,
    settings: {},
    usage: null,
    pendingConfirm: null,
    identity: null,
    season: null,
    models: [],
    activeModel: "chatgpt",
    authMode: "login",
    pendingAuthRetry: null,
  };

  // ---------- Utilities ----------
  function toast(msg, type = "info") {
    let c = document.querySelector(".toast-container");
    if (!c) { c = document.createElement("div"); c.className = "toast-container"; document.body.appendChild(c); }
    const t = document.createElement("div");
    t.className = `toast ${type}`;
    t.textContent = msg;
    c.appendChild(t);
    setTimeout(() => { t.style.opacity = "0"; t.style.transform = "translateY(-6px)"; setTimeout(() => t.remove(), 200); }, 3200);
  }

  function escapeHtml(s) {
    return (s || "").replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  }

  function fmtTime(iso) {
    try { const d = new Date(iso); return d.toLocaleString([], {month:'short', day:'numeric', hour:'2-digit', minute:'2-digit'}); } catch { return ""; }
  }

  function scrollToBottom(smooth=true) {
    messagesEl.scrollTo({ top: messagesEl.scrollHeight, behavior: smooth ? 'smooth' : 'auto' });
  }

  function setProviderPill(text, status) {
    providerPillText.textContent = text;
    const dot = document.querySelector(".status-dot");
    dot.className = "status-dot" + (status ? ` ${status}` : "");
  }

  function getActiveConversation() {
    return state.conversations.find(c => c.id === state.activeConversationId) || null;
  }

  async function api(path, opts = {}) {
    const res = await fetch(path, { headers: { 'Content-Type': 'application/json', ...(opts.headers||{}) }, ...opts });
    const ct = res.headers.get('content-type') || '';
    if (ct.includes('application/json')) {
      const data = await res.json();
      if (!res.ok) throw Object.assign(new Error(data.error || 'Request failed'), { data, status: res.status });
      return data;
    }
    if (!res.ok) throw new Error(await res.text());
    return res.text();
  }

  function isAuthRequired(err) {
    return !!(err && err.status === 401 && err.data && err.data.auth_required);
  }

  // ---------- Seasonal Theme Engine (background ambience only) ----------
  function applySeason(season) {
    if (!season) return;
    state.season = season;
    // Season detection stays active in the background; no visible season pill in the header.
    document.documentElement.setAttribute('data-season', season.active_season || 'winter');
  }

  async function loadSeason() {
    try {
      const data = await api('/api/season');
      applySeason(data.season);
    } catch (e) {
      const month = new Date().getMonth() + 1;
      const fallback = month <= 2 || month === 12 ? 'winter' : month === 3 ? 'spring' :
        month <= 5 ? 'summer' : month <= 9 ? 'monsoon' : 'autumn';
      applySeason({ active_season: fallback, label: fallback, override: 'auto', mode: 'Auto', available: [] });
    }
  }

  // ---------- Light / Dark / System theme (persisted in localStorage) ----------
  const THEME_KEY = 'fusync_theme';
  const systemMedia = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;

  function resolvedTheme(pref) {
    if (pref === 'system') return (systemMedia && !systemMedia.matches) ? 'light' : 'dark';
    return pref === 'light' ? 'light' : 'dark';
  }

  function applyTheme(pref, persist = true) {
    const mode = ['light', 'dark', 'system'].includes(pref) ? pref : 'dark';
    if (persist) {
      try { localStorage.setItem(THEME_KEY, mode); } catch (e) { /* storage blocked */ }
    }
    const resolved = resolvedTheme(mode);
    document.documentElement.setAttribute('data-theme', mode);
    document.documentElement.setAttribute('data-theme-resolved', resolved);
    document.querySelectorAll('.theme-option').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.theme === mode);
    });
  }

  function setupTheme() {
    let stored = 'dark';
    try { stored = localStorage.getItem(THEME_KEY) || 'dark'; } catch (e) { /* storage blocked */ }
    applyTheme(stored, false);
    if (systemMedia) {
      const onChange = () => {
        const current = document.documentElement.getAttribute('data-theme') || 'dark';
        if (current === 'system') applyTheme('system', false);
      };
      if (systemMedia.addEventListener) systemMedia.addEventListener('change', onChange);
      else if (systemMedia.addListener) systemMedia.addListener(onChange);
    }
  }

  // ---------- Progressive Identity ----------
  function applyIdentity(identity) {
    if (!identity) return;
    state.identity = identity;
    const badge = $("profileBadge");
    const role = identity.role || 'guest';
    badge.className = `profile-badge ${role === 'pro' ? 'pro' : role === 'user' ? 'verified' : 'guest'}`;
    $("profileBadgeText").textContent = identity.badge || 'Guest';
    $("profileAvatar").textContent = role === 'guest' ? 'G' : ((identity.user?.display_name || identity.user?.email || 'F')[0].toUpperCase());
    $("sidebarAvatar").textContent = $("profileAvatar").textContent;
    $("sidebarProfileName").textContent = isGuest ? 'Guest' : (identity.user?.display_name || identity.user?.email || 'Fusync User');
    $("sidebarTierBadge").textContent = role === 'pro' ? 'Pro' : (isGuest ? 'Guest' : 'Free');
    $("sidebarTierBadge").className = `tier-badge ${role === 'pro' ? 'pro' : 'free'}`;
    $("settingsPopoverEmail").textContent = isGuest
      ? 'Guest session on this PC'
      : (identity.user?.email || 'Fusync Account');
    $("authMachineId").textContent = (identity.machine_guid || '').slice(0, 18) + '…';

    const isGuest = !identity.authenticated;
    $("accountMenuName").textContent = isGuest ? 'Guest Session' : (identity.user?.display_name || 'Fusync User');
    $("accountMenuSub").textContent = isGuest
      ? `Hardware-bound • ${identity.usage?.limits?.messages_24h || 15} messages/day`
      : `${identity.badge} • ${identity.usage?.limits?.messages_24h || 25} messages/day`;
    $("accountGuestActions").classList.toggle('hidden', !isGuest);
    $("accountUserActions").classList.toggle('hidden', isGuest);
    $("accountEmail").textContent = identity.user?.email || '';

    state.models = identity.models || [];
    state.activeModel = identity.active_model || 'chatgpt';
    $("modelSelect").value = state.activeModel;
    if (identity.usage) updateUsageUI(identity.usage);
  }

  async function loadIdentity() {
    try {
      const data = await api('/api/identity');
      applyIdentity(data);
    } catch (e) { console.error(e); }
  }

  function openAuthModal(reason, feature, retryFn = null) {
    state.pendingAuthRetry = retryFn;
    const defaults = {
      vision: 'Sign in with your Fusync Account to analyze images, upload files, and unlock higher daily limits.',
      files: 'Sign in with your Fusync Account to upload and summarize PDF, DOCX, TXT, and CSV documents.',
      screen: 'Sign in with your Fusync Account to use Screen Vision and analyze what is on your display.',
      advanced_tools: 'Sign in with your Fusync Account to use advanced PC automation tools.',
      image_generate: 'Sign in with your Fusync Account to generate images with Fusync AI.',
      pass: 'Sign in with your Fusync Account to activate and link a Fusync AI Pro Pass.',
      sync: 'Sign in with your Fusync Account to sync chat history across sessions.',
    };
    $("authReason").textContent = reason || defaults[feature] || 'Sign in with your Fusync Account to analyze images, upload files, and unlock higher daily limits.';
    $("authError").classList.add('hidden');
    openModal('authModal');
    setTimeout(() => $("authEmail").focus(), 120);
  }

  function setAuthMode(mode) {
    state.authMode = mode;
    const reg = mode === 'register';
    $("authTabLogin").classList.toggle('active', !reg);
    $("authTabRegister").classList.toggle('active', reg);
    $("authNameField").classList.toggle('hidden', !reg);
    $("authSubmitBtn").textContent = reg ? 'Create Fusync Account' : 'Sign In';
    $("authPassword").autocomplete = reg ? 'new-password' : 'current-password';
    $("authError").classList.add('hidden');
  }

  function showAuthError(msg) {
    $("authError").textContent = msg;
    $("authError").classList.remove('hidden');
  }

  async function submitAuth(e) {
    if (e) e.preventDefault();
    const email = $("authEmail").value.trim();
    const password = $("authPassword").value;
    const display_name = $("authName").value.trim();
    if (!email || password.length < 8) { showAuthError('Enter an email and a password of at least 8 characters.'); return; }
    $("authSubmitBtn").disabled = true;
    $("authSubmitBtn").textContent = state.authMode === 'register' ? 'Creating account...' : 'Signing in...';
    try {
      const endpoint = state.authMode === 'register' ? '/api/auth/register' : '/api/auth/login';
      const data = await api(endpoint, { method: 'POST', body: JSON.stringify({ email, password, display_name }) });
      closeModal('authModal');
      $("authPassword").value = '';
      $("accountMenu").classList.add('hidden');
      await loadIdentity();
      await refreshUsage();
      await loadConversations($("chatSearch").value.trim());
      toast(state.authMode === 'register' ? 'Fusync Account created — your guest chat was preserved.' : 'Welcome back to Fusync AI.', 'success');
      const retry = state.pendingAuthRetry;
      state.pendingAuthRetry = null;
      if (retry) setTimeout(() => retry(), 80);
    } catch (err) {
      showAuthError(err.message || 'Authentication failed.');
    } finally {
      $("authSubmitBtn").disabled = false;
      $("authSubmitBtn").textContent = state.authMode === 'register' ? 'Create Fusync Account' : 'Sign In';
    }
  }

  async function googleSignIn() {
    try {
      const data = await api('/api/auth/google/start');
      if (data.authorization_url) { window.location.href = data.authorization_url; return; }
      showAuthError(data.error || 'Google sign-in is not configured yet.');
    } catch (err) {
      showAuthError(err.message || 'Google sign-in is not configured yet.');
    }
  }

  async function handleGoogleReturn() {
    const params = new URLSearchParams(window.location.search);
    const hash = new URLSearchParams(window.location.hash.replace(/^#/, ''));
    const token = hash.get('access_token') || '';
    const authStatus = params.get('google_auth');
    if (!authStatus && !token) return;
    // Clean sensitive token from the address bar immediately.
    try { history.replaceState(null, '', window.location.pathname); } catch (e) { /* ignore */ }
    if (authStatus === 'error') {
      toast(params.get('reason') || 'Google sign-in was cancelled or failed.', 'error');
      return;
    }
    if (!token) return;
    const endpoints = ['/api/auth/google/complete', '/api/v1/auth/google/complete'];
    for (const endpoint of endpoints) {
      try {
        const result = await api(endpoint, { method: 'POST', body: JSON.stringify({ token }) });
        if (result.ok) {
          if (result.identity) applyIdentity(result.identity);
          await loadIdentity();
          await refreshUsage();
          await loadConversations($("chatSearch").value.trim());
          toast('Signed in with Google. Welcome to Fusync AI.', 'success');
          return;
        }
      } catch (e) { /* try next endpoint */ }
    }
    toast('Could not complete Google sign-in. Please try again.', 'error');
  }

  async function signOut() {
    $("accountMenu").classList.add('hidden');
    closeSettingsPopover();
    try {
      await api('/api/auth/logout', { method: 'POST', body: '{}' });
      await loadIdentity();
      await refreshUsage();
      toast('Signed out. Guest mode is active.', 'success');
    } catch (e) { toast(e.message || 'Sign out failed', 'error'); }
  }

  async function clearHistory() {
    try {
      await api('/api/v1/conversations', { method: 'DELETE' });
      state.conversations = [];
      state.activeConversationId = null;
      state.messages = [];
      renderChatList();
      renderMessages();
      toast('Chat history cleared.', 'success');
    } catch (e) { toast(e.message || 'Could not clear history', 'error'); }
  }

  // ---------- Markdown rendering ----------
  marked.setOptions({ breaks: true, gfm: true });
  function renderMarkdown(text) {
    // Render markdown then enhance code blocks
    const raw = marked.parse(text || "");
    const wrapper = document.createElement('div');
    wrapper.innerHTML = raw;
    wrapper.querySelectorAll('pre code').forEach((codeEl) => {
      const pre = codeEl.parentElement;
      const lang = (codeEl.className.match(/language-([a-z0-9_+-]+)/i) || [,''])[1] || 'code';
      const wrap = document.createElement('div');
      wrap.className = 'code-block-wrap';
      wrap.innerHTML = `<div class="code-block-head"><span class="code-lang">${escapeHtml(lang)}</span><button class="copy-code-btn" type="button"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg><span>Copy</span></button></div>`;
      const preClone = pre.cloneNode(true);
      wrap.appendChild(preClone);
      pre.replaceWith(wrap);
      const btn = wrap.querySelector('.copy-code-btn');
      btn.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(preClone.innerText);
          btn.classList.add('copied');
          btn.querySelector('span').textContent = 'Copied';
          setTimeout(() => { btn.classList.remove('copied'); btn.querySelector('span').textContent = 'Copy'; }, 1200);
        } catch { toast('Could not copy code', 'error'); }
      });
      try { hljs.highlightElement(preClone.querySelector('code')); } catch {}
    });
    return wrapper.innerHTML;
  }

  // ---------- Conversations ----------
  async function loadConversations(query="") {
    const data = await api(`/api/conversations${query ? `?q=${encodeURIComponent(query)}` : ''}`);
    state.conversations = data.conversations || [];
    renderChatList();
  }

  function renderChatList() {
    chatListEl.innerHTML = '';
    $("chatCount").textContent = state.conversations.length ? String(state.conversations.length) : '';
    if (!state.conversations.length) {
      chatListEl.innerHTML = `<div class="chat-empty">No conversations yet.<br><span class="tiny">Start a new chat to begin.</span></div>`;
      return;
    }
    for (const c of state.conversations) {
      const item = document.createElement('div');
      item.className = `chat-item ${c.id === state.activeConversationId ? 'active' : ''}`;
      item.dataset.id = c.id;
      const preview = (c.last_message || '').replace(/\s+/g, ' ').slice(0, 60);
      item.innerHTML = `
        <div class="chat-item-icon"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg></div>
        <div class="chat-item-body">
          <div class="chat-item-title">${escapeHtml(c.title || 'New chat')}</div>
          <div class="chat-item-preview">${escapeHtml(preview || 'No messages yet')}</div>
        </div>
        <div class="chat-item-meta">${c.pinned ? '<span class="pin-dot" title="Pinned">●</span>' : ''}</div>
      `;
      item.addEventListener('click', () => openConversation(c.id));
      chatListEl.appendChild(item);
    }
  }

  async function openConversation(id) {
    state.activeConversationId = id;
    renderChatList();
    const data = await api(`/api/conversations/${id}/messages`);
    state.messages = data.messages || [];
    const conv = getActiveConversation();
    chatTitleEl.textContent = conv?.title || 'Chat';
    chatSubtitleEl.textContent = 'Fusync AI is ready to help on this PC.';
    renderMessages();
    closeMobileSidebar();
  }

  async function createNewChat() {
    const data = await api('/api/conversations', { method: 'POST', body: JSON.stringify({ title: 'New chat' }) });
    state.activeConversationId = data.id;
    state.messages = [];
    await loadConversations($("chatSearch").value.trim());
    chatTitleEl.textContent = 'New chat';
    chatSubtitleEl.textContent = 'Ask anything. Fusync AI is ready.';
    renderMessages();
    closeMobileSidebar();
    promptInput.focus();
  }

  async function deleteActiveChat() {
    if (!state.activeConversationId) { state.messages = []; renderMessages(); return; }
    const conv = getActiveConversation();
    if (!confirm(`Delete "${conv?.title || 'this chat'}"? This cannot be undone.`)) return;
    await api(`/api/conversations/${state.activeConversationId}`, { method: 'DELETE' });
    state.activeConversationId = null;
    state.messages = [];
    await loadConversations($("chatSearch").value.trim());
    chatTitleEl.textContent = 'New chat';
    chatSubtitleEl.textContent = 'Ask anything. Fusync AI is ready.';
    renderMessages();
  }

  async function pinActiveChat() {
    if (!state.activeConversationId) return;
    await api(`/api/conversations/${state.activeConversationId}`, { method: 'PATCH', body: JSON.stringify({ toggle_pin: true }) });
    await loadConversations($("chatSearch").value.trim());
  }

  // ---------- Render messages ----------
  function renderMessages() {
    if (!state.messages.length) {
      messagesEl.innerHTML = `
        <div class="welcome">
          <div class="welcome-mark"><img src="/assets/fusync-ai.svg" alt="Fusync AI"/></div>
          <div class="eyebrow">Fusync All-in-One PC</div>
          <h1>How can <span class="gold">Fusync AI</span> help?</h1>
          <p>Your built-in assistant for writing, coding, documents, images, and smart PC actions. Everything stays local to your Fusync, with your own AI keys.</p>
          <div class="welcome-cards">
            <div class="welcome-card"><div class="wc-icon">✦</div><div class="wc-title">Create & write</div><div class="wc-text">Draft emails, ideas, summaries, and code with real-time streaming responses.</div></div>
            <div class="welcome-card"><div class="wc-icon">◈</div><div class="wc-title">Analyze files & images</div><div class="wc-text">Drop in a PDF, DOCX, TXT, or image and ask questions about it.</div></div>
            <div class="welcome-card"><div class="wc-icon">⌘</div><div class="wc-title">Smart PC actions</div><div class="wc-text">Check PC specs, open apps, or go to Windows settings with safe confirmations.</div></div>
          </div>
        </div>`;
      return;
    }
    messagesEl.innerHTML = '';
    for (const m of state.messages) appendMessageNode(m.role, m.content, { created_at: m.created_at, animate: false });
    scrollToBottom(false);
  }

  function appendMessageNode(role, content, opts={}) {
    const wrap = document.createElement('div');
    wrap.className = `message ${role === 'user' ? 'user' : 'assistant'}`;
    const avatar = role === 'user' ? '<div class="avatar">U</div>' : '<div class="avatar">F</div>';
    const bodyHtml = role === 'user' ? `<p>${escapeHtml(content || '').replace(/\n/g,'<br>')}</p>` : renderMarkdown(content || '');
    wrap.innerHTML = `
      ${avatar}
      <div class="bubble">
        <div class="msg-content">${bodyHtml}</div>
        ${opts.meta ? `<div class="msg-meta">${escapeHtml(opts.meta)}</div>` : ''}
        ${role === 'assistant' ? `
          <div class="msg-actions">
            <button class="msg-action-btn copy-msg-btn" type="button" title="Copy">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>Copy
            </button>
          </div>` : ''}
      </div>
    `;
    if (role === 'assistant') {
      wrap.querySelector('.copy-msg-btn').addEventListener('click', async () => {
        try { await navigator.clipboard.writeText(content || ''); toast('Copied to clipboard', 'success'); } catch { toast('Copy failed', 'error'); }
      });
    }
    messagesEl.appendChild(wrap);
    return wrap;
  }

  function appendStreamingAssistantNode() {
    const wrap = document.createElement('div');
    wrap.className = 'message assistant';
    wrap.innerHTML = `
      <div class="avatar">F</div>
      <div class="bubble">
        <div class="msg-content"><span class="typing-cursor"></span></div>
        <div class="msg-meta" id="streamMeta">Thinking...</div>
      </div>`;
    messagesEl.appendChild(wrap);
    scrollToBottom();
    return {
      wrap,
      contentEl: wrap.querySelector('.msg-content'),
      metaEl: wrap.querySelector('#streamMeta'),
    };
  }

  // ---------- Attachments ----------
  function renderAttachments() {
    attachmentTray.innerHTML = '';
    state.attachments.forEach((a, i) => {
      const chip = document.createElement('div');
      chip.className = 'attachment-chip';
      const icon = a.kind === 'image' ? '🖼️' : '📄';
      chip.innerHTML = `<span>${icon}</span><span class="name" title="${escapeHtml(a.name)}">${escapeHtml(a.name)}</span><button class="remove-att" title="Remove" data-i="${i}">✕</button>`;
      chip.querySelector('.remove-att').addEventListener('click', () => { state.attachments.splice(i,1); renderAttachments(); });
      attachmentTray.appendChild(chip);
    });
  }

  function isGuest() {
    return !(state.identity && state.identity.authenticated);
  }

  function gateAuth(feature, retryFn) {
    if (!isGuest()) return false;
    openAuthModal(null, feature, retryFn);
    return true;
  }

  async function handleFile(file) {
    if (!file) return;
    if (gateAuth('vision', () => handleFile(file))) return;
    const image = (file.type || '').startsWith('image/') || /\.(png|jpe?g|webp|gif|bmp)$/i.test(file.name);
    const maxMb = 12;
    if (file.size > maxMb * 1024 * 1024) { toast(`File too large (max ${maxMb} MB).`, 'error'); return; }
    const form = new FormData();
    form.append('file', file);
    try {
      setProviderPill('Uploading...', '');
      const res = await fetch('/api/upload', { method: 'POST', body: form });
      const data = await res.json();
      if (!res.ok) {
        if (data.auth_required) { openAuthModal(data.reason, data.feature, () => handleFile(file)); return; }
        if (data.usage) updateUsageUI(data.usage);
        throw new Error(data.error || 'Upload failed');
      }
      state.attachments.push(data.file);
      renderAttachments();
      if (data.usage) updateUsageUI(data.usage);
      toast(`Attached ${file.name}`, 'success');
    } catch (e) {
      if (isAuthRequired(e)) { openAuthModal(e.data.reason, e.data.feature, () => handleFile(file)); return; }
      toast(e.message || 'Upload failed', 'error');
    } finally {
      setProviderPill('Provider: Auto', '');
      fileInput.value = '';
    }
  }

  async function captureScreen() {
    if (gateAuth('screen', captureScreen)) return;
    try {
      setProviderPill('Capturing screen...', '');
      const data = await api('/api/screen/capture', { method: 'POST', body: '{}' });
      state.attachments.push(data.file);
      renderAttachments();
      if (data.usage) updateUsageUI(data.usage);
      toast('Screen captured. Ask your question about it.', 'success');
      promptInput.focus();
      if (!promptInput.value.trim()) promptInput.value = 'What do you see on my screen? Please summarize and help me with it.';
      autoResizeTextarea();
    } catch (e) {
      if (isAuthRequired(e)) { openAuthModal(e.data.reason, e.data.feature, captureScreen); return; }
      if (e.data && e.data.usage) updateUsageUI(e.data.usage);
      toast(e.message || 'Screen capture failed', 'error');
      if (String(e.message || '').toLowerCase().includes('pro pass')) openPassModal();
    } finally {
      setProviderPill('Provider: Auto', '');
    }
  }

  // ---------- Local action handling ----------
  function confirmAction(intent) {
    return new Promise((resolve) => {
      state.pendingConfirm = { resolve, intent };
      const modal = $("confirmModal");
      const title = $("confirmTitle");
      const msg = $("confirmMessage");
      const details = $("confirmDetails");
      const action = intent.action;
      let t = 'Confirm action';
      let m = 'Fusync AI wants to perform a local action on this PC.';
      let d = '';
      if (action === 'open_app') { t = 'Open application'; m = `Fusync AI will open this app: ${intent.args?.name || ''}.`; d = `Action: open_app\nApp: ${intent.args?.name || ''}`; }
      else if (action === 'open_setting') { t = 'Open Windows setting'; m = `Fusync AI will open this Windows setting: ${intent.args?.name || ''}.`; d = `Action: open_setting\nSetting: ${intent.args?.name || ''}`; }
      else if (action === 'open_path') { t = 'Open file/folder'; m = `Fusync AI will open this path:`; d = intent.args?.path || ''; }
      else if (action === 'search_files') { t = 'Search local files'; m = `Fusync AI will search common folders (Desktop/Documents/Downloads/Pictures/Videos) for filenames matching:`; d = intent.args?.query || ''; }
      else if (action === 'pc_specs') { t = 'Check PC specs'; m = 'Fusync AI will read local system specifications (CPU/RAM/disk/OS) and show them in chat.'; d = 'Action: pc_specs (read-only)'; }
      title.textContent = t;
      msg.textContent = m;
      details.textContent = d;
      details.classList.toggle('show', !!d);
      modal.classList.add('show');
    });
  }

  function closeConfirm(result) {
    const modal = $("confirmModal");
    modal.classList.remove('show');
    if (state.pendingConfirm) {
      state.pendingConfirm.resolve(result);
      state.pendingConfirm = null;
    }
  }

  async function maybeHandleLocalIntent(text) {
    try {
      const data = await api('/api/actions/parse', { method: 'POST', body: JSON.stringify({ text }) });
      const intent = data.intent;
      if (!intent) return false;
      if (intent.requires_auth) {
        openAuthModal(null, 'advanced_tools', () => sendMessage());
        return true;
      }
      // Ask for confirmation for actions (including specs/search, to be transparent)
      const ok = await confirmAction(intent);
      if (!ok) {
        toast('Action cancelled.');
        return true; // we handled it (user cancelled)
      }
      const result = await api('/api/actions/execute', { method: 'POST', body: JSON.stringify({ intent }) });
      // show result in chat as a local assistant message
      if (!state.activeConversationId) {
        const conv = await api('/api/conversations', { method: 'POST', body: JSON.stringify({ title: 'New chat' }) });
        state.activeConversationId = conv.id;
      }
      const userMsg = { role: 'user', content: text };
      state.messages.push(userMsg);
      appendMessageNode('user', text);
      let reply = '';
      if (intent.action === 'pc_specs' && result.ok) {
        reply = formatSpecs(result.result);
      } else if (intent.action === 'search_files' && result.ok) {
        reply = formatSearchResults(result);
      } else if (result.ok) {
        reply = `✅ ${result.message || 'Done.'}`;
      } else {
        reply = `⚠️ ${result.error || 'Action failed.'}`;
      }
      state.messages.push({ role: 'assistant', content: reply });
      appendMessageNode('assistant', reply);
      // persist to backend as messages too (so history is consistent)
      await api(`/api/conversations/${state.activeConversationId}/messages/local`, { method: 'POST', body: JSON.stringify({ user: text, assistant: reply }) }).catch(() => {});
      // fallback: persist by creating via normal chat endpoint is messy; instead store directly by calling a small helper endpoint? not present.
      // Simpler: save by using /api/chat would trigger AI; so we just keep local display and also store via a dedicated endpoint.
      // We'll add persistence by calling a lightweight endpoint below if available; otherwise we silently accept local-only.
      await loadConversations($("chatSearch").value.trim());
      scrollToBottom();
      return true;
    } catch (e) {
      console.error(e);
      return false;
    }
  }

  function formatSpecs(spec) {
    if (!spec) return "No specs available.";
    let out = `## PC Specs (this Fusync)\n\n`;
    out += `- **OS:** ${spec.os || 'N/A'}\n`;
    out += `- **Hostname:** ${spec.hostname || 'N/A'}\n`;
    out += `- **Processor:** ${spec.processor || 'N/A'}\n`;
    if (spec.cpu_cores_physical) out += `- **CPU cores:** ${spec.cpu_cores_physical} physical / ${spec.cpu_cores_logical} logical\n`;
    if (spec.cpu_percent !== undefined) out += `- **CPU usage:** ${spec.cpu_percent}%\n`;
    if (spec.ram_total_gb) out += `- **RAM:** ${spec.ram_used_gb} GB used / ${spec.ram_total_gb} GB total (${spec.ram_percent}%)\n`;
    if (Array.isArray(spec.disks) && spec.disks.length) {
      out += `\n### Storage\n`;
      for (const d of spec.disks) {
        out += `- **${d.device}** ${d.used_gb} GB used / ${d.total_gb} GB total (${d.free_gb} GB free)\n`;
      }
    }
    return out;
  }

  function formatSearchResults(result) {
    const items = result.results || [];
    if (!items.length) return `No files found for that query.\n\nSearched: ${(result.roots||[]).join(', ')}`;
    let out = `## File search results\nFound ${items.length}${result.truncated ? '+' : ''} match(es):\n\n`;
    for (const it of items.slice(0, 25)) {
      out += `- ${it.is_dir ? '📁' : '📄'} **${it.name}**\n  \`${it.path}\`\n`;
    }
    if (result.truncated) out += `\n_Results truncated. Refine your search for more specific matches._`;
    return out;
  }
  // ---------- Chat send / streaming ----------
  function autoResizeTextarea() {
    promptInput.style.height = 'auto';
    promptInput.style.height = Math.min(promptInput.scrollHeight, 180) + 'px';
  }

  function setStreaming(isStreaming) {
    state.isStreaming = isStreaming;
    sendBtn.disabled = false;
    if (isStreaming) {
      sendBtn.classList.add('stop');
      sendBtn.title = 'Stop';
      sendBtn.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><rect x="7" y="7" width="10" height="10" rx="2"/></svg>';
    } else {
      sendBtn.classList.remove('stop');
      sendBtn.title = 'Send';
      sendBtn.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M22 2 11 13"/><path d="m22 2-7 20-4-9-9-4 20-7Z"/></svg>';
    }
  }

  function stopStreaming() {
    if (state.abortController) {
      try { state.abortController.abort(); } catch {}
      state.abortController = null;
    }
    setStreaming(false);
  }

  async function sendMessage() {
    if (state.isStreaming) { stopStreaming(); return; }
    const text = promptInput.value.trim();
    if (!text && state.attachments.length === 0) return;

    // handle local intents only when no attachments and simple command-like input
    if (!state.attachments.length) {
      const handled = await maybeHandleLocalIntent(text);
      if (handled) {
        promptInput.value = '';
        autoResizeTextarea();
        await refreshUsage();
        return;
      }
    }

    // quota pre-check (soft)
    if (state.usage && state.usage.remaining && state.usage.remaining.messages_24h <= 0) {
      toast('Message limit reached for your current tier. Upgrade to Pro Pass.', 'error');
      openPassModal();
      return;
    }

    const payload = {
      conversation_id: state.activeConversationId,
      message: text,
      model: state.activeModel,
      attachments: state.attachments.map(a => ({ name: a.name, kind: a.kind, mime: a.mime, data_base64: a.data_base64, text: a.text, doc_type: a.doc_type })),
    };

    // optimistic UI
    const displayText = text + (state.attachments.length ? ((text ? "\n\n" : "") + "[Attachments: " + state.attachments.map(a=>a.name).join(', ') + "]") : "");
    state.messages.push({ role: 'user', content: displayText });
    appendMessageNode('user', displayText);
    promptInput.value = '';
    autoResizeTextarea();
    const attachmentsSent = [...state.attachments];
    state.attachments = [];
    renderAttachments();
    scrollToBottom();

    const streamNode = appendStreamingAssistantNode();
    let full = '';
    let gotMeta = false;
    let finalConvId = state.activeConversationId;

    setStreaming(true);
    state.abortController = new AbortController();

    try {
      const res = await fetch('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
        signal: state.abortController.signal,
      });

      if (!res.ok) {
        let errMsg = 'Request failed';
        try {
          const j = await res.json();
          errMsg = j.error || errMsg;
          if (j.usage) updateUsageUI(j.usage);
          if (j.auth_required) {
            // restore optimistic user message so retry works cleanly
            state.messages.pop();
            state.attachments = attachmentsSent;
            renderAttachments();
            promptInput.value = text;
            autoResizeTextarea();
            setStreaming(false);
            streamNode.remove();
            openAuthModal(j.reason, j.feature, () => sendMessage());
            return;
          }
        } catch {}
        throw new Error(errMsg);
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split('\n\n');
        buffer = parts.pop() || '';
        for (const part of parts) {
          const lines = part.split('\n').filter(l => l.startsWith('data:'));
          for (const line of lines) {
            const jsonStr = line.slice(5).trim();
            if (!jsonStr) continue;
            let evt;
            try { evt = JSON.parse(jsonStr); } catch { continue; }
            if (evt.type === 'start') {
              finalConvId = evt.conversation_id;
              state.activeConversationId = finalConvId;
            } else if (evt.type === 'meta') {
              gotMeta = true;
              const model = evt.model ? ` (${evt.model})` : '';
              streamNode.metaEl.textContent = `Using ${evt.provider}${model}`;
              setProviderPill(`Provider: ${evt.provider}`, 'ok');
            } else if (evt.type === 'notice') {
              streamNode.metaEl.textContent = evt.message || 'Trying fallback...';
              setProviderPill(evt.message || 'Fallback...', '');
            } else if (evt.type === 'delta') {
              full += evt.content || '';
              streamNode.contentEl.innerHTML = renderMarkdown(full) + '<span class="typing-cursor"></span>';
              scrollToBottom(false);
            } else if (evt.type === 'error') {
              if (!full) {
                full = `⚠️ ${evt.error}`;
                streamNode.contentEl.innerHTML = renderMarkdown(full);
              }
              streamNode.metaEl.textContent = 'Error';
              setProviderPill('Provider error', 'err');
              toast(evt.error || 'AI error', 'error');
            } else if (evt.type === 'final') {
              if (evt.usage) updateUsageUI(evt.usage);
              if (evt.conversation_id) finalConvId = evt.conversation_id;
            }
          }
        }
      }

      if (!full) full = '⚠️ No response received. Check your API key/provider in Settings.';
      streamNode.contentEl.innerHTML = renderMarkdown(full);
      streamNode.metaEl.textContent = gotMeta ? streamNode.metaEl.textContent : 'Done';
      // replace streaming node with a normal rendered node to attach copy handlers cleanly
      const assistantMsg = { role: 'assistant', content: full };
      state.messages.push(assistantMsg);
      streamNode.wrap.remove();
      appendMessageNode('assistant', full);
      await loadConversations($("chatSearch").value.trim());
      const conv = getActiveConversation();
      if (conv) chatTitleEl.textContent = conv.title || 'Chat';
      scrollToBottom();
    } catch (e) {
      if (e.name === 'AbortError') {
        if (full) {
          streamNode.contentEl.innerHTML = renderMarkdown(full + "\n\n_[Stopped]_");
          streamNode.metaEl.textContent = 'Stopped';
          state.messages.push({ role: 'assistant', content: full + "\n\n_[Stopped]_" });
          streamNode.wrap.remove();
          appendMessageNode('assistant', full + "\n\n_[Stopped]_");
        } else {
          streamNode.wrap.remove();
        }
      } else {
        const msg = e.message || 'Something went wrong.';
        streamNode.contentEl.innerHTML = renderMarkdown(`⚠️ ${msg}`);
        streamNode.metaEl.textContent = 'Error';
        toast(msg, 'error');
        // restore attachments so user doesn't lose them
        if (attachmentsSent.length) { state.attachments = attachmentsSent; renderAttachments(); }
      }
    } finally {
      setStreaming(false);
      state.abortController = null;
      await refreshUsage();
    }
  }

  // ---------- Usage / settings / pass ----------
  function updateUsageUI(usage) {
    if (!usage) return;
    state.usage = usage;
    const tier = usage.tier || 'free';
    const isPro = tier === 'pro';
    const badge = $("tierBadge");
    const tierLabel = tier === 'pro' ? 'Pro Pass active' : (usage.authenticated ? 'Signed-in Free tier' : 'Guest tier');
    badge.textContent = tier === 'pro' ? 'Pro' : (usage.authenticated ? 'Free' : 'Guest');
    badge.className = `tier-badge ${isPro ? 'pro' : 'free'}`;
    $("sidebarTierBadge").textContent = badge.textContent;
    $("sidebarTierBadge").className = badge.className;
    $("usageLabel").textContent = tierLabel;
    const msgUsed = usage.used?.messages_24h || 0;
    const msgLimit = usage.limits?.messages_24h || (usage.authenticated ? 25 : 15);
    const upUsed = usage.used?.uploads_today || 0;
    const upLimit = usage.limits?.uploads_per_day ?? 3;
    $("msgUsageText").textContent = `${msgUsed} / ${msgLimit}`;
    $("uploadUsageText").textContent = `${upUsed} / ${upLimit}`;
    $("popoverUsage").textContent = `Messages ${msgUsed} / ${msgLimit} • Uploads ${upUsed} / ${upLimit}`;
    const msgPct = Math.min(100, (msgUsed / Math.max(1, msgLimit)) * 100);
    const upPct = Math.min(100, (upUsed / Math.max(1, upLimit)) * 100);
    const msgBar = $("msgBar");
    const upBar = $("uploadBar");
    msgBar.style.width = msgPct + '%';
    upBar.style.width = upPct + '%';
    msgBar.className = 'bar-fill' + (msgPct >= 100 ? ' danger' : msgPct >= 80 ? ' warn' : '');
    upBar.className = 'bar-fill' + (upPct >= 100 ? ' danger' : upPct >= 80 ? ' warn' : '');

    if (isPro) {
      $("usageNote").textContent = 'Pro Pass active. Screen Vision and higher limits are enabled.';
    } else {
      const rem = Math.max(0, msgLimit - msgUsed);
      $("usageNote").textContent = rem > 0 ? `${rem} messages left in your 24-hour window. Upgrade for Pro limits.` : 'Message limit reached. Upgrade to Fusync AI Pro Pass to continue.';
    }

    // Upgrade banner when quota exhausted
    const msgOut = usage.remaining?.messages_24h <= 0;
    const upOut = usage.remaining?.uploads_today <= 0;
    const banner = $("limitBanner");
    if (!isPro && (msgOut || upOut)) {
      banner.classList.remove('hidden');
      if (msgOut) {
        $("limitBannerTitle").textContent = `${usage.authenticated ? 'Free' : 'Guest'} message limit reached`;
        $("limitBannerMsg").textContent = `You have used all ${msgLimit} messages in your rolling 24-hour window. ${usage.authenticated ? 'Upgrade to Pro Pass for higher limits.' : 'Sign in to unlock 25 messages/day, 5 uploads/day, and image & file tools.'}`;
      } else {
        $("limitBannerTitle").textContent = 'Daily upload limit reached';
        $("limitBannerMsg").textContent = `You have used all ${upLimit} file/image uploads today. ${usage.authenticated ? 'Upgrade to Pro Pass for 50/day.' : 'Sign in for 5/day, or upgrade to Pro Pass for 50/day.'}`;
      }
    } else {
      banner.classList.add('hidden');
    }

    // Pass modal
    $("passTierBadge").textContent = isPro ? 'Pro' : 'Free';
    $("passTierBadge").className = `tier-badge ${isPro ? 'pro' : 'free'}`;
    $("passPlanName").textContent = isPro ? 'Fusync AI Pro Pass' : 'Fusync AI Free';
    $("passPlanDesc").textContent = isPro ? 'Pro Pass is active on this Fusync PC.' : 'Included with your Fusync All-in-One PC.';
    $("passMeta").innerHTML = isPro
      ? `Activated: ${escapeHtml(fmtTime(usage.pass?.activated_at))}<br>Expires: ${escapeHtml(fmtTime(usage.pass?.expires_at))}${usage.pass?.pass_key ? `<br>Key: ${escapeHtml(maskKey(usage.pass.pass_key))}` : ''}`
      : 'No Pro Pass is active on this device.';

    // suggestions visibility
    $("suggestions").style.display = state.messages.length ? 'none' : 'flex';
  }

  function maskKey(k) {
    if (!k) return '';
    if (k.length < 10) return k;
    return k.slice(0, 10) + '...' + k.slice(-4);
  }

  async function refreshUsage() {
    try {
      const data = await api('/api/usage');
      updateUsageUI(data.usage);
    } catch (e) { /* ignore */ }
  }

  async function loadSettings() {
    try {
      const data = await api('/api/settings');
      state.settings = data.settings || {};
      applySettingsToForm();
      updateProviderPillFromSettings();
    } catch (e) {
      console.error(e);
    }
  }

  function updateProviderPillFromSettings() {
    const m = (state.models || []).find(x => x.id === state.activeModel);
    if (m) setProviderPill(`${m.label}${m.configured ? '' : ' • add key'}`, '');
    else setProviderPill(`Provider: ${state.settings.primary_provider || 'openai'}`, '');
  }

  function applySettingsToForm() {
    const s = state.settings || {};
    $("settingPrimaryProvider").value = s.primary_provider || 'openai';
    $("settingOpenaiKey").value = s.openai_api_key || '';
    $("settingOpenaiModel").value = s.openai_model || 'gpt-4o-mini';
    $("settingGeminiKey").value = s.gemini_api_key || '';
    $("settingGeminiModel").value = s.gemini_model || 'gemini-1.5-flash';
    $("settingGroqKey").value = s.groq_api_key || '';
    $("settingGroqModel").value = s.groq_model || 'llama-3.1-8b-instant';
    $("settingOpenrouterKey").value = s.openrouter_api_key || '';
    $("settingOpenrouterModel").value = s.openrouter_model || 'openai/gpt-4o-mini';
    $("settingAnthropicKey").value = s.anthropic_api_key || '';
    $("settingAnthropicModel").value = s.anthropic_model || 'claude-3-5-haiku-latest';
    $("settingXaiKey").value = s.xai_api_key || '';
    $("settingXaiModel").value = s.xai_model || 'grok-3-mini';
    $("settingFreellmKey").value = s.freellmapi_key || '';
    $("settingFreellmModel").value = s.freellm_model || 'auto';
    $("settingLaunchStartup").checked = String(s.launch_on_startup).toLowerCase() === 'true';
    const keyStatus = (field) => {
      const el = $(field + 'KeyStatus');
      if (el) el.textContent = s[field + '_set'] ? 'Key active' : 'Not set';
    };
    ['openai', 'gemini', 'groq', 'openrouter', 'anthropic', 'xai', 'freellm'].forEach(keyStatus);
  }

  async function saveSettings() {
    const payload = {
      primary_provider: $("settingPrimaryProvider").value,
      openai_api_key: $("settingOpenaiKey").value.trim(),
      openai_model: $("settingOpenaiModel").value.trim() || 'gpt-4o-mini',
      gemini_api_key: $("settingGeminiKey").value.trim(),
      gemini_model: $("settingGeminiModel").value.trim() || 'gemini-1.5-flash',
      groq_api_key: $("settingGroqKey").value.trim(),
      groq_model: $("settingGroqModel").value.trim() || 'llama-3.1-8b-instant',
      openrouter_api_key: $("settingOpenrouterKey").value.trim(),
      openrouter_model: $("settingOpenrouterModel").value.trim() || 'openai/gpt-4o-mini',
      anthropic_api_key: $("settingAnthropicKey").value.trim(),
      anthropic_model: $("settingAnthropicModel").value.trim() || 'claude-3-5-haiku-latest',
      xai_api_key: $("settingXaiKey").value.trim(),
      xai_model: $("settingXaiModel").value.trim() || 'grok-3-mini',
      freellmapi_key: $("settingFreellmKey").value.trim(),
      freellm_model: $("settingFreellmModel").value.trim() || 'auto',
      launch_on_startup: $("settingLaunchStartup").checked ? 'true' : 'false',
    };
    $("settingsSaveStatus").textContent = 'Saving...';
    try {
      const data = await api('/api/settings', { method: 'POST', body: JSON.stringify(payload) });
      state.settings = { ...state.settings, ...payload, ...(data.settings || {}) };
      $("settingsSaveStatus").textContent = 'Settings saved.';
      toast('Settings saved.', 'success');
      await loadSettings(); // refresh masked statuses
      setTimeout(() => { $("settingsSaveStatus").textContent = ''; }, 2000);
    } catch (e) {
      $("settingsSaveStatus").textContent = 'Save failed.';
      toast(e.message || 'Failed to save settings', 'error');
    }
  }

  async function activatePass() {
    if (gateAuth('pass', activatePass)) return;
    const key = $("passKeyInput").value.trim();
    if (!key) { toast('Enter a pass key.', 'error'); return; }
    $("passActionStatus").textContent = 'Activating...';
    try {
      const data = await api('/api/pass/activate', { method: 'POST', body: JSON.stringify({ key }) });
      updateUsageUI(data.usage);
      await loadIdentity();
      $("passActionStatus").textContent = 'Pro Pass activated and linked to your Fusync Account.';
      $("passKeyInput").value = '';
      toast('Fusync AI Pro Pass activated!', 'success');
    } catch (e) {
      if (isAuthRequired(e)) { openAuthModal(e.data.reason, e.data.feature, activatePass); return; }
      $("passActionStatus").textContent = e.message || 'Activation failed.';
      toast(e.message || 'Activation failed', 'error');
    }
  }

  async function deactivatePass() {
    if (gateAuth('pass', deactivatePass)) return;
    if (!confirm('Remove Pro Pass from your Fusync Account and return to Free tier?')) return;
    try {
      const data = await api('/api/pass/deactivate', { method: 'POST', body: '{}' });
      updateUsageUI(data.usage);
      await loadIdentity();
      $("passActionStatus").textContent = 'Returned to Free tier.';
      toast('Returned to Free tier.', 'success');
    } catch (e) {
      if (isAuthRequired(e)) { openAuthModal(e.data.reason, e.data.feature, deactivatePass); return; }
      toast(e.message || 'Failed to remove pass', 'error');
    }
  }

  // ---------- Modal helpers ----------
  function openModal(id) { $(id).classList.add('show'); }
  function closeModal(id) {
    $(id).classList.remove('show');
    if (id === 'authModal') state.pendingAuthRetry = null;
  }
  function setupModalClosers() {
    document.querySelectorAll('[data-close-modal]').forEach(btn => {
      btn.addEventListener('click', () => closeModal(btn.getAttribute('data-close-modal')));
    });
    document.querySelectorAll('.modal-overlay').forEach(overlay => {
      overlay.addEventListener('click', (e) => {
        if (e.target === overlay) {
          if (overlay.id === 'confirmModal') closeConfirm(false);
          else if (overlay.id !== 'onboardingModal') closeModal(overlay.id);
        }
      });
    });
  }

  function openSettingsModal() { loadSettings().then(() => openModal('settingsModal')); }
  function openPassModal() { refreshUsage().then(() => openModal('passModal')); }
  async function syncChatHistory() {
    if (gateAuth('sync', syncChatHistory)) return;
    try {
      const data = await api('/api/sync/status', { method: 'POST', body: '{}' });
      if (data.usage) updateUsageUI(data.usage);
      toast(`Chat history synced to your Fusync Account (${data.migrated_conversations || 0} linked).`, 'success');
    } catch (e) {
      if (isAuthRequired(e)) { openAuthModal(e.data.reason, e.data.feature, syncChatHistory); return; }
      toast(e.message || 'Sync failed', 'error');
    }
  }

  function closeMobileSidebar() { $("sidebar").classList.remove('mobile-open'); }

  // ---------- Drag and drop ----------
  function setupDragDrop() {
    const target = document.querySelector('.composer');
    ['dragenter','dragover'].forEach(evt => {
      target.addEventListener(evt, (e) => { e.preventDefault(); e.stopPropagation(); target.style.borderColor = 'rgba(229,193,88,0.55)'; });
    });
    ['dragleave','drop'].forEach(evt => {
      target.addEventListener(evt, (e) => { e.preventDefault(); e.stopPropagation(); target.style.borderColor = ''; });
    });
    target.addEventListener('drop', async (e) => {
      const files = [...(e.dataTransfer?.files || [])];
      for (const f of files.slice(0, 3)) await handleFile(f);
    });
    // Also allow dropping anywhere on messages area
    messagesEl.addEventListener('dragover', (e) => { e.preventDefault(); });
    messagesEl.addEventListener('drop', async (e) => {
      e.preventDefault();
      const files = [...(e.dataTransfer?.files || [])];
      for (const f of files.slice(0, 3)) await handleFile(f);
    });
  }

  // ---------- Settings gear popover ----------
  function closeSettingsPopover() {
    $("sidebarSettingsMenu").classList.add('hidden');
    $("settingsGearBtn").setAttribute('aria-expanded', 'false');
  }

  function toggleSettingsPopover(force) {
    const menu = $("sidebarSettingsMenu");
    const shouldOpen = typeof force === 'boolean' ? force : menu.classList.contains('hidden');
    menu.classList.toggle('hidden', !shouldOpen);
    $("settingsGearBtn").setAttribute('aria-expanded', String(shouldOpen));
    if (shouldOpen) $("accountMenu").classList.add('hidden');
  }

  // ---------- Events ----------
  function bindEvents() {
    // Progressive Auth Gate
    $("profileBadge").addEventListener('click', (e) => {
      e.stopPropagation();
      $("accountMenu").classList.toggle('hidden');
      closeSettingsPopover();
    });
    document.addEventListener('click', (e) => {
      if (!e.target.closest('.account-wrap')) $("accountMenu").classList.add('hidden');
      if (!e.target.closest('#sidebarProfile')) closeSettingsPopover();
    });
    $("accountSignInBtn").addEventListener('click', () => { $("accountMenu").classList.add('hidden'); openAuthModal(); });
    $("accountSyncBtn").addEventListener('click', syncChatHistory);
    $("accountSignOutBtn").addEventListener('click', signOut);
    $("authTabLogin").addEventListener('click', () => setAuthMode('login'));
    $("authTabRegister").addEventListener('click', () => setAuthMode('register'));
    $("authForm").addEventListener('submit', submitAuth);
    $("googleSignInBtn").addEventListener('click', googleSignIn);

    // Gear popover & theme switcher
    $("settingsGearBtn").addEventListener('click', (e) => {
      e.stopPropagation();
      toggleSettingsPopover();
    });
    $("profileSummaryBtn").addEventListener('click', () => {
      if (!state.identity?.authenticated) openAuthModal();
      else toggleSettingsPopover(true);
    });
    document.querySelectorAll('.theme-option').forEach(btn => {
      btn.addEventListener('click', () => applyTheme(btn.dataset.theme || 'dark'));
    });
    $("menuManagePass").addEventListener('click', () => { closeSettingsPopover(); openPassModal(); });
    $("menuClearHistory").addEventListener('click', () => { closeSettingsPopover(); clearHistory(); });
    $("menuSignOut").addEventListener('click', () => { closeSettingsPopover(); signOut(); });

    // Model selector
    $("modelSelect").addEventListener('change', async (e) => {
      const model = e.target.value;
      state.activeModel = model;
      try {
        const data = await api('/api/models/select', { method: 'POST', body: JSON.stringify({ model }) });
        const m = state.models.find(x => x.id === model);
        setProviderPill(m ? `${m.label}${m.configured ? '' : ' • add key'}` : `Model: ${model}`, '');
      } catch (err) { toast(err.message || 'Could not select model', 'error'); }
    });

    $("newChatBtn").addEventListener('click', createNewChat);
    $("openPassFromUsage").addEventListener('click', openPassModal);
    $("limitUpgradeBtn").addEventListener('click', openPassModal);
    $("saveSettingsBtn").addEventListener('click', saveSettings);
    $("activatePassBtn").addEventListener('click', activatePass);
    $("deactivatePassBtn").addEventListener('click', deactivatePass);
    $("deleteChatBtn").addEventListener('click', deleteActiveChat);
    $("pinChatBtn").addEventListener('click', pinActiveChat);
    $("attachBtn").addEventListener('click', () => fileInput.click());
    fileInput.addEventListener('change', async (e) => { const f = e.target.files?.[0]; if (f) await handleFile(f); });
    $("screenBtn").addEventListener('click', captureScreen);

    sendBtn.addEventListener('click', sendMessage);
    promptInput.addEventListener('input', autoResizeTextarea);
    promptInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        sendMessage();
      }
    });

    $("chatSearch").addEventListener('input', (e) => {
      loadConversations(e.target.value.trim()).catch(console.error);
    });

    document.querySelectorAll('.suggestion').forEach(btn => {
      btn.addEventListener('click', () => {
        promptInput.value = btn.dataset.prompt || btn.textContent;
        autoResizeTextarea();
        promptInput.focus();
      });
    });

    // confirm modal
    $("confirmCancelBtn").addEventListener('click', () => closeConfirm(false));
    $("confirmOkBtn").addEventListener('click', () => closeConfirm(true));

    // onboarding
    $("onboardingStartBtn").addEventListener('click', async () => {
      closeModal('onboardingModal');
      try { await api('/api/settings', { method: 'POST', body: JSON.stringify({ onboarding_done: 'true' }) }); } catch {}
      promptInput.focus();
    });
    $("onboardingSettingsBtn").addEventListener('click', async () => {
      closeModal('onboardingModal');
      try { await api('/api/settings', { method: 'POST', body: JSON.stringify({ onboarding_done: 'true' }) }); } catch {}
      openSettingsModal();
    });

    // mobile sidebar
    $("mobileSidebarBtn").addEventListener('click', () => {
      $("sidebar").classList.toggle('mobile-open');
    });
    document.addEventListener('click', (e) => {
      const sidebar = $("sidebar");
      const btn = $("mobileSidebarBtn");
      if (window.innerWidth <= 860 && sidebar.classList.contains('mobile-open')) {
        if (!sidebar.contains(e.target) && !btn.contains(e.target)) sidebar.classList.remove('mobile-open');
      }
    });

    // keyboard shortcut: Ctrl+K focus search, Ctrl+N new chat
    document.addEventListener('keydown', (e) => {
      if (e.ctrlKey && e.key.toLowerCase() === 'k') { e.preventDefault(); $("chatSearch").focus(); }
      if (e.ctrlKey && e.key.toLowerCase() === 'n') { e.preventDefault(); createNewChat(); }
      if (e.key === 'Escape') {
        document.querySelectorAll('.modal-overlay.show').forEach(m => {
          if (m.id === 'confirmModal') closeConfirm(false);
          else if (m.id !== 'onboardingModal') closeModal(m.id);
        });
        closeSettingsPopover();
        $("accountMenu").classList.add('hidden');
        closeMobileSidebar();
      }
    });
  }

  // ---------- Init ----------
  async function init() {
    setupTheme();
    setupModalClosers();
    bindEvents();
    setupDragDrop();
    renderMessages();
    try {
      await handleGoogleReturn();
      await loadSeason();
      await loadIdentity();
      api('/api/auth/guest', { method: 'POST', body: '{}' }).catch(() => {});
      await loadSettings();
      await refreshUsage();
      await loadConversations();
      // Open most recent conversation if any
      if (state.conversations.length > 0) {
        await openConversation(state.conversations[0].id);
      } else {
        renderMessages();
      }
      // Onboarding
      if (String(state.settings.onboarding_done).toLowerCase() !== 'true') {
        openModal('onboardingModal');
      }
    } catch (e) {
      console.error('Init error', e);
      toast('Could not connect to Fusync AI local service. Make sure the backend is running.', 'error');
      renderMessages();
    }
  }

  // Expose a small hook for desktop shell (pywebview) to set mode
  window.FusyncUI = {
    focusPrompt: () => { try { promptInput.focus(); } catch {} },
    setDockMode: (mode) => { document.body.dataset.mode = mode; },
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
