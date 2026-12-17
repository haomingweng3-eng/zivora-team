// Runs before the installed renderer. Only the Orca loopback service receives API calls.
(() => {
  const service = document.querySelector('meta[name="orca-api"]').content || location.origin;
  const tokenKey = 'orca.next.token';
  const themeKey = 'orca.renderer.theme';
  const agents = new Map();
  const push = new Set();
  const accepted = new Map();
  const noncesByMessage = new Map();
  const pendingSends = new Map();
  const sendKey = (agentId, nonce) => JSON.stringify([account?.user?.id, agentId, nonce]);
  function rememberEcho(id, nonce) {
    if (!id || !nonce) return;
    noncesByMessage.set(id, nonce);
    if (noncesByMessage.size > 1024) noncesByMessage.delete(noncesByMessage.keys().next().value);
  }
  const fileNames = new Map();
  const pendingRequests = new Map();
  const retiredTitles = /^(?:new chat|新对话|桥接验收|QQ邮箱接管验收|对话体验验收|只读画面真实工作会话|网页联调助手|卧推讨论|bench(?:\b|-)|park bench\b|steer[ -]test|quiet-test|blockme|m1-test|policy-test|pathlib\s*(?:复现|复制)|(?:Python 文档研究|一句话了解我(?:的能力|能帮你什么))$|12306\s*(?:实测|Rail-Inflight Test)|高德地图实测)/i;
  const colors = {
    black: '#000000', brown: '#A27952', red: '#FF3E51', orange: '#FF781C',
    yellow: '#FFAF38', lemon: '#FFD400', green: '#00C972', cyan: '#1CC3B0',
    blue: '#2A92FE', violet: '#A97EFE', magenta: '#FF5EB1', gray: '#959595',
  };
  const nativeColors = new Map(Object.entries(colors).map(([name, hex]) => [hex, name]));
  for (const [name, aliases] of Object.entries({
    black: ['#FFFFFF'], brown: ['#855C36'], red: ['#E02135', '#FB7185'],
    orange: ['#FF6700'], yellow: ['#FF9800', '#FDBA74'], lemon: ['#FACC15'],
    green: ['#009957', '#A3E635', '#4ADE80'], cyan: ['#00A592', '#2DD4BF'],
    blue: ['#0E74E0', '#76A9FA', '#38BDF8'], violet: ['#804EE0', '#A78BFA', '#818CF8'],
    magenta: ['#E02A88', '#F472B6'], gray: ['#777777', '#94A3B8'],
  })) {
    for (const hex of aliases) nativeColors.set(hex, name);
  }
  const legacyShapes = new Map([
    ['orb', 'blob'], ['diamond', 'square'], ['hexagon', 'hex'],
    ['drop', 'teardrop'], ['spark', 'sparkle'], ['circle', 'blob'],
  ]);
  const handset = sessionStorage.getItem('zivora.handset');
  const mobileView = () => !!handset || matchMedia('(max-width:640px)').matches;
  // The paired phone supplies a per-tab identity. Restore it before the very first request.
  let token = sessionStorage.getItem(tokenKey);
  if (!token) {
    try {
      token = localStorage.getItem('orca.cached.token');
      if (token) sessionStorage.setItem(tokenKey, token);
    } catch {}
  }
  let account;
  let getSession;
  let watched, selectedAgentId;
  let selectedHandoff;
  let firstChat;
  let initialSelection = false;
  let notifications, accountRetry, checkingAccount = false, accountDelay = 800;
  function retryAccount() {
    if (accountRetry || checkingAccount || document.hidden) return;
    accountRetry = setTimeout(() => { accountRetry = null; restoreAccount(); }, accountDelay);
    accountDelay = Math.min(30000, accountDelay * 2);
  }
  async function restoreAccount() {
    if (!account || checkingAccount || document.hidden || notifications?.readyState !== EventSource.CLOSED) return;
    clearTimeout(accountRetry);
    accountRetry = null;
    checkingAccount = true;
    try {
      // EventSource conceals the HTTP status. Never loop on an expired or replaced pairing.
      const response = await request('/api/me');
      if (response.status === 401 || response.status === 403) return;
      if (!response.ok) throw new Error('Account unavailable');
      if ((await response.json()).user?.id !== account.user.id) return;
      notifications = null;
      subscribeAccount();
    } catch {
      checkingAccount = false;
      retryAccount();
    } finally { checkingAccount = false; }
  }
  document.addEventListener('visibilitychange', restoreAccount);
  window.addEventListener('online', restoreAccount);
  window.addEventListener('pageshow', restoreAccount);
  function subscribeAccount() {
    if (notifications) return;
    const endpoint = url('/api/events');
    endpoint.searchParams.set('token', token);
    const cursorKey = 'orca.events.cursor.' + account.user.id;
    const cursor = sessionStorage.getItem(cursorKey);
    if (cursor) endpoint.searchParams.set('after', cursor);
    const source = notifications = new EventSource(endpoint);
    source.onopen = () => { if (notifications === source) accountDelay = 800; };
    source.onerror = () => {
      // CONNECTING already has a native retry with Last-Event-ID.
      if (notifications === source && source.readyState === EventSource.CLOSED) retryAccount();
    };
    source.onmessage = async event => {
      if (notifications !== source) return;
      const { type, chat_id } = JSON.parse(event.data);
      if (event.lastEventId) sessionStorage.setItem(cursorKey, event.lastEventId);
      if (type === 'task-stopped' && watched?.chatId === chat_id) {
        // A different turn may already be active when this notification is replayed.
        await reconcileActivity(watched);
      }
      if (type === 'chats' || type === 'hello') {
        try {
          acknowledgeVisible(watched);
          const updated = await roster();
          publish('agents', { agents: updated, activeAgentId: watched?.agentId ?? null });
        } catch (error) { console.info('[orca] unread:', error.message); }
      }
      if (type === 'activity' && watched) {
        const { agentId } = watched;
        try {
          const automations = await getAgentAutomations({ id: agentId });
          if (watched?.agentId === agentId) publish('agents-automation', { agentId, automations });
        } catch (error) { console.info('[orca] automations:', error.message); }
      }
      if (type === 'activity' || type === 'device') document.dispatchEvent(new Event('orca-' + type));
    };
  }

  function url(path) {
    if (!path.startsWith('/api/')) throw new Error('Invalid Orca API path');
    return new URL(path, service);
  }

  async function request(path, method = 'GET', body) {
    const headers = new Headers();
    if (token) headers.set('Authorization', 'Bearer ' + token);
    // Device-bound operations include subroutes such as /schedules/plan.
    if (handset && /^\/api\/(?:chats|handset|schedules)(?:[/?]|$)/.test(path)) {
      headers.set('X-Zivora-Phone', handset);
    }
    if (body != null && !(body instanceof FormData)) headers.set('Content-Type', 'application/json');
    return fetch(url(path), { method, headers, signal: AbortSignal.timeout(25000),
      body: body instanceof FormData ? body : JSON.stringify(body) });
  }

  function showConnectionError(error) {
    if (account || document.getElementById('z-connection')) return;
    const panel = document.createElement('main');
    panel.id = 'z-connection';
    panel.style.cssText = 'position:fixed;inset:0;display:grid;place-content:center;text-align:center;padding:24px;background:Canvas;color:CanvasText;color-scheme:light dark;font:16px/1.6 system-ui;z-index:2147483647';
    const heading = document.createElement('strong');
    heading.textContent = '知意而行 · Zivora';
    const message = document.createElement('p');
    message.textContent = error?.name === 'NotAllowedError'
      ? (handset ? '连接已过期，请返回手机设置页重新配对。' : '连接已过期，请重新打开你的工作区。')
      : '暂时连不上工作区，稍后再试。';
    const retry = document.createElement('button');
    retry.textContent = '重新连接';
    retry.style.cssText = 'background:#1572d4;color:white;font:inherit;min-height:48px;border-radius:24px;border:0;padding:0 24px;justify-self:center;cursor:pointer';
    retry.onclick = () => location.reload();
    panel.append(heading, message, retry);
    document.body.append(panel);
    for (const id of ['root', 'sand-boot-shell']) {
      document.getElementById(id)?.style.setProperty('display', 'none', 'important');
    }
    retry.focus();
  }

  function session() {
    return getSession ??= (async () => {
      let response = token && await request('/api/me');
      if (response?.status === 401) {
        throw new DOMException('连接已过期', 'NotAllowedError');
      }
      if (!response) {
        response = await request('/api/auth/demo', 'POST');
        if (!response.ok) throw new Error('Orca account is unavailable');
        const login = await response.json();
        token = login.token;
        sessionStorage.setItem(tokenKey, token);
        try { localStorage.setItem('orca.cached.token', token); } catch {}
        response = await request('/api/me');
      }
      if (!response.ok) throw new Error('Orca account is unavailable');
      account = await response.json();
      const panel = document.getElementById('z-connection');
      if (panel) {
        panel.remove();
        for (const id of ['root', 'sand-boot-shell']) {
          document.getElementById(id)?.style.removeProperty('display');
        }
      }
      subscribeAccount();
      return account;
    })().catch(error => { getSession = undefined; throw error; });
  }

  // 读请求带重试：原版对转录/侧栏/画布 store 这类读取都有 3~7 次退避重试，
  // 只有写操作才不重试（写靠幂等键）。这里复现同一条原则。
  const NETWORK_RETRY = (method) => (method ?? 'GET') === 'GET';
  async function withRetry(fn, attempts = 3, initialMs = 400) {
    let wait = initialMs;
    let last;
    for (let i = 0; i < attempts; i++) {
      try {
        return await fn();
      } catch (error) {
        last = error;
        if (i === attempts - 1) break;
        await new Promise(resolve => setTimeout(resolve, wait));
        wait = Math.min(wait * 2, 2500);
      }
    }
    throw last;
  }

  async function json(path, method, body) {
    await session();
    const call = async () => {
      const response = await request(path, method, body);
      if (!response.ok) {
        const error = new Error(`Orca ${method ?? 'GET'} failed (${response.status})`);
        error.status = response.status;
        throw error;
      }
      return response.json();
    };
    return NETWORK_RETRY(method) ? withRetry(call, 3, 400) : call();
  }

  // Same nonce after renderer reload => same submission in this session.
  async function receiptId(nonce) {
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(nonce));
    return Array.from(new Uint8Array(digest, 0, 16), v => v.toString(16).padStart(2, '0')).join('');
  }

  const chatPath = id => '/api/chats/' + encodeURIComponent(id);
  function choice(value) {
    return typeof value === 'string' ? value : value?.name ?? value?.kind;
  }

  function profile(args) {
    const shape = choice(args.avatarShape ?? args.look?.shape);
    const color = choice(args.avatarColor ?? args.look?.color);
    return {
      ...(args.name && { name: args.name }),
      ...(shape && { shape: legacyShapes.get(shape) ?? shape }),
      ...(color && { color: colors[color] ?? color }),
      ...(typeof args.description === 'string' && { instructions: args.description, specialty: args.description.slice(0, 180) }),
    };
  }

  function toAgent(id, name, chat, bot) {
    const avatarColor = nativeColors.get(bot?.color?.toUpperCase()) ?? 'blue';
    const shape = bot?.shape ?? 'blob';
    const avatarShape = legacyShapes.get(shape) ?? shape;
    agents.set(id, { chat, bot });
    if (chat?.proactive_unread && chat?.activity !== 'running' && watched?.chatId !== chat?.id) sleepingAgents.add(id); else if (!chat?.proactive_unread) sleepingAgents.delete(id);
    queueMicrotask(syncSidebarSleeping);
    // 字段集合对齐原版 roster 行（35 个，见 SAMPLE_roster_and_journal.json）。
    // 我们没有服务端存储概念，path/voiceId 等按原版语义给默认值。
    const rawPreview = typeof chat?.preview === 'string' ? chat.preview : '';
    const lastText = /^PASS$/i.test(rawPreview.trim()) ? '' : rawPreview;
    const updatedAtMs = (chat?.updated_at ?? Date.now() / 1000) * 1000;
    const createdAtMs = (chat?.created_at ?? Date.now() / 1000) * 1000;
    return { id, agentId: id, name, title: bot?.title ?? '', description: bot?.instructions ?? '',
      avatarShape, avatarColor, avatarPhoto: null, avatarVersion: null,
      harness: 'temporal', role: null, origin: 'user', visibility: 'owner', isGroup: chat?.is_group === true,
      memberIds: Array.isArray(chat?.member_ids) ? chat.member_ids : [], viewerIsOwner: true, hasUnread: chat?.proactive_unread === true,
      path: `/home/box/sand-data/agents/${id}/store.db`,
      ...(lastText ? { lastEntry: { kind: 'text', text: lastText,
        sessionPreview: { kind: 'message_text', text: lastText } } } : {}),
      unreadCount: chat?.proactive_unread ? 1 : 0, unreadThreadCount: 0,
      awaitingUserResponse: null,
      ...(watched?.agentId === id ? watched.live : {}),
      notificationsEnabled: false, notifyOnUpdatesEnabled: true, notifyOnlyMe: false,
      isHiddenFromSidebar: false, isRemovedFromSidebar: false,
      voiceId: null, voiceSpeed: 1, voiceLanguage: 'auto',
      lastActivityAt: chat?.updated_at ? updatedAtMs : 0, localActivityAt: updatedAtMs,
      lastViewedAt: (watched?.chatId === chat?.id ? watched?.viewBoundary : null) ??
        (chat?.proactive_unread ? (chat.unread_since || chat.updated_at) * 1000 - 1 : updatedAtMs),
      createdAtMs, updatedAtMs };
  }

  async function roster() {
    const [{ bots }, { chats }] = await Promise.all([json('/api/bots'), json('/api/chats')]);
    const included = new Set(chats.map(chat => chat.bot_id));
    const named = chats.filter(chat => chat.title?.trim() && !retiredTitles.test(chat.title));
    const params = new URLSearchParams(location.search);
    const resume = params.get('chat') || params.get('appearance') ||
      (handset && localStorage.getItem('zivora.active.'+account.user.id));
    // Keep the restored chat and new reports reachable even when the sidebar is virtualized.
    const visible = named.sort((a,b) =>
      Number(b.id===resume && !initialSelection) - Number(a.id===resume && !initialSelection) ||
      Number(b.proactive_unread) - Number(a.proactive_unread) ||
      b.updated_at - a.updated_at);
    firstChat = visible.find(chat=>chat.id===resume) ?? visible.find(chat => chat.preview && !chat.bot_id?.startsWith('bot_guide_') && !chat.preview.startsWith('You: ')) ??
      visible.find(chat => chat.preview) ?? visible[0];
    const rows = [
      ...visible.map(chat => toAgent(chat.id, chat.title, chat, bots.find(bot => bot.id === chat.bot_id))),
      ...bots.filter(bot => !included.has(bot.id) && !retiredTitles.test(bot.name))
        .map(bot => toAgent(bot.id, bot.name, null, bot)),
    ];
    if (new URLSearchParams(location.search).has('debug')) window.__orcaRoster = rows;
    return rows;
  }

  const presentWorkspace = new MutationObserver(() => {
    if (initialSelection || !firstChat) return;
    const title = document.querySelector('button[aria-label="查看对话详情"]');
    const urlParams = new URLSearchParams(location.search);
    if (!title || ((urlParams.has("chat") || urlParams.has("appearance")) && document.querySelector('[data-agent-id][aria-current="page"]')?.dataset.agentId!==firstChat.id)) {
      const row = document.querySelector('.sand-agent-item[data-agent-id="'+CSS.escape(firstChat.id)+'"]')
        ?? document.querySelector('.sand-agent-item[data-agent-id]');
      row?.click();
      return;
    }
    initialSelection = true;
    presentWorkspace.disconnect();
    if (mobileView()) requestAnimationFrame(verifyVisibleTurn);
  });
  presentWorkspace.observe(document.documentElement, { childList: true, subtree: true });

  function cardWidget(card) {
    return {
      prompt: card.title || '需要你确认',
      options: (card.actions ?? []).map(action => ({ label: action.label, value: action.id })),
      multiSelect: false,
      allowCustom: false,
      helpText: (card.fields ?? []).map(field => `${field.label}：${field.value}`).join('\n').slice(0, 1200),
      card,
    };
  }

  if (typeof window !== 'undefined') {
    window.__orcaDebug = {
      pending: () => [...pendingRequests.entries()].map(([id, item]) => ({
        id, chatId: item.chatId, type: item.request?.type,
        options: (item.request?.data?.options ?? []).map(o => o?.label),
        multi: item.request?.data?.multi_select === true,
      })),

      respond: (entryId, value) => {
        const pending = pendingRequests.get(entryId);
        const agentId = [...agents.entries()].find(([, entry]) => entry?.chat?.id === pending?.chatId)?.[0];
        return rpc.respondToWidget({ agentId, entryId, value });
      },
    };
  }

  function choiceSteps(steps) {
    return steps.map(s => ({
      prompt:s.question, options:s.options.map(label=>({label,value:label})),
      multiSelect:s.multi_select ?? s.multi, allowCustom:true,
    }));
  }

  function choicePicks(steps, value) {
    // The desktop widget submits a block per question, headed by its prompt.
    const blocks = String(value).split('\n\n');
    if (blocks.length !== steps.length) return null;
    const picks = blocks.map((block, i) => {
      const [question, ...values] = block.split('\n');
      return question === steps[i].question ? values.map(s => s.trim()).filter(Boolean) : null;
    });
    return picks.every(Array.isArray) ? picks : null;
  }

  function requestEntry(request, chatId) {
    const { id, type, data, sensitive } = request;
    if (!['Approval', 'AskUser', 'Takeover', 'AskForm'].includes(type)) return;
    if (sensitive && type !== 'AskForm') return;
    const body = data ?? {};
    if (new URLSearchParams(location.search).has('debug'))
      console.info('[orca] request', type, JSON.stringify({ keys: Object.keys(body), kind: body.kind }));
    if (type === 'AskForm') {
      pendingRequests.set(id, { request, chatId, remember: false, card: null });
      return { kind: 'send-message', id, timestampMs: (request.created_at || Date.now() / 1000) * 1000,
        requestId: id, message: { type: 'user-form', formRequest: {
          secureValues: true, title: body.title || '需要填写', instruction: body.instruction || '',
          reason: '', domains: [],
          fields: (body.fields ?? []).map(field => ({ id: field.id, label: field.label,
            type: field.type || 'text', required: field.required !== false, secret: field.secret === true,
            ...(field.default_value != null && field.default_value !== '' && { defaultValue: field.default_value }) })),
        } } };
    }
    const card = request.card ?? (body.card && typeof body.card === 'object' ? body.card : null);
    const command = body.detail?.['执行命令'];
    // Mac 本机文件访问走原版的 local-tool-permission（载荷见 SAMPLE_approval_cards.json）。
    const reqKind = body.kind || body.detail?.kind || body.resource?.kind || '';
    if (type === 'Approval' && (reqKind === 'mac_file' || body.machine_id || body.machineId)) {
      pendingRequests.set(id, { request, chatId, remember: false, card: null });
      const target = body.resource?.path || body.detail?.['文件'] || body.detail?.['路径'] || body.detail?.['执行命令'] || '';
      return { kind: 'send-message', id, timestampMs: (request.created_at || Date.now() / 1000) * 1000,
        requestId: id, message: { type: 'local-tool-permission', ask: {
          requestId: id, action: reqKind === 'mac_file' ? 'read-file' : 'run-command',
          target: String(target), machineId: body.machine_id || body.machineId || 'local-mac',
          status: 'pending',
        } } };
    }
    // 有 shell 命令的审批，按原版用 auto-review-approval 渲染（载荷见 SAMPLE_approval_cards.json）。
    // 渲染层的允/拒按钮会走 ResolveGrokBotAutoReviewApproval，preload 已接到 respondToRequest。
    if (type === 'Approval' && !card && typeof command === 'string' && command.trim()) {
      pendingRequests.set(id, { request, chatId, remember: false, card: null });
      const firstLine = command.split('\n').find(line => line.trim()) ?? command;
      return { kind: 'send-message', id, timestampMs: (request.created_at || Date.now() / 1000) * 1000,
        requestId: id, message: { type: 'auto-review-approval', approval: {
          requestId: id, surface: 'box_shell',
          summary: body.title || body.question || '需要批准一条命令',
          summaryCopy: { kind: 'shell', params: { surface: 'box_shell', description: firstLine.trim().slice(0, 160) } },
          reason: body.detail?.['原因'] || body.reason || '',
          cautionNote: 'security_settings', status: 'pending', command,
        } } };
    }
    const remember = !card && type === 'Approval' && body.detail?.remember_allowed === true && typeof command === 'string';
    const options = card ? (request.widget?.options ?? cardWidget(card).options) : type === 'Approval' ? [
      { label: '拒绝', value: 'deny' }, { label: '仅本次允许', value: 'once' },
      ...(remember ? [{ label: '始终允许此命令', value: 'always' }] : []),
    ] : type === 'Takeover' ? [
      { label: '已完成接管', value: 'done' }, { label: '取消', value: 'cancel' },
    ] : body.options ?? [];
    pendingRequests.set(id, { request, chatId, remember, card });
    let widget = request.widget ?? (card ? cardWidget(card) : null);
    if (type === 'AskUser' && body.steps?.length > 1) {
      const steps = choiceSteps(body.steps);
      widget = {...steps[0], steps};
    }
    if (type === 'Takeover' && body.target === 'browser') {
      const host = URL.parse(body.url)?.hostname;
      widget = { ...widget, prompt: host || '工作电脑', helpText: body.reason,
        options: [{label:'打开工作电脑',value:'open'}, {label:'取消接管',value:'cancel'}] };
    }
    return { kind: 'send-message', id, timestampMs: (request.created_at || Date.now() / 1000) * 1000,
      requestId: id, message: { type: 'widget', widget: widget ? { ...widget, card: card ?? widget.card } : {
        prompt: body.question || body.title || '需要你确认', options,
        ...(typeof command === 'string' && { helpText: command }),
        multiSelect: body.multi_select === true, allowCustom: type === 'AskUser' && body.allow_other === true,
      } } };
  }

  function fileEntry(file, timestampMs, entryId = file.id) {
    const path = filePath(file);
    fileNames.set(path, file.name);
    // 原版 attachment 的载荷是 {url, file_name, source_path, alt}（见 SAMPLE_transcript_schema.json）
    return { kind: 'send-message', id: 'file-' + entryId, timestampMs,
      message: { type: 'attachment', url: path, file_name: file.name,
        source_path: path, alt: file.name } };
  }

  function workSteps(messages) {
    const turns=new Map();
    let segment='';
    for(const m of messages) {
      // A mid-task correction starts a new visible exchange, even within the same SDK turn.
      if(m.role==='user' && !m.superseded) segment=m.id;
      if (!m.turn_id || m.superseded || m.role!=='assistant' || m.status!=='completed' || m.error || !m.text || m.proactive) continue;
      if(m.stop_reason==='tool_use' && m.tool_calls?.length) {
        const key=m.turn_id+'/'+segment;
        if(!turns.has(key)) turns.set(key,[]);
        turns.get(key).push(m);
      }
    }
    return turns;
  }
  // Fold successful reports only after a final reply. Keep delivered files accessible.
  // A steering message can share its SDK turn with several earlier assignments.
  function reportGroups(messages) {
    const byTurn = new Map(), requests = new Map(), groups = new Map(), folded = new Set();
    const prompts = new Set();
    let latestUser;
    for (const m of messages) {
      if (m.superseded) continue;
      if (m.role === 'user') {
        latestUser = m.id;
        prompts.add(m.id);
      }
      const parent = m.room_request_id;
      if (m.room_completed && prompts.has(parent) && parent !== latestUser &&
          m.text && !m.error && !m.room_blocked_request && !m.files?.length) {
        const key = 'room:' + parent;
        if (!groups.has(key)) groups.set(key, {anchor:parent, reports:[[]], versions:[parent], room:true});
        groups.get(key).reports[0].push(m);
        folded.add(m.id);
        continue;
      }
      if (m.role === 'user' && m.turn_id) {
        byTurn.set(m.id, m.turn_id);
        if(!requests.has(m.turn_id))requests.set(m.turn_id,[]);
        requests.get(m.turn_id).push(m.id);
      } else if (m.foldable_report && m.text && byTurn.has(m.request_message_id)) {
        const turn = byTurn.get(m.request_message_id);
        if (!groups.has(turn)) groups.set(turn, { batches: new Map() });
        const batches = groups.get(turn).batches;
        if (!batches.has(m.request_message_id)) batches.set(m.request_message_id, []);
        batches.get(m.request_message_id).push(m);
      } else if (m.role === 'assistant' && !m.proactive && m.text && !m.error &&
                 m.status === 'completed' && ['stop','end_turn'].includes(m.stop_reason) && groups.has(m.turn_id)) {
        const group = groups.get(m.turn_id);
        group.anchor = m.id;
        const order = requests.get(m.turn_id);
        group.reports = order.filter(id=>group.batches.has(id)).map(id=>group.batches.get(id).slice());
        group.versions = order.slice();
        for (const batch of group.reports) for (const report of batch) folded.add(report.id);
      }
    }
    return { folded, groups };
  }

  function roomBlockers(messages) {
    const blockedRooms = new Map();
    for (const m of messages) {
      if (!m.room_blocked_request || !m.author || !m.text || m.superseded || m.files?.length) continue;
      const key = JSON.stringify([m.room_blocked_request, m.text, m.request_message_id || null]);
      if (!blockedRooms.has(key)) blockedRooms.set(key, []);
      blockedRooms.get(key).push(m);
    }
    return blockedRooms;
  }

  function transcript(snapshot, artifacts) {
    const grouped=workSteps(snapshot.messages ?? []);
    const reports=reportGroups(snapshot.messages ?? []);
    const latestDraft = new Map();
    for (const m of snapshot.messages ?? []) {
      if (m.kind === 'openmuse.email_draft' && m.data?.groupId) latestDraft.set(m.data.groupId, m.id);
    }
    // Only identical, result-free blockers for the same room request can share a line.
    const blockedRooms = roomBlockers(snapshot.messages ?? []);
    const sharedBlockers = new Map();
    for (const batch of blockedRooms.values()) {
      if (batch.length < 2) continue;
      sharedBlockers.set(batch[0].id, batch.map(m => m.author).join('、'));
      for (const extra of batch.slice(1)) reports.folded.add(extra.id);
    }
    const folded=new Set([...grouped.values()].flatMap(steps=>steps.slice(1,-1).map(m=>m.id)));
    const entries = [];
    const seen = new Set();
    const pageTurns = new Set();
    const byFile = new Map(artifacts.map(f=>[f.id,f]));
    const reportFiles = new Map();
    for(const group of reports.groups.values()){
      if(!group.anchor)continue;
      const files=group.reports.flat().flatMap(m=>m.files??[]);
      const replaced=new Set(files.map(f=>byFile.get(f.id)?.parent_id??f.parent_id).filter(Boolean));
      // A coordinator may already have published a byte-identical revision of the same peer output.
      for(const revision of artifacts){
        if(!revision.digest || !files.some(f=>f.id===revision.parent_id))continue;
        replaced.add(revision.parent_id);
        for(const f of files){
          const peer=byFile.get(f.id);
          if(peer && peer.id!==revision.id && peer.name===byFile.get(revision.parent_id)?.name &&
              peer.digest===revision.digest && peer.mime===revision.mime)replaced.add(f.id);
        }
      }
      for(const f of files)if(replaced.has(f.id))seen.add(f.id);
      reportFiles.set(group.anchor,files);
    }
    const attach = (file, time, messageId) => {
      if (!file?.id || !file.name) return;
      const page = /^page_[a-f0-9]+$/.test(file.id);
      if (seen.has(file.id) && !(page && messageId)) return;
      if (page && !file.name.endsWith('.html')) file = {...file, name:file.name+'.html'};
      seen.add(file.id);
      entries.push(fileEntry(file, time, page && messageId ? messageId : file.id));
    };
    for (const message of snapshot.messages ?? []) {
      if (message.superseded || reports.folded.has(message.id)) continue;
      const timestampMs = (message.created_at ?? Date.now() / 1000) * 1000;
      if (message.kind === 'openmuse.choice' && message.data?.skipped) {
        entries.push({kind:'send-message', id:message.id, timestampMs, widgetDismissed:true,
          message:{type:'widget',widget:{prompt:message.data.question,options:[]}}});
        continue;
      }
      if (message.kind === 'openmuse.choice' && message.data?.steps?.length > 1) {
        const steps = choiceSteps(message.data.steps);
        entries.push({kind:'send-message', id:message.id, timestampMs,
          respondedValue:message.data.steps.map(s=>[s.question,...s.answers].join('\n')).join('\n\n'),
          message:{type:'widget',widget:{...steps[0],steps}}});
        continue;
      }
      if (message.kind === 'openmuse.choice' && message.data?.answers?.length) {
        const {question, options, answers} = message.data;
        // Completed widgets render a single label, even for multi-select.
        const selected = answers[0];
        if (answers.length>1) {
          entries.push({kind:'send-message',id:message.id,timestampMs,
            message:{type:'text',content:question+'\n'+answers.map(label=>'✓ '+label).join('\n')}});
          continue;
        }
        entries.push({kind: 'send-message', id: message.id, timestampMs,
          respondedValue: selected,
          message: {type: 'widget', widget: {prompt: question, multiSelect: false,
            options: options.map(label => ({label, value: label}))}}});
        continue;
      }
      if (message.kind === 'openmuse.email_draft' && message.data?.draft) {
        const data = message.data;
        if (data.groupId && latestDraft.get(data.groupId) !== message.id && data.status === 'editable') continue;
        const status = data.status && data.status !== 'editable' ? data.status : undefined;
        entries.push({ kind: 'send-message', id: message.id, timestampMs,
          message: { type: 'email-draft', draft: data.draft, groupId: data.groupId },
          draftRoute: data.route, draftRouteVerified: data.verified,
          ...(status && { draftSendState: status }),
          ...(data.result && { draftSendResult: data.result }) });
        continue;
      }
      if (message.kind === 'openmuse.schedule_card' && message.data?.blocks?.length) {
        window.__zivoraSchedules ??= new Map();
        window.__zivoraSchedules.set(message.id, message.data);
        entries.push({ kind: 'send-message', id: message.id, timestampMs,
          message: { type: 'text', content: 'zivora-schedule://' + message.id } });
        continue;
      }
      if (message.kind === 'openmuse.comparison' && message.data?.options?.length) {
        entries.push({ kind: 'send-message', id: message.id, timestampMs,
          message: { type: 'text', content: message.data.title } });
        continue;
      }
      if (message.kind === 'openmuse.collection') {
        entries.push({ kind: 'send-message', id: message.id, timestampMs,
          message: { type: 'text', content: '芝加哥艺术博物馆 · 开放馆藏' } });
        continue;
      }
      if (message.kind === 'openmuse.richcard' && message.data?.content && message.data?.cards) {
        const cardsObj = message.data.cards;
        for (const it of (cardsObj?.items || [])) {
          const c = it?.card;
          if (c?.kind === 'shopping' && Array.isArray(c.products)) {
            c.followUps ??= [];
            for (const p of c.products) {
              p.images ??= []; p.specs ??= []; p.reasons ??= []; p.variants ??= [];
            }
          }
        }
        entries.push({ kind: 'send-message', id: message.id, timestampMs,
          message: { type: 'text', content: message.data.content, cards: cardsObj } });
        continue;
      }
      if (!folded.has(message.id) && message.text && ['user', 'assistant'].includes(message.role)) {
        if (message.role === 'assistant' && message.status === 'completed' && !message.error) {
          entries.push({ kind: 'send-message', id: message.id, timestampMs,
            message: { type: 'text', content: sharedBlockers.has(message.id)
              ? sharedBlockers.get(message.id) + '暂时无法继续。' + message.text : (message.earlier_request ? '按此前要求 · ' : '') + message.text },
            ...(!sharedBlockers.has(message.id) && message.proactive && message.author && !message.id?.startsWith("summary_") && { author: { kind: 'agent', id: 'peer:' + message.author, name: message.author } }) });
        } else {
          const clientNonce = noncesByMessage.get(message.id);
          entries.push({ kind: 'message', id: message.id, role: message.role, content: message.text, timestampMs,
            ...(message.role === 'assistant' && message.status === 'in_progress' && { streaming: true }),
            ...(clientNonce && { clientNonce }) });
        }
      }
      if (message.kind === 'openmuse.file') {
        if (message.data?.id?.startsWith('page_') && message.turn_id) {
          const key = message.turn_id + '/' + message.data.id;
          if (pageTurns.has(key)) continue;
          pageTurns.add(key);
        }
        attach(message.data, timestampMs, message.id);
      }
      // A user can explicitly refer to a previously delivered snapshot again.
      const userAttachment = file => {
        if (message.role === 'user' && file?.id && file.name && seen.has(file.id))
          entries.push(fileEntry(file, timestampMs, message.id + '-' + file.id));
        else attach(file, timestampMs);
      };
      for (const file of message.files ?? []) userAttachment(file);
      for (const f of reportFiles.get(message.id) ?? []) attach(byFile.get(f.id)??f, timestampMs+1);
      for (const image of message.images ?? []) userAttachment({ id: image.id, name: '图片.' + (image.mime?.split('/')[1] ?? 'png') });
    }
    for (const file of artifacts) attach(file, (file.created_at ?? Date.now() / 1000) * 1000);
    for (const request of snapshot.requests ?? []) {
      const entry = requestEntry(request, snapshot.chatId ?? snapshot.chat?.id);
      if (entry) entries.push(entry);
    }
    entries.sort((a, b) => a.timestampMs - b.timestampMs);
    return { entries: entries.map((entry, index) => ({ ...entry, seq: index + 1 })), nextBeforeSeq: null };
  }

  async function openStream(id, current) {
    await session();
    if (current && current !== watched) return null;
    const endpoint = url(chatPath(id) + '/stream');
    endpoint.searchParams.set('token', token);
    return new EventSource(endpoint);
  }

  async function readTranscript(id, artifacts) {
    if (!id) return { entries: [], nextBeforeSeq: null };
    if (watched?.chatId === id) return watched.ready ? currentTranscript(watched) : watched.initial;
    const source = await openStream(id);
    return new Promise((resolve, reject) => {
      source.onmessage = event => {
        const data = JSON.parse(event.data);
        if (data.type === 'snapshot') {
          source.close();
          resolve(transcript(data, artifacts));
        }
      };
      source.onerror = () => { source.close(); reject(new Error('Orca conversation stream disconnected')); };
    });
  }

  function publish(family, payload) {
    for (const listener of push) listener({ kind: 'event', family, payload });
  }

  async function computerStatus({ id, agentId = id }) {
    const chat = agents.get(agentId)?.chat;
    const status = chat ? await json('/api/control/status/' + encodeURIComponent(chat.id)) : { available: false, browser: 'unavailable' };
    const screen = new URL('/orca-screen', location.origin);
    screen.searchParams.set('agent', agentId);
    return { agentId, state: status.available ? 'running' : 'absent', browserState: status.browser,
      vncUrl: status.available ? screen.href : null };
  }

  // The native desktop loader expects an on-demand cloud device. A paired
  // workstation can be offline indefinitely, so keep the conversation visible.
  const allowedOpen = new WeakSet();
  let preview;
  function closePreview() {
    if (!preview) return;
    const {panel,button}=preview;
    preview=null;
    button.removeAttribute('aria-expanded');
    panel.remove();
  }
  function previewComputer(button,agentId,url,expand) {
    const panel=document.createElement('aside');
    panel.className='z-workspace';
    panel.setAttribute('aria-label','工作电脑预览');
    panel.innerHTML=`<header><span>工作电脑</span><button aria-label="关闭预览" title="关闭预览">×</button></header>
      <section><div class="z-window"><div class="z-window-title"><i></i><span>浏览器</span></div>
      <webview></webview></div>
      <footer><span role="status">正在连接</span><button>展开</button></footer></section>`;
    const screen=panel.querySelector('webview');
    const name=panel.querySelector('.z-window-title span');
    const status=panel.querySelector('[role=status]');
    const action=panel.querySelector('footer button');
    const close=panel.querySelector('header button');
    close.onclick=()=>{closePreview();button.focus()};
    action.onclick=()=>{closePreview();expand()};
    screen.addEventListener('ipc-message',event=>{
      if(event.channel!=='sand:vnc-session')return;
      const {phase}=JSON.parse(event.args[0]);
      const live=phase==='rfb_connect';
      panel.classList.toggle('live',live);
      status.textContent=live?'仅查看':'连接已中断';
      if(!live)name.textContent='浏览器';
      action.textContent=live?'展开':'重新连接';
      action.onclick=()=>{closePreview();if(live)expand();else button.click()};
    });
    new MutationObserver(()=>{
      const label=screen.dataset.orcaFrameTitle||'浏览器';
      if(name.textContent!==label)name.textContent=label;
      name.title=label;
    }).observe(screen,{attributes:true,attributeFilter:['data-orca-frame-title']});
    const sources=document.createElement('nav');
    sources.setAttribute('aria-label','对话中的网页');
    const unique=new Set();
    for(const link of document.querySelectorAll('main.sand-chat .sand-message-prose a[href]')) {
      const parsed=URL.parse(link.href);
      if(!parsed || !['https:','http:'].includes(parsed.protocol) || parsed.username || parsed.password || unique.has(parsed.href)) continue;
      unique.add(parsed.href);
      const anchor=document.createElement('a');
      anchor.target='_blank';
      anchor.rel='noopener noreferrer';
      anchor.href=parsed.href;
      anchor.title=parsed.href;
      const info=document.createElement('span');
      info.textContent=link.innerText.trim()||parsed.hostname;
      const host=document.createElement('small');
      host.textContent=parsed.hostname;
      info.append(host);
      anchor.append(info,'↗');
      sources.append(anchor);
    }
    if(unique.size){
      const links=document.createElement('details');
      const heading=document.createElement('summary');
      heading.textContent='相关网页（'+unique.size+'）';
      links.append(heading,sources);
      panel.append(links);
    }
    screen.setAttribute('src',url);
    button.setAttribute('aria-expanded','true');
    preview={button,agentId,panel};
    document.body.append(panel);
    close.focus({preventScroll:true});
  }
  document.addEventListener('keydown',e=>{
    if(preview && e.key==='Escape' && !document.querySelector('dialog[open],:popover-open'))closePreview();
  });

  document.addEventListener('click', async event => {
    const button = event.target.closest?.('button[aria-label="Bot 的电脑"]');
    if (!button || allowedOpen.has(button) || button.getAttribute('aria-pressed')==='true') return;
    const agentId = watched?.agentId ?? selectedAgentId;
    if (!agentId) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if(preview){closePreview();return}
    document.querySelector('.z-device')?.remove();
    const panel=document.createElement('aside');
    panel.className='z-device';
    panel.popover='auto';
    panel.innerHTML='<canvas aria-hidden="true"></canvas><strong>连接中</strong><p role="status"></p><button>重新连接</button>';
    const heading=panel.querySelector('strong'), note=panel.querySelector('p'), retry=panel.querySelector('button');
    const {asset,style}=seaSpecies(agentId);
    const draw=state=>ZivoraMotion.bind(panel.firstChild,state,null,asset,ZivoraSpec.palette[asset.id],false,style);
    document.body.append(panel);
    panel.addEventListener('toggle',e=>{if(e.newState==='closed')panel.remove()});
    retry.onclick=async()=>{
      retry.hidden=true;
      heading.textContent='连接中';
      note.textContent='';
      const timer=setTimeout(()=>{
        if (panel.isConnected && !panel.matches(':popover-open')) {panel.showPopover();draw('working')}
      },240);
      let state;
      let connection;
      try {
        state=await computerStatus({agentId});
        if(!state.vncUrl) connection=(await json('/api/device')).connection;
      } catch {} finally { clearTimeout(timer) }
      if(!panel.isConnected || !button.isConnected || agentId!==(watched?.agentId ?? selectedAgentId)) {panel.remove();return}
      if(state?.vncUrl) {
        panel.remove();
        const expand=()=>{
          allowedOpen.add(button);
          try { button.click() } finally { allowedOpen.delete(button) }
        };
        if(innerWidth<1120 || watched?.requests.has(selectedHandoff)) expand();
        else previewComputer(button,agentId,state.vncUrl,expand);
        return;
      }
      if(!panel.matches(':popover-open'))panel.showPopover();
      draw('blocked');
      const [title,hint]=({
        unpaired:['工作电脑未配对','当前环境尚未连接设备。'],
        paused:['工作电脑已暂停','恢复设备后再试。'],
        offline:['工作电脑离线','请在已配对的电脑上启动设备服务。'],
        online:['工作电脑在线','当前对话的浏览器不可用。']
      })[connection] || ['无法获取设备状态','请稍后重试。'];
      heading.textContent=title;
      note.textContent=hint;
      retry.textContent='刷新状态';
      retry.hidden=false;
    };
    retry.onclick();
  },true);

  function isSilentPass(entry) {
    // 群聊里成员选择不说话时会只回 PASS；原版是不显示这条，我们同样过滤掉。
    const message = entry?.message ?? entry;
    if (!message || message.role !== 'assistant') return false;
    const text = typeof message.text === 'string' ? message.text
      : Array.isArray(message.content) ? message.content.map(part => part?.text || '').join('')
      : '';
    return text.replace(/[\s.。!！]/g, '').toUpperCase() === 'PASS';
  }

  function publishTranscript(current) {
    if (current.pendingFrame) {
      cancelAnimationFrame(current.pendingFrame);
      current.pendingFrame = null;
    }
    if (watched !== current) return;
    syncTide();
    const state = currentTranscript(current);
    publish('transcript', { type: 'snapshot', activeAgentId: current.agentId, entries: state.entries });
  }

  function currentTranscript(current) {
    const messages = [...current.messages.values()].filter(message => !isSilentPass({ message }));
    if (current.notice) {
      const notice = current.notice;
      const failed = messages.findLastIndex(m => m.turn_id && notice.id === 'error-' + m.turn_id);
      if (failed < 0) messages.push(notice);
      else messages.splice(failed + 1, 0, { ...notice, created_at: messages[failed].created_at + 0.001 });
    }
    return transcript({ chatId: current.chatId, messages,
      requests: [...current.requests.values()] }, current.artifacts);
  }

  function short(text, limit = 60) {
    const clean = String(text ?? '').replace(/\s+/g, ' ').trim();
    return clean.length > limit ? clean.slice(0, limit) + '…' : clean;
  }

  function mapActivity(phase, tool, args = {}) {
    const call = (args && typeof args === 'object') ? args : {};
    const preview = typeof args === 'string' ? args : (call.preview ?? '');
    if (tool === 'consult_phone') {
      const src = call.source || '';
      const q = short(call.question || call.content || preview || '', 18);
      const label = src === 'mobile_use' ? (q ? `正在操作手机：${q}` : '正在操作手机应用')
        : (src === 'sms_draft' || src === 'wechat_draft') ? '正在手机上起草消息'
        : src === 'open_map' ? (q ? `正在手机地图找「${q}」` : '正在手机地图定位')
        : (src === 'agenda' || src === 'event') ? '正在核对手机日历'
        : src === 'device_status' ? '正在查看手机状态'
        : '正在和手机核对信息';
      return { verb: 'working', textKind: 'status', text: label, icon: { kind: 'glyph', name: 'wrench' }, _tool: tool };
    }
    if (tool === 'explore_collection') return mapActivity('working', 'set_status', { text: '正在查找馆藏作品' });
    if (tool === 'show_shopping') return mapActivity('working', 'set_status', { text: '正在整理商品对比卡' });
    if (tool === 'search_products') return mapActivity('working', 'set_status', { text: '正在实查在售商品与价格' });
    if (tool === 'show_dining') return mapActivity('working', 'set_status', { text: '正在整理餐厅推荐卡' });
    if (tool === 'show_places') return mapActivity('working', 'set_status', { text: '正在整理地点卡片' });
    if (tool === 'show_events') return mapActivity('working', 'set_status', { text: '正在整理活动与展览卡' });
    if (tool === 'show_spending') return mapActivity('working', 'set_status', { text: '正在整理消费与预算卡' });
    if (tool === 'browse_templates') return mapActivity('working', 'set_status', { text: '正在浏览伙伴模板市场' });
    if (tool === 'generate_image') return mapActivity('working', 'set_status', { text: '正在生成视觉图片' });
    if (tool === 'show_balances') return mapActivity('working', 'set_status', { text: '正在整理账户余额卡' });
    if (tool === 'show_portfolio') return mapActivity('working', 'set_status', { text: '正在整理资产持仓卡' });
    if (tool === 'show_social_post') return mapActivity('working', 'set_status', { text: '正在整理社交动态卡' });
    if (tool === 'show_event_ticket') return mapActivity('working', 'set_status', { text: '正在整理活动票据卡' });
    if (tool === 'schedule_page_refresh') return mapActivity('working', 'set_status', { text: '正在为页面绑定定时刷新' });
    if (tool === 'show_reservation') return mapActivity('working', 'set_status', { text: '正在整理预约信息卡' });
    if (tool === 'show_car_rentals') return mapActivity('working', 'set_status', { text: '正在对比租车方案' });
    if (tool === 'daily_briefing') return mapActivity('working', 'set_status', { text: '正在汇总你的今日简报' });
    if (tool === 'compare_options') return mapActivity('working', 'set_status', { text: '正在逐项对比方案' });
    if (!tool) {
      if (phase === 'thinking') {
        return { verb: 'thinking', textKind: 'thinking', text: '正在仔细思考', icon: { kind: 'glyph', name: 'thinking-medium' } };
      }
      return undefined;
    }
    // 官方 textKind → 中文（来自 chunk-shared i18n，见 TEXTKIND_TABLE.md）
    const OFFICIAL_STATUS = {
      searching_web: '正在四处查找', searching_hotels: '正在搜索酒店', searching_flights: '正在搜索航班',
      searching_cars: '正在搜索车辆', checking_fare: '正在核对票价', checking_tables: '正在查看空位',
      booking_table: '正在预订座位', reading_web: '正在阅读资料', reading_file: '正在读取文件',
      drafting_file: '正在记下来', running_commands: '正在运行几条命令', on_its_computer: '正在四处点击',
      on_your_computer: '正在你的电脑上工作', waiting_for_you: '需要你的输入', waiting_on_command: '正在等待结果',
      messaging: '正在发送消息', browsing_web: '正在逐页浏览', coding: '正在写代码', thinking: '正在仔细思考', working: '正在工作',
    };
    // 头像动作 → 官方 textKind（对齐原版 12 个 avatar 动作；缺的 6 个在这里补齐映射）
    const AVATAR_ACTION = {
      arriving: 'thinking', working: 'working',
      creating: 'drafting_file', needs_you: 'waiting_for_you', listening: 'waiting_for_you',
      drowsy: 'working', celebrating: 'working', turn_failed: 'working',
    };
    const byAvatarAction = (name) => {
      const kind = AVATAR_ACTION[String(name || '').toLowerCase()];
      return kind ? official(kind, 'avatar-action') : undefined;
    };
    const official = (kind, fallbackVerb) => (OFFICIAL_STATUS[kind]
      ? { verb: fallbackVerb, textKind: kind, text: OFFICIAL_STATUS[kind], icon: { kind: 'glyph', name: 'wrench' }, _tool: tool }
      : undefined);
    if (call && typeof call === 'object' && call.avatarAction) {
      const mapped = byAvatarAction(call.avatarAction);
      if (mapped) return { ...mapped, avatarAction: call.avatarAction };
    }
    if (tool === 'draft_email' || tool === 'revise_email') {
      return { verb: 'working', textKind: null, _tool: tool,
        text: tool === 'revise_email' ? '正在修改草稿' : '正在起草邮件',
        icon: { kind: 'glyph', name: 'wrench' } };
    }
    if (tool && tool.startsWith('computer_')) return official('on_its_computer', 'on-its-computer') ?? undefined;
    if (tool && tool.startsWith('browser_')) {
      const rawUrl = String(call.url || '');
      if (rawUrl) {
        try {
          const host = new URL(rawUrl).hostname.replace(/^www\./, '');
          const shoppingHost = /(taobao|tmall|jd\.com|pinduoduo|amazon|xiaohongshu)/i.test(host);
          return { verb: 'on-your-computer', textKind: 'status', text: shoppingHost ? `正在浏览 ${host} 商品页` : `正在浏览 ${short(host, 18)}`, icon: { kind: 'glyph', name: 'wrench' }, _tool: tool };
        } catch {}
      }
      return official('on_your_computer', 'on-your-computer') ?? undefined;
    }
    if (tool === 'shell' || tool === 'terminal' || tool === 'run_terminal_cmd') return official('running_commands', 'running-commands') ?? undefined;
    if (tool === 'read_file' || tool === 'read_mac_file') return official('reading_file', 'reading') ?? undefined;
    if (tool === 'write_file' || tool === 'edit_file') return official('drafting_file', 'writing') ?? undefined;
    if (tool === 'ask_user' || tool === 'ask_secure') return official('waiting_for_you', 'waiting') ?? undefined;
    if (tool === 'web_fetch' || tool === 'watch_page' || tool === 'fetch_webpage') return official('reading_web', 'browsing') ?? undefined;
    if (tool === 'set_status') {
      // 对齐原版 SetStatus：detail 就是整句状态，走 status 这个 textKind 特例。
      const statusText = (call.text || preview || '').trim();
      if (statusText) return { verb: 'working', textKind: 'status', text: statusText,
        icon: { kind: 'glyph', name: 'wrench' }, _tool: tool };
    }
    if (tool === 'search_hotels') {
      const place = call.area || call.city || preview;
      return { verb: 'searching', textKind: place ? null : 'searching_hotels', text: place ? `正在查 ${short(place, 12)} 的酒店` : '正在搜酒店', icon: { kind: 'glyph', name: 'magnifying-glass' }, _tool: tool };
    }
    if (tool === 'show_flights' || tool === 'search_flights' || tool === 'flight_search') {
      const route = call.route || (call.origin && call.destination ? `${call.origin}→${call.destination}` : call.destination) || preview;
      return { verb: 'searching', textKind: route ? 'searching_flights_route' : 'searching_flights', ...(route ? { textParams: { route: short(route, 14) } } : {}), text: route ? `正在搜索${short(route, 14)}` : '正在查航班', icon: { kind: 'glyph', name: 'magnifying-glass' }, _tool: tool };
    }
    if (tool === 'search_places') {
      const place = call.query || preview;
      return { verb: 'searching', textKind: null, text: place ? `正在查 ${short(place, 14)} 的地点` : '正在查地点', icon: { kind: 'glyph', name: 'magnifying-glass' }, _tool: tool };
    }
    if (tool === 'map_route') {
      const from = call.from || call.origin || '';
      const to = call.to || call.destination || '';
      const route = from && to ? `${short(from, 8)}→${short(to, 8)}` : preview;
      return { verb: 'searching', textKind: null, text: route ? `正在规划 ${route} 的路线` : '正在规划路线', icon: { kind: 'glyph', name: 'map' }, _tool: tool };
    }
    if (tool === 'search_trains' || tool === 'train_price_live') {
      const from = call.from_station || call.from || '';
      const to = call.to_station || call.to || '';
      const route = from && to ? `${short(from, 6)}→${short(to, 6)}` : preview;
      return { verb: 'searching', textKind: null, text: route ? `正在查 ${route} 的车次` : '正在查车次', icon: { kind: 'glyph', name: 'magnifying-glass' }, _tool: tool };
    }
    if (tool === 'bilibili') {
      const action = call.action || 'hot';
      const keyword = call.keyword || '';
      const text = action === 'hot' ? '正在看 B 站热榜' : `正在搜 B 站「${short(keyword, 12)}」`;
      return { verb: 'searching', textKind: null, text, icon: { kind: 'glyph', name: 'magnifying-glass' }, _tool: tool };
    }
    if (tool === 'manage_routine') {
      return { verb: 'working', textKind: null, text: '正在更新例行任务', icon: { kind: 'glyph', name: 'wrench' }, _tool: tool };
    }
    if (tool === 'weather_report' || tool === 'show_weather') {
      const city = call.city || preview;
      return { verb: 'searching', textKind: city ? null : 'searching_web', text: `正在查 ${short(city || '天气', 10)} 的天气`, icon: { kind: 'glyph', name: 'magnifying-glass' }, _tool: tool };
    }
    if (tool === 'web_search') {
      const q = call.query || preview;
      const text = q ? `正在搜索「${short(q, 16)}」` : '正在搜索网页';
      return { verb: 'searching', textKind: null, text, icon: { kind: 'glyph', name: 'magnifying-glass' }, _tool: tool };
    }
    if (tool === 'web_fetch' || tool === 'watch_page') {
      const targetUrl = call.url || preview;
      let host = '';
      try { host = new URL(targetUrl).host.replace(/^www\./, ''); } catch { /* not a url */ }
      const label = host || preview;
      return { verb: 'browsing', textKind: label ? null : 'reading_web', text: label ? `正在阅读 ${short(label, 18)}` : '正在浏览网页', icon: { kind: 'glyph', name: 'globe' }, _tool: tool };
    }
    if (tool === 'browser_takeover' || tool === 'ask_user') {
      return { verb: 'waiting', textKind: 'waiting_for_you', text: '需要你的输入', icon: { kind: 'glyph', name: 'hourglass' }, _tool: tool };
    }
    if (tool.startsWith('browser_')) {
      const targetUrl = call.url || preview;
      let host = '';
      try { host = new URL(targetUrl).host.replace(/^www\./, ''); } catch { /* not a url */ }
      const label = host || preview;
      return { verb: 'on-its-computer', textKind: label ? null : 'on_its_computer', text: label ? `正在浏览 ${short(label, 18)}` : '正在四处点击', icon: { kind: 'glyph', name: 'device-desktop' }, _tool: tool };
    }
    if (tool === 'read_mac_file') {
      const target = call.path || preview;
      const name = target ? String(target).split('/').filter(Boolean).pop() : '';
      return { verb: 'reading', textKind: null, text: name ? `正在查看 ${short(name, 18)}` : '正在查看你的 Mac 文件', icon: { kind: 'glyph', name: 'book-open' }, _tool: tool };
    }
    if (tool === 'search_work_log' || tool === 'recall_past') {
      const q = call.query || preview;
      return { verb: 'reading', textKind: null, text: q ? `正在找聊过「${short(q, 14)}」的对话` : '正在检索过往记录', icon: { kind: 'glyph', name: 'book-open' }, _tool: tool };
    }
    if (tool === 'show_card') {
      return { verb: 'writing', textKind: null, text: '正在整理结果卡片', icon: { kind: 'glyph', name: 'pencil' }, _tool: tool };
    }
    if (['read_file', 'list_dir', 'grep', 'glob', 'find_saved_artifacts', 'load_saved_artifact', 'memory_search', 'memory_read', 'list_memories'].includes(tool)) {
      const target = call.path || call.query || preview;
      const name = target ? String(target).split('/').filter(Boolean).pop() : '';
      return { verb: 'reading', textKind: name ? null : 'reading_file', text: name ? `正在查看 ${short(name, 18)}` : '正在查看资料', icon: { kind: 'glyph', name: 'book-open' }, _tool: tool };
    }
    if (tool === 'learn_skill' || tool === 'load_workflow_skill') {
      const saving = tool === 'learn_skill';
      return { verb: saving ? 'writing' : 'reading', textKind: null,
        text: saving ? '正在记下' + (call.name ? '「' + short(call.name, 18) + '」' : '这套方法') : '正在回顾你教过的方法',
        icon: { kind: 'glyph', name: saving ? 'pencil' : 'book-open' }, _tool: tool };
    }
    if (tool === 'edit_saved_page') return { verb: 'writing', textKind: null, text: call.publish_draft ? '正在交付新版本' : call.edits?.length ? '正在修改并检查作品' : '正在查看选中的版本', icon: { kind: 'glyph', name: 'pencil' }, _tool: tool };
    if (tool === 'inspect_csv' || tool === 'publish_data_app') {
      const reading = tool === 'inspect_csv';
      const name = String(reading ? call.source || '' : call.path || '').split(/[?#]/)[0].split('/').pop();
      const action = reading ? '正在核对数据' : '正在制作并预览互动作品';
      return { verb: reading ? 'reading' : 'writing', textKind: null,
        text: name ? action + ' · ' + short(name, 22) : action,
        icon: { kind: 'glyph', name: reading ? 'book-open' : 'pencil' }, _tool: tool };
    }
    if (['write_file', 'edit_file', 'save_document', 'save_csv', 'share_file'].includes(tool)) {
      const target = call.path || call.filename || preview;
      const name = target ? String(target).split('/').filter(Boolean).pop() : '';
      return { verb: 'writing', textKind: name ? null : 'drafting_file', text: name ? `正在整理 ${short(name, 18)}` : '正在整理文档', icon: { kind: 'glyph', name: 'pencil' }, _tool: tool };
    }
    if (['run_command', 'bash'].includes(tool)) {
      const cmd = call.command || preview;
      return { verb: 'running-commands', textKind: cmd ? null : 'running_commands', text: cmd ? `正在运行 ${short(cmd, 18)}` : '正在运行命令', icon: { kind: 'glyph', name: 'terminal' }, _tool: tool };
    }
    if (['agent', 'delegate_to_bot', 'message_agent', 'report_to_coordinator'].includes(tool)) {
      const name = call.targetAgentName || call.bot_name || '';
      const goal = String(call.prompt || call.task || preview || '').split('\n').filter(Boolean)[0];
      if (name) {
        return { verb: 'sending', textKind: 'messaging_named', textParams: { name: short(name, 14) }, text: `正在询问${short(name, 14)}`, icon: { kind: 'glyph', name: 'person-chat-bubble' }, _tool: tool };
      }
      return { verb: 'sending', textKind: goal ? null : 'messaging_assistant', text: goal ? `正在安排 ${short(goal, 16)}` : '正在询问另一个机器人', icon: { kind: 'glyph', name: 'person-chat-bubble' }, _tool: tool };
    }
    return { verb: 'working', textKind: null, text: preview ? `正在处理 ${short(preview, 16)}` : '正在处理', icon: { kind: 'glyph', name: 'wrench' }, _tool: tool };
  }

  // 原版侧栏 Bot 行的小字就是「助手最近一句话」：值机/思考期间实时滚动，
  // 不是固定的 Bot 简介。这里在流式消息到达时同步更新行副标题。
  function updateRowPreview(agentId, text) {
    const line = String(text || '').replace(/\s+/g, ' ').trim().slice(0, 80);
    if (!agentId || !line || /^PASS$/i.test(line)) return;
    const entry = agents.get(agentId);
    if (entry?.chat) entry.chat.preview = line;
    const row = document.querySelector(`[data-agent-id="${agentId}"]`);
    if (!row) return;
    row.setAttribute('aria-description', line);
    const leaves = [...row.querySelectorAll('span')].filter(node => node.children.length === 0 && node.textContent.trim());
    const target = leaves[leaves.length - 1];
    if (target && target.textContent.trim() !== line) target.textContent = line;
  }

  // 实时状态条：原版在 Bot 名字下方显示「正在四处点击 · 3 分钟」。
  // 渲染层自带的活动组件在我们的桥接数据下不显示，这里做一条等价的状态条。
  function trackWorker(current, message) {
    if (message.kind === 'agent.result') {
      // TaskResult serializes task_id; older captures use the model-facing id.
      current.workers.delete(message.data?.task_id ?? message.data?.id);
    }
    if ((message.kind === 'agent.result' && current.ready) || message.job_id ||
        (message.role === 'tool' && message.tool === 'delegate_to_bot' && !message.error)) {
      if (message.job_id) current.workers.delete(message.job_id);
      // Read the durable assignment, including late arrivals after parent settlement.
      clearTimeout(current.peerTimer);
      current.peerTimer = setTimeout(() => reconcileActivity(current), 120);
    }
    if (message.role !== 'tool' || message.tool !== 'agent' || !message.output) return;
    let result;
    try { result = JSON.parse(message.output); } catch { return; }
    if (result?.id && result.status === 'running') {
      current.workers.set(result.id, result.agent === 'workspace_worker'
        ? '正在工作电脑上处理任务' : '正在等待助手返回结果');
    }
  }

  function workerActivity(current) {
    const steps = [...new Set(current.workers.values())].filter(Boolean);
    const text = steps.slice(0, 2).join(' · ') + (steps.length > 2 ? ' …' : '');
    return text && mapActivity('working', 'set_status', { text });
  }

  function resyncStream(current) {
    // 流断了或回合结束后没收到终态快照时，重开一次流拿最新 snapshot，
    // 否则会出现「后端已回复、界面没显示」。
    if (!current || watched !== current) return;
    const now = Date.now();
    if (current.lastResync && now - current.lastResync < 4000) return;
    current.lastResync = now;
    const { agentId, chatId } = current;
    try { current.source?.close(); } catch {}
    watched = null;
    syncTide();
    const reconnect = async delay => {
      if (watched || selectedAgentId !== agentId) return;
      try {
        await watch(agentId, chatId);
        // No UI caller is waiting for this new initial transcript.
        if (watched?.chatId === chatId && watched.ready) publishTranscript(watched);
      } catch {
        setTimeout(() => reconnect(Math.min(10000, delay * 2)), delay);
      }
    };
    setTimeout(() => reconnect(800), 400);
  }

  function setActivity(current, phase, activity) {
    if (new URLSearchParams(location.search).has('debug')) console.info('[orca] setActivity', current.phase, '->', phase, (activity && activity.text) || '');
    // Keep the task description readable through the immediate set_status tool return.
    if (phase === 'thinking' && current.workers.size) {
      activity = workerActivity(current);
      if (activity) phase = 'working';
    } else if (phase === 'thinking' && current.activity?._tool === 'set_status'
        && Date.now() - current.activityStartedAt < 6000) {
      activity = current.activity;
    }
    if (watched === current) {
      document.documentElement.toggleAttribute('data-orca-settled',
        ['completed','error','rejected','cancelled','stopped','idle','interrupted'].includes(phase));
    }
    const wasRunning = ['thinking', 'working', 'streaming'].includes(current.phase);
    if (wasRunning && phase === 'idle' && current.source?.readyState === EventSource.OPEN) {
      const count = current.eventCount;
      setTimeout(() => {
        if (watched !== current || current.phase !== 'idle' || current.eventCount !== count) return;
        const last = [...current.messages.values()].reverse().find(m => m.role === 'assistant' || m.role === 'user');
        if (!last || last.role === 'user' || !last.text) resyncStream(current);
      }, 1200);
    }
    if (current.phase === phase && current.activity?._tool === activity?._tool &&
        current.activity?.textKind === activity?.textKind &&
        current.activity?.text === activity?.text) return;
    if ((wasRunning || current.phase === 'waiting') && ['completed','error','rejected','interrupted'].includes(phase)) {
      current.reaction = phase === 'completed' ? 'done' : 'blocked';
      clearTimeout(current.reactionTimer);
      current.reactionTimer = setTimeout(() => {
        current.reaction = null;
        if (watched === current) syncSidebarSleeping();
      }, phase === 'completed' ? 1800 : 5000);
    }
    if (['thinking','working','waiting'].includes(phase)) current.reaction = null;
    current.phase = phase;
    current.activity = activity;
    const running = ['thinking', 'working', 'streaming'].includes(phase);
    const waiting = phase === 'waiting';
    clearTimeout(current.statusTimer);
    if (running || waiting) scheduleStatus(current);
    const request = current.requests.values().next().value;
    const outcome = { completed: 'success', error: 'error', rejected: 'error',
      cancelled: 'cancelled', stopped: 'cancelled' }[phase];
    if (running || waiting || watched?.agentId === current.agentId) sleepingAgents.delete(current.agentId);
    else if (outcome === 'success') sleepingAgents.add(current.agentId);
    const { _tool, ...view } = activity ?? {};
    const currentActivity = activity ? {
      ...view, kind: _tool ? 'tool' : 'thinking',
      tool: _tool ? 'SetStatus' : undefined,
      detail: view.text, target: null, callId: view.callId ?? null,
    } : undefined;
    if (!current.activityStartedAt || current.activity !== current.lastPublishedActivity) {
      current.activityStartedAt = Date.now();
      current.lastPublishedActivity = current.activity;
    }
    current.live = {
      startedAtMs: current.activityStartedAt,
      isRunning: running || waiting,
      isRunningTurn: running,
      isComposingMessage: phase === 'streaming',
      isRetrying: false,
      currentActivity,
      awaitingUserResponse: waiting ? { since: Date.now(), reason: request?.data?.title ??
        request?.data?.question ?? '需要你确认' } : null,
      lastTurnSettlement: outcome ? { outcome, settledAtMs: Date.now() } : null,
      restsAtMs: outcome ? Date.now() + 8000 : undefined,
    };
    syncSidebarSleeping();
    publish('agent-activity', { agentId: current.agentId, client: null, live: current.live });
  }

  function showFailure(current, id, text) {
    current.notice = { id, role: 'assistant', status: 'completed', text, created_at: Date.now() / 1000 };
    if (current.ready) publishTranscript(current);
  }

  function settleActivity(current, data) {
    if (data.state === 'waiting') {
      setActivity(current, 'waiting');
      return;
    }
    for (const message of current.messages.values()) {
      if (message.status === 'in_progress' && (!data.turn_id || message.turn_id === data.turn_id)) {
        message.status = 'completed';
      }
    }
    if (current.workers.size && ['completed', 'idle'].includes(data.state) && !data.error) {
      setActivity(current, 'working', workerActivity(current));
    } else {
      setActivity(current, data.state ?? 'idle');
    }
    if (data.state==='interrupted' && data.turn_id) {
      showFailure(current, 'error-'+data.turn_id, '上次处理中断了，已保存对话和进度。');
      return;
    }
    if (data.error || ['error', 'rejected'].includes(data.state)) {
      if (['step_budget','time_budget'].includes(data.error?.code) ||
          /处理步数已用完|这轮处理时间到了/.test(data.error?.message ?? '')) return; // Already reported in the brief.
      const exhausted = ['insufficient_balance', 'insufficient_quota'].includes(data.error?.code) ||
        /402 Payment Required|insufficient (balance|quota)|余额不足|额度不足/i.test(data.error?.message ?? '');
      const messages=[...current.messages.values()];
      const last=messages.findLast(m=>m.role==='user' && !m.superseded && m.turn_id===data.turn_id);
      const priorWork=last && messages.some(m=>m.files?.length && m.request_message_id &&
        m.request_message_id!==last.id && messages.some(u=>u.id===m.request_message_id && u.turn_id===data.turn_id));
      if(exhausted && priorWork){
        showFailure(current, 'error-' + data.turn_id,
          '模型额度不足，最新要求已保存。前面的文件按旧要求生成，请先别用。恢复后可以在这里继续。');
        return;
      }
      showFailure(current, 'error-' + (data.turn_id ?? current.chatId), exhausted
        ? '模型额度不足，这条消息已保存。'
        : data.state === 'rejected' ? '这条请求被安全规则拦截。' : '这轮没能完成，你的消息已保存，可以重试。');
    } else if (current.ready) {
      publishTranscript(current);
    }
  }

  function scheduleStatus(current) {
    clearTimeout(current.statusTimer);
    const phone = [...current.requests.values()].some(r => r.data?.source === 'mobile_use');
    const delay = phone ? 2000 : current.workers.size ? 3000 : 6000;
    current.statusTimer = setTimeout(() => reconcileActivity(current), delay);
  }

  function restoreWork(current, status) {
    if (Array.isArray(status.workers)) {
      current.workers.clear();
      for (const worker of status.workers) {
        const peer = worker.name || '助手';
        const progress = { summarizing: '正在汇总伙伴的结果', queued: '正在联系' + peer, running: peer + '正在处理', settled: '正在接收' + peer + '的结果' };
        current.workers.set(worker.id, worker.agent === 'peer' ? progress[worker.activity]
          : worker.agent === 'workspace_worker' ? (worker.progress || '正在工作电脑上处理任务') : '正在等待助手返回结果');
      }
    }
    if (Array.isArray(status.requests)) {
      const requests = new Map(status.requests.map(item => [item.id, item]));
      for (const id of current.requests.keys()) if (!requests.has(id)) pendingRequests.delete(id);
      current.requests = requests;
    }
    const phone = [...current.requests.values()].find(r => r.phone_observations);
    if (phone) setActivity(current, 'working', mapActivity('working', 'set_status', {
      text: phone.phone_observations === 1 ? '正在查看手机页面' : '正在手机上处理你的要求'
    }));
    else if (current.requests.size || status.activity === 'waiting') setActivity(current, 'waiting');
    else if (current.workers.size) setActivity(current, 'working', workerActivity(current));
    else if (status.activity === 'running') {
      if (status.progress && current.phase !== 'streaming')
        setActivity(current, 'working', mapActivity('working', 'set_status', {text: status.progress}));
      else if (!['thinking', 'working', 'streaming'].includes(current.phase))
        setActivity(current, 'thinking', mapActivity('thinking'));
    } else settleActivity(current, status.settlement ?? {state: status.activity});
    // Counts can change without a phase transition or a new transcript.
    syncTide();
  }

  async function reconcileActivity(current) {
    if (watched !== current) return;
    const live = current.live, seq = current.eventCount;
    try {
      const status = await json(chatPath(current.chatId) + '/status');
      if (watched !== current || current.live !== live) return;
      if (seq !== current.eventCount) return scheduleStatus(current);
      const previous = [...current.requests.keys()].join(',');
      restoreWork(current, status);
      if (previous !== [...current.requests.keys()].join(',')) publishTranscript(current);
      if (['working', 'thinking', 'streaming', 'waiting'].includes(current.phase)) scheduleStatus(current);
    } catch {
      if (watched === current && current.live === live) scheduleStatus(current);
    }
  }

  const sleepingAgents = new Set();

  const seaLife = ZivoraSpec.all;
  function seaSpecies(id) {
    const botId=agents.get(id)?.bot?.id || agents.get(id)?.chat?.bot_id || id;
    const key=[...botId].reduce((h,c)=>(Math.imul(h,31)+c.charCodeAt(0))>>>0,0);
    const style=window.zivoraDesktop.styleFor(botId,id,seaLife[botId.startsWith('bot_guide_')?0:key%16].id);
    const asset=seaLife.find(a=>a.id===style.avatar_id)||ZivoraSpec.mini;
    return {pet:asset.id,asset,style,botId};
  }
  function oceanMark(mark,id,state) {
    if (!mark || !id || mark.closest('.sand-chat-header__avatar')) return;
    const {asset,style}=seaSpecies(id);
    let canvas=mark.querySelector('.z-actor');
    if (!canvas) {
      canvas=document.createElement('canvas');
      canvas.className='z-actor';
      mark.append(canvas);
    }
    if (mark.dataset.swim!==state) mark.dataset.swim=state;
    ZivoraMotion.bind(canvas,state==='active'?'idle':state,null,asset,ZivoraSpec.palette[asset.id],state==='idle'||state==='sleep',style);
  }

  // One quiet signal for the active conversation. Never echo tool text or form values.
  const tideLabels = new Map([
    ['AskUser', '等你回复'], ['Approval', '等你确认'], ['AskForm', '等你填写'], ['Takeover', '等你接管'],
  ]);
  function tideMode(current) {
    if (current?.source?.readyState !== EventSource.OPEN ||
        !['thinking', 'working', 'streaming', 'waiting'].includes(current.phase)) return '';
    if (current.requests.size || current.phase==='waiting') return 'waiting';
    if (current.workers.size) return 'background';
    return current.phase;
  }

  let observedMark;
  const markVisibility=new IntersectionObserver(entries=>{
    for(const entry of entries) {
      if(entry.target===observedMark) entry.target.toggleAttribute('data-in-view',entry.intersectionRatio>=.5);
    }
  },{threshold:.5,rootMargin:'-60px 0px -60px'});
  function syncTide(mode = tideMode(watched)) {
    const dock = document.querySelector('main.sand-chat .sand-chat-input-dock');
    if (!dock) return;
    const stopped = ['stopped','cancelled','interrupted'].includes(watched?.phase);
    let notice = dock.querySelector('.z-stopped');
    if (stopped && !notice) {
      notice = document.createElement('div');
      notice.className = 'z-stopped';
      notice.setAttribute('role','status');
      notice.textContent = '已停止';
      dock.prepend(notice);
    } else if (!stopped) notice?.remove();
    let line = dock.querySelector('.zivora-tide');
    if (!mode) {
      document.documentElement.removeAttribute("data-phone-request");
      if (line && !line.hidden) line.hidden = true;
      return;
    }
    if (!line) {
      line = document.createElement('div');
      line.className = 'zivora-tide';
      const status = document.createElement('span');
      status.setAttribute('role', 'status');
      status.setAttribute('aria-atomic', 'true');
      // Keep the changing count outside the live region to avoid announcing every completion.
      const mark=document.createElement('i');
      mark.setAttribute('aria-hidden','true');
      for(let i=0;i<3;i++)mark.append(document.createElement('i'));
      line.append(mark,status,document.createElement('span'));
      dock.prepend(line);
    }
    if (handset) document.documentElement.toggleAttribute('data-phone-request',
      [...watched.requests.values()].some(r => r.type === 'PhoneRequest'));
    const count = watched.requests.size || watched.workers.size;
    let label = mode === 'background' ? (watched.activity?.text || '后台处理中') : mode === 'thinking' ? '思考中' :
      mode === 'streaming' ? '正在回复' : watched.activity?.text || '正在执行';
    if (mode === 'waiting') {
      const type = watched.requests.size === 1 ? watched.requests.values().next().value.type : null;
      label = tideLabels.get(type) ?? '等你处理';
    }
    const request = [...watched.requests.values()].find(r=>r.type==='PhoneRequest');
    const phone = handset && request && !request.phone_observations;
    if (request?.data?.source === 'mobile_use') label = request.phone_observations
      ? '正在查看手机上的内容' : '等待手机接续';
    let stop = line.querySelector('.z-stop');
    if (!stop) {
      stop = document.createElement('button');
      stop.type = 'button';
      stop.className = 'z-stop';
      stop.textContent = '停止';
      stop.setAttribute('aria-label', '停止当前任务');
      line.insertBefore(stop, line.lastChild);
    }
    const current = watched;
    stop.disabled = !!current.stopping;
    if (stop.textContent !== (current.stopping ? '停止中' : '停止'))
      stop.textContent = current.stopping ? '停止中' : '停止';
    stop.onclick = async () => {
      if (watched !== current || current.stopping || !tideMode(current)) return;
      current.stopping = true;
      syncTide();
      try {
        await json(chatPath(current.chatId) + '/stop', 'POST');
        if (watched === current) await reconcileActivity(current);
      } catch {
        if (watched === current) showFailure(current, 'stop-' + Date.now(), '还没确认任务已停止，请核对进度。');
      } finally {
        current.stopping = false;
        if (watched === current) syncTide();
      }
    };
    let action = line.querySelector('button:not(.z-stop)');
    if (phone) {
      label = phone.data?.source === 'mobile_use' ? '等待手机接续' : '手机上有待处理的请求';
      if (!action) {
        action = document.createElement('button');
        action.type = 'button';
        action.textContent = '查看';
        action.onclick = () => {
          const chat = window.orcaRenderer.pendingPhoneChat();
          if (chat) location.href = 'zivora-phone://permissions?chat=' + encodeURIComponent(chat);
        };
        line.insertBefore(action, stop);
      }
    } else action?.remove();
    const extra = count > 1 ? '· ' + count + ' 项' : '';
    if (line.dataset.mode !== mode) line.dataset.mode = mode;
    const status=line.querySelector('[role=status]');
    if(status.textContent!==label)status.textContent=label;
    if (line.lastChild.textContent !== extra) line.lastChild.textContent = extra;
    if (line.hidden) line.hidden = false;
  }

  function insertDraft(text) {
    const field = document.querySelector('.sand-prompt-field[contenteditable=true]');
    if (!field) return;
    field.focus();
    const selection = window.getSelection();
    selection.selectAllChildren(field);
    selection.collapseToEnd();
    document.execCommand('insertText', false, (field.innerText.trim() ? ' ' : '') + text);
  }

  function galleryNode(tag, text, action) {
    const el = document.createElement(tag);
    if (text) el.textContent = text;
    if (action) el.onclick = action;
    return el;
  }

  function museumImage(work) {
    const img = galleryNode('img');
    img.alt = work.alt || work.title;
    img.referrerPolicy = 'no-referrer';
    img.src = '/api/collection/images/' + encodeURIComponent(work.image);
    img.onerror = () => img.replaceWith(galleryNode('small', '图片加载失败，仍可查看出处'));
    return img;
  }

  function inspectWorks(works, index) {
    const dialog = galleryNode('dialog');
    dialog.className = 'zivora-viewer';
    dialog.setAttribute('aria-label', '馆藏作品');
    const art = galleryNode('figure');
    const source = galleryNode('a', '馆方原文 ↗');
    source.target = '_blank';
    source.rel = 'noreferrer';
    const counter = galleryNode('span');
    function show(delta) {
      index = (index + delta + works.length) % works.length;
      const w = works[index];
      source.href = 'https://www.artic.edu/artworks/' + w.id;
      art.replaceChildren(museumImage(w), galleryNode('strong', w.title),
        galleryNode('small', [w.artist, w.date, w.medium].filter(Boolean).join(' · ')));
      counter.textContent = (index + 1) + ' / ' + works.length;
    }
    const bar = galleryNode('footer');
    bar.append(galleryNode('button', '←', () => show(-1)), counter,
      galleryNode('button', '→', () => show(1)), source, galleryNode('button', '引用到对话', () => {
        dialog.close();
        insertDraft('《' + works[index].title.split(' (')[0] + '》 ' + source.href + ' ');
      }));
    dialog.onkeydown = e => {
      if (e.key === 'ArrowLeft') show(-1);
      if (e.key === 'ArrowRight') show(1);
    };
    dialog.onclose = () => dialog.remove();
    dialog.append(galleryNode('button', '关闭', () => dialog.close()), art, bar);
    document.body.append(dialog);
    show(0);
    dialog.showModal();
  }

  function syncCollection() {
    for (const m of watched?.messages.values() ?? []) {
      if (m.kind !== 'openmuse.collection' || !m.data?.works?.length) continue;
      const row = document.querySelector('[data-row-key^="' + CSS.escape(m.id) + '@"]');
      const block = row?.querySelector('.sand-message-block, .sand-row-content');
      if (!block || block.querySelector('.zivora-gallery')) continue;
      const grid = galleryNode('div');
      grid.className = 'zivora-gallery';
      m.data.works.forEach((w, i) => {
        const button = galleryNode('button', '', () => inspectWorks(m.data.works, i));
        button.append(museumImage(w), galleryNode('strong', w.title),
          galleryNode('small', [w.artist, w.date].filter(Boolean).join(' · ')));
        grid.append(button);
      });
      block.append(grid);
    }
  }

  function syncRevisions() {
    if (!watched) return;
    const latest = new Map();
    for (const file of watched.artifacts) {
      if (file.series_id && file.revision > (latest.get(file.series_id)?.revision || 1))
        latest.set(file.series_id, file);
    }
    const rowFor = id => document.querySelector('[data-row-key^="file-' + CSS.escape(id) + '@"]');
    for (const file of watched.artifacts) {
      const attachment=rowFor(file.id)?.querySelector('[data-attachment-card]');
      if (attachment && !attachment.dataset.format) {
        const ext=file.name.split('.').pop().toUpperCase();
        attachment.dataset.format=/^[A-Z0-9]{1,5}$/.test(ext)?ext:'FILE';
        attachment.title=file.name;
        const icon=attachment.querySelector('[data-variant=unknown]');
        if(icon) icon.dataset.ext=attachment.dataset.format;
      }
      if (file.mime === 'text/calendar' && file.size < 200000) {
        const block = rowFor(file.id)?.querySelector('.sand-message-block');
        if (block && !block.dataset.calendar) {
          block.dataset.calendar = file.id;
          import('./calendar/event.js').then(({mount})=>mount(block,file,request,insertDraft))
            .catch(()=>{ /* The original download remains available. */ });
        }
      }
      const newest = latest.get(file.series_id);
      if (!newest) continue;
      const row = rowFor(file.id);
      const card = row?.querySelector('button:not(.zivora-revision)');
      if (!card || card.dataset.latest === newest.id) continue;
      const current = file.id === newest.id;
      const badge = document.createElement(current ? 'span' : 'button');
      badge.className = 'zivora-revision';
      badge.textContent = '第 ' + file.revision + ' 版' + (current ? ' · 最新' : ' · 查看最新版 ↓');
      if (!current) badge.onclick = event => {
        event.stopPropagation();
        const target = rowFor(newest.id)?.querySelector('button:not(.zivora-revision)');
        if (target) {
          target.scrollIntoView({block: 'center', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'});
          target.focus({preventScroll: true});
        } else {
          badge.textContent = '下载最新版';
          badge.onclick = e => { e.stopPropagation(); download(filePath(newest), newest.name); };
        }
      };
      row.querySelector('.zivora-revision')?.remove();
      card.dataset.latest = newest.id;
      card.after(badge);
    }
  }

  function syncRoomRetries(current) {
    if (!current?.messages || !agents.get(current.agentId)?.chat?.is_group) return;
    const messages = [...current.messages.values()];
    const latest = messages.findLast(m => m.role === 'user' && !m.superseded);
    const retried = new Set(messages.filter(m => m.job_id?.startsWith('room_retry_')).map(m => m.request_message_id));
    const batches = roomBlockers(messages);
    const live = new Set();
    for (const batch of batches.values()) {
      if (batch[0].room_blocked_request !== latest?.id) continue;
      const row = document.querySelector('[data-row-key^="'+CSS.escape(batch[0].id)+'@"] .sand-message-block');
      if (!row) continue;
      for (const m of batch) {
        if (retried.has(m.job_id)) continue;
        live.add(m.job_id);
        if (row.querySelector('[data-room-retry="'+CSS.escape(m.job_id)+'"]')) continue;
        const box=document.createElement('div');
        box.className='z-resume';
        box.dataset.roomRetry=m.job_id;
        const button=document.createElement('button');
        button.type='button';
        button.textContent='重试 · '+m.author;
        button.onclick=async()=>{
          if (watched!==current || button.disabled) return;
          button.disabled=true;
          try {
            const result=await json(chatPath(current.chatId)+'/room-retry/'+encodeURIComponent(m.job_id),'POST',{});
            button.textContent=result.replayed?'已交办，请查看进度':'已交给'+m.author;
          } catch(error) {
            if (error.status===409) button.textContent='分工有变化，请核对最新进度';
            else {button.disabled=false;button.textContent='重新确认 · '+m.author;}
          }
        };
        box.append(button);
        row.append(box);
      }
    }
    for (const box of document.querySelectorAll('[data-room-retry]')) {
      if (!live.has(box.dataset.roomRetry)) box.remove();
    }
  }

  function syncResume(current) {
    const notice=current?.notice;
    if(!notice?.id?.startsWith('error-'))return;
    const row=document.querySelector('[data-row-key^="'+CSS.escape(notice.id)+'@"] .sand-message-block');
    if(!row || row.querySelector('.z-resume'))return;
    if(!notice.context){
      notice.context=json(chatPath(current.chatId)+'/resume')
        .then(({pending})=>{
          if(watched!==current || current.notice!==notice || !pending ||
             notice.id!=='error-'+pending.turn_id)return;
          notice.pending=pending;
          syncResume(current);
        }).catch(()=>{notice.context=null});
      return;
    }
    const task=notice.pending;
    if(!task)return;
    const box=document.createElement('div');
    box.className='z-resume';
    const review=document.createElement('details');
    const summary=document.createElement('summary');
    const older=task.reports.filter(r=>r.request_id!==(task.basis_request_id||task.request_id)).length;
    summary.textContent=older?'查看最新要求和已有回报':'查看上次要求';
    review.append(summary);
    const detail=document.createElement('p');
    detail.textContent=task.latest||'附件和要求保留在原对话中。';
    review.append(detail);
    if(task.reports.length){
      const outcomes={completed:'已完成',partial:'部分完成',blocked:'遇到阻碍',cancelled:'已取消'};
      for(const report of task.reports){
        const evidence=document.createElement('p');
        const earlier=report.request_id!==(task.basis_request_id||task.request_id);
        const state=report.state==='delivery_failed'?'回报未送达':report.state==='cancelled'?'已取消':
          outcomes[report.outcome]||'待核对';
        const files=report.file_ids?.length;
        evidence.textContent=[report.partner||'伙伴',earlier?'按先前要求':'',state,
          files?files+' 个文件':''].filter(Boolean).join(' · ');
        review.append(evidence);
      }
      if(older){
        const note=document.createElement('p');
        note.textContent='继续时会先核对哪些结果需要更新。';
        review.append(note);
      }
    }
    const button=document.createElement('button');
    button.type='button';
    button.textContent='继续处理';
    button.onclick=async()=>{
      if(watched!==current || current.notice!==notice || button.disabled)return;
      button.disabled=true;
      button.textContent='正在接续…';
      try{
        await json(chatPath(current.chatId)+'/resume','POST',{
          turn_id:task.turn_id,request_id:task.request_id,client_surface:handset?'mobile':'desktop'
        });
        button.textContent='已提交';
        if(watched===current)reconcileActivity(current);
      }catch(error){
        const stale=/\(409\)/.test(error.message);
        button.textContent=stale?'进度有变化，请查看最新消息':'重新接续';
        button.disabled=stale;
        if(stale)reconcileActivity(current);
      }
    };
    box.append(review,button);
    row.append(box);
  }

  window.addEventListener('zivora-week-changed',()=>{if(watched) void refreshPlans(watched)});
  async function refreshPlans(current) {
    const chat = agents.get(current.agentId)?.chat;
    if (!chat || chat.is_group || !current.messages.size) return;
    const stamp = current.planRequest = Symbol();
    try {
      const week = await json('/api/memory/week');
      if (watched !== current || stamp !== current.planRequest) return;
      current.plans = week.personal_plans.filter(p => p.source_message_id && current.messages.has(p.source_message_id));
      syncPlanCards();
    } catch { /* The conversation remains usable while the calendar reconnects. */ }
  }

  function syncPlanCards() {
    for (const table of document.querySelectorAll('.sand-message[data-role="assistant"] table:not(.z-product-list)')) {
      const columns = [...table.querySelectorAll('thead th')].map(x => x.textContent.trim());
      if (columns.join('|') === '商品|价格|店铺|规格') table.classList.add('z-product-list');
    }
    const messages = [...watched.messages.values()];
    for (const draft of messages) {
      if (draft.kind !== 'openmuse.email_draft' || draft.data?.route?.providerIdentifier !== 'local-mailpit') continue;
      const row = document.querySelector('[data-row-key^="'+CSS.escape(draft.id)+'@"]');
      for (const button of row?.querySelectorAll('button') ?? []) {
        if (button.textContent.trim() !== '发送') continue;
        const walker = document.createTreeWalker(button, NodeFilter.SHOW_TEXT);
        while (walker.nextNode()) if (walker.currentNode.textContent.trim()==='发送') {
          walker.currentNode.textContent='测试投递';
          button.setAttribute('aria-label','投递到本机测试邮箱');
          break;
        }
      }
    }
    const cards = new Map();
    for (const plan of watched.plans ?? []) {
      const start = messages.findIndex(m => m.id === plan.source_message_id);
      if (start < 0) continue;
      let anchor;
      for (const m of messages.slice(start + 1)) {
        if (m.role === 'user') break;
        if (m.role === 'assistant' && m.text && !m.proactive && m.status === 'completed') anchor = m.id;
      }
      if (!anchor) continue;
      const row = document.querySelector('[data-row-key^="'+CSS.escape(anchor)+'@"] .sand-message-block');
      if (!row) continue;
      if (!cards.has(row)) cards.set(row, []);
      cards.get(row).push(plan);
    }
    for (const el of document.querySelectorAll('.z-chat-plans')) if (!cards.has(el.parentNode)) el.remove();
    for (const [row,plans] of cards) {
      const old = row.querySelector('.z-chat-plans');
      const key = JSON.stringify(plans.map(p=>[p.key,p.revision,p.leads]));
      if (old?.dataset.version === key) continue;
      const card = document.createElement('button');
      card.type='button';
      card.className='z-chat-plans';
      card.dataset.version=key;
      const title=document.createElement('strong');
      title.textContent='本周日程  ›';
      card.append(title);
      for (const plan of plans.sort((a,b)=>a.start_at-b.start_at)) {
        const detail=document.createElement('span');
        detail.textContent=plan.detail;
        card.append(detail);
        const alert=document.createElement('small');
        alert.textContent=plan.leads?.length ? plan.leads.map(sec=>sec===0?'准时提醒':'提前 '+(sec%86400===0?sec/86400+' 天':sec%3600===0?sec/3600+' 小时':sec/60+' 分钟')+'提醒').join(' · ') : '设置提醒';
        card.append(alert);
      }
      card.onclick=e=>{e.stopPropagation();window.dispatchEvent(new Event('zivora-open-week'))};
      if (old) old.replaceWith(card); else row.append(card);
    }
  }

  function syncSteps() {
    if (!watched) return;
    for (const {anchor, reports, versions, room} of reportGroups(watched.messages.values()).groups.values()) {
      if (!anchor) continue;
      const nonce = noncesByMessage.get(anchor);
      const row = document.querySelector('[data-row-key^="'+CSS.escape(anchor)+'@"] .sand-message-block') ||
        (nonce && document.querySelector('[data-row-key="nonce:'+CSS.escape(nonce)+'"] .sand-message-block'));
      if (!row) continue;
      const old = row.querySelector('.z-reports');
      const ids = reports.flat().map(r => r.id).join(' ');
      if (old?.dataset.reports === ids) continue;
      const fold = document.createElement('details');
      fold.className = 'z-steps z-reports';
      const title = document.createElement('summary');
      fold.dataset.reports = ids;
      fold.open = old?.open || false;
      title.textContent = (room ? '查看此前提问的回复 · ' : '查看伙伴核对记录 · ') + reports.flat().length;
      fold.append(title);
      reports.forEach(batch => {
        const list = document.createElement('ol');
        if (versions.length > 1) {
          const version = document.createElement('strong');
          const index=versions.indexOf(batch[0].request_message_id);
          version.textContent = index===versions.length-1?'按最后一次要求核对':'修改前 · 第 '+(index+1)+' 版';
          fold.append(version);
        }
        for (const report of batch) {
          const line = document.createElement('li');
          line.textContent = report.author + ' · ' + report.text;
          for(const file of report.files??[]){
            const link=document.createElement('button');
            link.type='button';
            link.textContent='下载此版 · '+file.name;
            link.style.cssText='display:block;min-height:44px;text-align:left;overflow-wrap:anywhere;color:inherit;background:transparent;border:0;padding:0;text-decoration:underline;text-underline-offset:4px;cursor:pointer';
            link.onclick=()=>download(filePath(file),file.name);
            line.append(link);
          }
          list.append(line);
        }
        fold.append(list);
      });
      if (old) old.replaceWith(fold);
      else row.append(fold);
    }
    for (const group of workSteps(watched.messages.values()).values()) {
      const steps=group.slice(1,-1);
      if (!steps.length) continue;
      const row = document.querySelector('[data-row-key^="'+CSS.escape(group[0].id)+'@"] .sand-message-block');
      if (!row) continue;
      let fold=row.querySelector('.z-steps');
      if (!fold) {
        fold=document.createElement('details');
        fold.className='z-steps';
        fold.append(document.createElement('summary'),document.createElement('ol'));
        row.append(fold);
      }
      if (fold.lastChild.childElementCount===steps.length && steps.every((m,i)=>fold.lastChild.children[i].textContent===m.text)) continue;
      fold.firstChild.textContent='另有 '+steps.length+' 条进展';
      fold.lastChild.replaceChildren(...steps.map(m=>{
        const item=document.createElement('li');
        item.textContent=m.text;
        return item;
      }));
    }
  }

  function syncSidebarSleeping() {
    mountTools();
    if(preview && (!preview.button.isConnected || preview.agentId!==(watched?.agentId ?? selectedAgentId))) closePreview();
    syncSteps();
    if (watched) syncPlanCards();
    syncRoomRetries(watched);
    syncResume(watched);
    syncRevisions();
    syncCollection();
    const selected = document.querySelector('[data-agent-id][aria-current="page"]')?.dataset.agentId
      ?? watched?.agentId ?? selectedAgentId;
    const active = selected && selected===watched?.agentId ? watched : null;
    const mode = tideMode(active);
    const face = mode==='background' ? 'working' : mode==='streaming' ? 'idle' :
      mode || active?.reaction || 'idle';
    const mark = document.querySelector('main.sand-chat .sand-activity-mark');
    if(mark!==observedMark){
      markVisibility.disconnect();
      observedMark=mark;
      if(mark)markVisibility.observe(mark);
    }
    if(mark&&active) oceanMark(mark.querySelector('.sand-grok-bot-mark'),selected,face==='idle'?'active':face);
    syncTide(mode);
    for (const mark of document.querySelectorAll('.sand-author-run__avatar')) {
      const id = mark.closest('[data-row-key]')?.dataset.rowKey?.split('@')[0];
      const message = watched?.messages.get(id);
      if (!message?.proactive || !message.author) continue;
      const peer = [...agents].find(([,v]) => v.bot?.name === message.author || v.chat?.title === message.author);
      oceanMark(mark, peer?.[0] || 'peer:' + message.author, 'idle');
    }
    for (const request of watched?.requests.values() ?? []) {
      if (request.type !== 'Takeover' || request.data?.target !== 'browser') continue;
      const row = document.querySelector('[data-row-key^="' + CSS.escape(request.id) + '@"]');
      row?.querySelector('.sand-message-card')?.classList.add('zivora-handoff');
    }
    const chat = document.querySelector('main.sand-chat');
    if (chat) {
      const welcome = chat.querySelector('.zivora-welcome');
      const empty = !chat.querySelector('.sand-chat-header__avatar, [data-row-key]') &&
        [...chat.querySelectorAll('span')].some(el => el.textContent === '还没有消息');
      if (!empty) welcome?.remove();
      else if (!welcome) {
        const greeting = document.createElement('div');
        greeting.className = 'zivora-welcome';
        const friend = document.createElement('i');
        oceanMark(friend, 'ocean', 'idle');
        greeting.append(friend);
        chat.append(greeting);
      }
    }
    // A virtualized sidebar row can disappear or be reused while the chat stays open.
    if (selected && agents.has(selected)) {
      window.zivoraAgentId = selected;
      const {pet,style,botId}=seaSpecies(selected);
      window.zivoraDesktop?.sync(watched, insertDraft, {face,speciesId:pet,style,botId,live:active?.source?.readyState===EventSource.OPEN});
    }
    for (const button of document.querySelectorAll('[data-shell-region="sidebar"] button[aria-label], nav button[aria-label], aside button[aria-label]')) {
      const label = (button.getAttribute('aria-label') || '').trim();
      const entry = [...agents.entries()].find(([, v]) => {
        const title = (v.chat?.title ?? v.bot?.name ?? '').trim();
        return title && (label === title || label.startsWith(title + ' ') || label.startsWith(title + ',') || label.startsWith(title + '，') || label.startsWith(title + '·'));
      });
      const id = entry?.[0];
      const chat = entry?.[1]?.chat;
      const isActive = (!!chat?.id && watched?.chatId === chat.id) || button.getAttribute('aria-current') === 'page';
      if (isActive && id) sleepingAgents.delete(id);
      const hasUnreadDot = !!button.querySelector('[aria-label*="未读"], [title*="未读"]') || chat?.proactive_unread === true;
      const seaId = button.dataset.agentId || id;
      const isRunning = !!seaId && selected===seaId && face!=='idle';
      const isSleeping = !isActive && !isRunning && ((!!id && sleepingAgents.has(id)) || hasUnreadDot);
      // Group rows use a composite avatar instead of a single partner mark.
      const mark = button.querySelector('.sand-group-avatar, .sand-grok-bot-mark');
      oceanMark(mark, seaId, isRunning ? face : isActive ? 'active' : isSleeping ? 'sleep' : 'idle');
      if (isSleeping) {
        button.setAttribute('data-orca-sleeping', 'true');
        if (mark) {
          mark.setAttribute('data-grok-state', 'sleeping');
          mark.setAttribute('data-paused', 'true');
        }
      } else {
        button.removeAttribute('data-orca-sleeping');
        if (mark?.getAttribute('data-grok-state') === 'sleeping') {
          mark.setAttribute('data-grok-state', 'idle');
          mark.removeAttribute('data-paused');
        }
      }
    }
  }

  document.addEventListener('zivora-pet',syncSidebarSleeping);
  let sleepRaf = 0;
  new MutationObserver(() => {
    if (sleepRaf) return;
    sleepRaf = requestAnimationFrame(() => { sleepRaf = 0; syncSidebarSleeping();
      if (watched?.viewBoundary != null) acknowledgeVisible(watched);
    });
  }).observe(document.documentElement, { childList: true, subtree: true });

  function acknowledgeVisible(current) {
    if (!current?.ready || current !== watched || document.hidden || current.checkFrame) return;
    current.checkFrame = requestAnimationFrame(() => {
      current.checkFrame = null;
      if (current !== watched || document.hidden) return;
      const stage = document.querySelector('main')?.getBoundingClientRect();
      if (!stage) return;
      const newest = [...current.messages.values()].reverse().find(message => {
        if (!message.proactive || current.acknowledged.has(message.id)) return false;
        const key = CSS.escape(message.id);
        const entry = document.querySelector(`[data-entry-id="${key}"], [data-row-key^="${key}@"], .z-reports[data-reports~="${key}"]`);
        const bounds = entry?.checkVisibility() ? entry.getBoundingClientRect() : null;
        return bounds && bounds.bottom > Math.max(0, stage.top) &&
          bounds.top < Math.min(innerHeight, stage.bottom);
      });
      if (!newest) return;
      current.acknowledged.add(newest.id);
      json(chatPath(current.chatId) + '/read', 'POST', { through_message_id: newest.id })
        .then(result => { if (!result.proactive_unread) current.viewBoundary = null; })
        .catch(() => current.acknowledged.delete(newest.id));
    });
  }
  document.addEventListener('scroll', () => acknowledgeVisible(watched), true);
  document.addEventListener('visibilitychange', () => acknowledgeVisible(watched));

  // Compare the visible turn with the authoritative completion on the server.
  // A second device can finish a turn while this chat still looks idle.
  async function verifyVisibleTurn() {
    if (!mobileView() || document.hidden) return;
    // Restoring the selected row can read a one-off transcript without openAgentTail.
    // Only attach to the actual visible row; never fall back to a different assistant.
    const selected = document.querySelector('[data-agent-id][aria-current="page"]')?.dataset.agentId;
    const chat = agents.get(selected)?.chat;
    if (!watched && chat && document.querySelector('button[aria-label="查看对话详情"]')) {
      try {
        await watch(selected, chat.id);
        if (watched?.chatId === chat.id && watched.ready) publishTranscript(watched);
      } catch { /* Retry on visibility change or the next check. */ }
      return;
    }
    const current = watched;
    if (!current?.ready || current.checking || [...pendingSends.values()].some(item => item.chatId === current.chatId)) return;
    const count = current.eventCount;
    current.checking = true;
    try {
      const status = await json(chatPath(current.chatId) + '/status');
      if (watched !== current || current.eventCount !== count) return;
      // Refresh if *any* later event was missed, including peer reports and stops.
      if (Number.isFinite(status.seq) && status.seq > (current.cursor ?? 0)) {
        resyncStream(current);
        return;
      }
      const previous = [...current.requests.keys()].join(',');
      restoreWork(current, status);
      if (previous !== [...current.requests.keys()].join(',')) publishTranscript(current);
    } catch { /* Retain the visible conversation until the next account update. */ }
    finally { current.checking = false; }
  }
  document.addEventListener('visibilitychange', verifyVisibleTurn);
  if (mobileView()) setInterval(verifyVisibleTurn, 15000);

  let tailRequest = 0;
  async function watch(agentId, chatId) {
    if (new URLSearchParams(location.search).has('debug')) console.info('[orca] watch', agentId, chatId, 'cached:', watched?.chatId);
    if (watched?.agentId === agentId && watched.chatId === chatId) return watched.initial;
    watched?.cancelInitial?.();
    clearTimeout(watched?.statusTimer);
    clearTimeout(watched?.connectionTimer);
    watched?.source?.close();
    const chat = agents.get(agentId)?.chat;
    const current = { agentId, chatId, eventCount: 0, workers: new Map(), messages: new Map(), requests: new Map(), artifacts: [], acknowledged: new Set(),
      viewBoundary: chat?.proactive_unread ? (chat.unread_since || chat.updated_at) * 1000 - 1 : null };
    selectedAgentId = agentId;
    watched = current;
    document.documentElement.removeAttribute("data-orca-settled");
    if(handset) localStorage.setItem('zivora.active.'+account.user.id,chatId);
    document.dispatchEvent(new Event('orca-bot-selected'));
    syncSidebarSleeping();
    refreshRoutineSummary(current);
    current.initial = (async () => {
      const result = await json('/api/library?chat_id=' + encodeURIComponent(chatId));
      if (watched !== current) return { entries: [], nextBeforeSeq: null };
      const source = await openStream(chatId, current);
      if (watched !== current) { source?.close(); return { entries: [], nextBeforeSeq: null }; }
      current.source = source;
      current.artifacts = result.artifacts;
      return new Promise((resolve, reject) => {
        const disconnected = () => {
          if (watched !== current) return;
          // EventSource resumes with Last-Event-ID. Only replace a permanently closed stream.
          if (source.readyState === EventSource.CONNECTING) {
            if (current.ready) {
              syncSidebarSleeping();
              if (!current.connectionTimer) current.connectionTimer = setTimeout(() => {
                current.connectionTimer = null;
                if (watched === current && source.readyState !== EventSource.OPEN && !current.notice)
                  showFailure(current, 'connection-' + chatId, '正在恢复对话同步，已提交的消息无需重发。');
              }, 3500);
            }
            return;
          }
          if (!current.ready) {
            clearTimeout(initialTimer);
            watched = null;
            reject(new Error('Orca conversation stream disconnected'));
            return;
          }
          showFailure(current, 'connection-' + chatId, '连接中断，正在重新连接。');
          resyncStream(current);
        };
        const initialTimer = setTimeout(() => { source.close(); disconnected(); }, 15000);
        current.cancelInitial = () => {
          clearTimeout(initialTimer);
          resolve({ entries: [], nextBeforeSeq: null });
        };
        source.onerror = disconnected;
        source.onopen = () => {
          if (watched !== current || !current.ready) return;
          clearTimeout(current.connectionTimer);
          current.connectionTimer = null;
          if (current.notice?.id === 'connection-' + chatId) {
            current.notice = null;
            publishTranscript(current);
          }
          syncSidebarSleeping();
          reconcileActivity(current);
        };
        source.onmessage = event => {
          if (watched !== current) return;
          current.eventCount++;
          const data = JSON.parse(event.data);
          if (data.type === 'snapshot') current.cursor = data.seq ?? 0;
          else if (event.lastEventId) current.cursor = Math.max(current.cursor ?? 0, Number(event.lastEventId));
          if (new URLSearchParams(location.search).has('debug')) console.info('[orca] sse2', data && data.type);
          if (new URLSearchParams(location.search).has('debug')) console.info('[orca] sse', data && data.type);
          const { id, type } = data;
          const message = current.messages.get(id);
          switch (type) {
            case 'snapshot':
              clearTimeout(initialTimer);
              current.notice = null;
              current.workers.clear();
              for (const item of data.messages) trackWorker(current, item);
              current.messages = new Map(data.messages.map(item => [item.id, item]));
              restoreWork(current, data);
              void refreshPlans(current);
              break;
            case 'request':
              current.requests.set(data.request.id, data.request);
              setActivity(current, 'waiting');
              break;
            case 'request_closed':
              current.requests.delete(id);
              pendingRequests.delete(id);
              if (!current.requests.size) reconcileActivity(current);
              break;
            case 'message': {
              const scheduled = !!current.scheduledTurn && data.message.turn_id === current.scheduledTurn;
              if (scheduled && data.message.role === 'assistant') {
                if (data.message.status === 'in_progress' || !data.message.text) return;
                data.message.proactive = true;
              }
              if (data.message.proactive && current.viewBoundary === null) {
                current.viewBoundary = data.message.created_at * 1000 - 1;
              }
              if (data.message.room_prompt) reconcileActivity(current);
              trackWorker(current, data.message);
              current.messages.set(data.message.id, data.message);
              if (data.message.kind === 'openmuse.file') {
                json('/api/library?chat_id=' + encodeURIComponent(current.chatId)).then(({artifacts}) => {
                  if (watched !== current) return;
                  current.artifacts = artifacts;
                  syncRevisions();
                }).catch(() => {});
              }
              if (data.message.role === 'assistant' && data.message.text) {
                updateRowPreview(current.agentId, data.message.text);
              }
              const toolCalls = data.message.tool_calls;
              if (data.message.role === 'assistant' && toolCalls?.length && current.phase !== 'waiting') {
                const call = toolCalls[toolCalls.length - 1];
                setActivity(current, 'working', call.activity ? mapActivity('working', 'set_status', { text: call.activity }) : mapActivity('working', call.name, call.args || { preview: call.preview }));
              } else if (data.message.role === 'tool' && current.phase !== 'waiting') {
                if (data.message.tool === 'manage_routine') refreshRoutineSummary(current);
                const worker = workerActivity(current);
                if (worker) setActivity(current, 'working', worker);
                else if (data.message.status === 'completed' && !data.message.error &&
                         ['export_calendar_file', 'draft_email', 'revise_email'].includes(data.message.tool)) {
                  const text = data.message.tool === 'export_calendar_file' ? '正在整理日历文件' : '正在整理邮件草稿';
                  setActivity(current, 'working', mapActivity('working', 'set_status', { text }));
                } else if (data.message.status === 'completed' && !data.message.error &&
                    !['tool_search','set_status'].includes(data.message.tool)) {
                  const text = data.message.tool === 'consult_phone' ? '正在整理手机返回的结果' : '正在核对结果';
                  setActivity(current, 'working', mapActivity('working', 'set_status', { text }));
                } else if (data.message.status === 'completed' || data.message.error) {
                  setActivity(current, 'thinking', mapActivity('thinking'));
                }
              } else if (data.message.role === 'assistant' && data.message.status === 'in_progress') {
                setActivity(current, data.message.text ? 'streaming' : 'thinking',
                  data.message.text ? undefined : mapActivity('thinking'));
              }
              if (data.message.role === 'user' && data.message.client_message_id) {
                for (const pending of pendingSends.values()) {
                  if (pending.chatId === current.chatId && pending.receipt === data.message.client_message_id) {
                    pending.messageId = data.message.id;
                    rememberEcho(data.message.id, pending.nonce);
                    break;
                  }
                }
              }
              break;
            }
            case 'delta':
              if (message?.role === 'assistant') {
                message.text = (message.text ?? '') + data.text;
                setActivity(current, 'streaming');
                // Preserve every delta but only rebuild once per WebView frame.
                // Terminal messages and requests flush immediately, even in background.
                if (mobileView() && current.ready) {
                  current.pendingFrame ??= requestAnimationFrame(() => {
                    current.pendingFrame = null;
                    if (watched === current) publishTranscript(current);
                  });
                  return;
                }
              }
              break;
            case 'thinking':
              setActivity(current, 'thinking', mapActivity('thinking'));
              return;
            case 'patch':
              if (message) Object.assign(message, data.changes);
              break;
            case 'turn':
              if (data.state === 'running') {
                current.notice = null;
                current.scheduledTurn = data.source === 'schedule' ? data.turn_id : null;
                setActivity(current, 'thinking', mapActivity('thinking'));
              } else {
                settleActivity(current, data);
                void refreshPlans(current);
              }
              return;
            default:
              return;
          }
          if (current.ready) {
            publishTranscript(current);
          } else {
            current.ready = true;
            current.cancelInitial = null;
            resolve(currentTranscript(current));
          }
          acknowledgeVisible(current);
        };
      });
    })().catch(error => {
      if (watched === current) watched = null;
      throw error;
    });
    return current.initial;
  }

  async function scheduleRows(agentId) {
    const chat = agents.get(agentId)?.chat;
    if (!chat) return [];
    return (await json('/api/activity')).scheduled.filter(row => row.chat_id === chat.id);
  }

  function nativeSchedule(record) {
    const localTime = new Intl.DateTimeFormat('zh-CN', { timeZone: record.timezone,
      hour: '2-digit', minute: '2-digit' });
    const millis = timestamp => timestamp == null ? null : timestamp * 1000;
    let schedule = '';
    let triggerDescription;
    if (record.kind === 'event') {
      triggerDescription = `收到外部事件 · ${record.event_type}`;
    } else if (record.kind === 'every') {
      const minutes = record.every_minutes;
      triggerDescription = `每 ${minutes} 分钟`;
      if (60 % minutes === 0) schedule = `*/${minutes} * * * *`;
      else if (minutes % 60 === 0 && 24 % (minutes / 60) === 0) schedule = `0 */${minutes / 60} * * *`;
    } else if (record.kind === 'daily') {
      const [hour, minute] = record.daily.split(':').map(Number);
      schedule = `${minute} ${hour} * * ${record.weekdays?.map(day => day % 7).join(',') || '*'}`;
      triggerDescription = `${record.weekdays ? '指定日期' : '每天'} ${record.daily}`;
    } else {
      triggerDescription = localTime.format(millis(record.at));
    }
    return {
      id: record.id, name: record.watch && record.watch_url ? new URL(record.watch_url).hostname : record.prompt.slice(0, 60),
      prompt: record.prompt,
      trigger: record.kind === 'event' ? { type: 'webhook' } : { type: 'cron', schedule, timezone: record.timezone },
      triggerDescription, isEnabled: !record.paused, createdAt: millis(record.created_at),
      lastRunAt: millis(record.last_run), nextRunAt: millis(record.next_run),
      runs: [], filePath: '',
    };
  }

  async function getAgentAutomations({ id }) {
    return (await scheduleRows(id)).map(nativeSchedule);
  }

  async function mutateAutomation({ id, automationId }, action) {
    const rows = await scheduleRows(id);
    if (!rows.some(row => row.id === automationId)) throw new Error('这条例行任务已不存在。');
    const route = '/api/schedules/' + encodeURIComponent(automationId);
    await json(route + (action ? '/' + action : ''), action ? 'POST' : 'DELETE');
    if (action !== 'run') return getAgentAutomations({ id });
  }

  const rpc = {
    getAgentAutomations,
    setAgentAutomationEnabled: args => mutateAutomation(args, args.isEnabled ? 'resume' : 'pause'),
    deleteAgentAutomation: args => mutateAutomation(args),
    runAgentAutomationNow: args => mutateAutomation(args, 'run'),
    async sendDraft(args) {
      const id = args.entryId ?? args.id;
      if (!id) throw new Error('Unknown draft');
      return json('/api/drafts/' + encodeURIComponent(id) + '/send', 'POST',
        args.draft ? { draft: args.draft } : {});
    },
    async discardDraft(args) {
      const id = args.entryId ?? args.id;
      if (!id) throw new Error('Unknown draft');
      return json('/api/drafts/' + encodeURIComponent(id) + '/discard', 'POST');
    },
    getForeverBoxStatus: computerStatus,
    async ensureForeverBox(args) {
      const agentId = args.agentId ?? args.id;
      const state = await computerStatus({ agentId });
      if (args.wake !== false && state.vncUrl && agents.get(agentId)?.chat) {
        await json('/api/control/wake/' + encodeURIComponent(agents.get(agentId).chat.id), 'POST');
        return computerStatus({ agentId });
      }
      return state;
    },
    handBackForeverBox() {},
    setScreenSeat: () => true,
    listAgents: roster,
    countAgents: async () => (await roster()).length,
    getMainAgent: async () => {
      const rows = await roster();
      return { agentId: firstChat?.id ?? rows[0]?.id };
    },
    resolveAgentCreation: () => ({ kind: 'temporal', scope: 'personal' }),
    async createAgent(args) {
      const look = window.zivoraDesktop.creationLook();
      const bot = await json('/api/bots', 'POST', profile(args));
      if(look) window.zivoraDesktop.save(bot.id,look);
      const chat = await json('/api/chats', 'POST', {
        title: bot.name,
        bot_id: bot.id,
        kickstart: args?.introductionSuppressed !== true,
      });
      return { agent: toAgent(chat.id, chat.title, chat, bot), transcript: [] };
    },
    async updateAgent(args) {
      const id = args.agentId ?? args.id;
      const previous = agents.get(id);
      const changes = args.patch ?? args.changes ?? args;
      const values = profile(changes);
      const bot = previous?.bot && await json('/api/bots/' + previous.bot.id, 'PATCH', values);
      let chat = previous?.chat;
      if (chat && values.name) chat = await json(chatPath(chat.id), 'PATCH', { title: values.name });
      return { agent: toAgent(id, chat?.title ?? bot?.name, chat, bot) };
    },
    async getAgentTranscriptTail(args) {
      const id = args.id ?? args.agentId;
      const chat = agents.get(id)?.chat;
      if (!chat) return { entries: [], nextBeforeSeq: null };
      const current = watched;
      if (current?.chatId === chat.id) return current.initial.then(() => currentTranscript(current));
      const { artifacts } = await json('/api/library?chat_id=' + encodeURIComponent(chat.id));
      return readTranscript(chat.id, artifacts);
    },
    async openAgentTail(args) {
      const request = ++tailRequest;
      const agentId = args.id ?? args.agentId;
      const chat = agents.get(agentId)?.chat;
      if (chat) {
        const state = await computerStatus({ agentId });
        if (request !== tailRequest) return { entries: [], nextBeforeSeq: null };
        publish('forever-box', state);
      }
      if (!chat) {
        watched?.cancelInitial?.();
        clearTimeout(watched?.statusTimer);
    clearTimeout(watched?.connectionTimer);
        watched?.source?.close();
        selectedAgentId = agentId;
        watched = null;
        document.dispatchEvent(new Event('orca-bot-selected'));
        syncSidebarSleeping();
        return { entries: [], nextBeforeSeq: null };
      }
      return watch(agentId, chat.id);
    },
    async sendPrompt(args) {
      const { agentId, clientNonce, prompt } = args;
      const key = clientNonce && sendKey(agentId, clientNonce);
      if (key && accepted.has(key)) return accepted.get(key);
      const pending = { nonce: clientNonce };
      const crop = window.zivoraSelection?.get(agentId);
      // Reserve the nonce before watch() or chat creation can yield.
      const promise = Promise.resolve().then(async () => {
        const agent = agents.get(agentId);
        if (!agent) throw new Error('Orca conversation was not found');
        if (!agent.chat) {
          agent.chat = await json('/api/chats', 'POST', { title: agent.bot.name, bot_id: agent.bot.id });
        }
        if (handset && !agent.chat.phone_task_id && !agent.chat.is_group && !agent.chat.member_ids?.length) {
          agent.chat = await json(chatPath(agent.chat.id) + '/phone', 'POST', {});
        }
        await watch(agentId, agent.chat.id);
        pending.chatId = agent.chat.id;
        const attachments = (args.attachmentPaths ?? []).map(uploadId).filter(Boolean);
        if (crop) {
          const form = new FormData();
          form.append('file', crop);
          attachments.push((await json('/api/uploads', 'POST', form)).id);
        }
        const payload = { text: prompt, attachments,
          client_surface: handset || navigator.userAgentData?.mobile || /Android|iPhone|iPad/.test(navigator.userAgent)
            ? 'mobile' : 'desktop' };
        const linked = handset && agent.chat.phone_task_id && !agent.chat.is_group && !agent.chat.member_ids?.length;
        if (linked) payload.phone_task_id = agent.chat.phone_task_id;
        if (clientNonce && crypto.subtle && (linked || agent.chat.member_ids?.length || agent.chat.is_group || !attachments.length))
          payload.client_message_id = pending.receipt = await receiptId(clientNonce);
        const submit = async () => {
          const path = chatPath(pending.chatId);
          for (let attempt = 0; ; attempt++) {
            try {
              const result = await json(path + '/messages', 'POST', payload);
              if (pending.receipt && !result?.message_id) throw new SyntaxError('Missing submission receipt');
              return result;
            } catch (error) {
              // A gateway can lose the response after the server commits the send.
              // Only replay an identical, keyed request after a confirmed miss.
              const uncertain = error instanceof TypeError || error instanceof SyntaxError ||
                error.name === 'TimeoutError' || [408, 500, 502, 503, 504].includes(error.status);
              if (!pending.receipt || !uncertain) throw error;
              if (pending.messageId) return { message_id: pending.messageId };
              let receipt;
              try {
                receipt = await json(path + '/receipts/' + pending.receipt);
              } catch {
                if (pending.messageId) return { message_id: pending.messageId };
                throw error;
              }
              if (receipt?.message_id) return receipt;
              if (pending.messageId) return { message_id: pending.messageId };
              if (attempt || receipt?.message_id !== null) throw error;
            }
          }
        };
        return submit()
          .then(result => {
            window.zivoraSelection?.sent(crop);
            const echoEntryId = result.message_id ?? pending.messageId;
            rememberEcho(echoEntryId, clientNonce);
            const current = watched;
            if (current?.agentId === agentId) publishTranscript(current);
            return { accepted: true, status: 'accepted', clientNonce, echoEntryId };
          });
      });
      pendingSends.set(key || pending, pending);
      if (key) accepted.set(key, promise);
      try { return await promise; }
      catch (error) {
        if (key) accepted.delete(key);
        if (watched?.agentId === agentId && watched.ready)
          showFailure(watched, 'send-' + clientNonce, '未能确认消息送达，请先核对最新对话，再决定是否重发。');
        throw error;
      } finally {
        pendingSends.delete(key || pending);
        // Receipts survive reloads on the server. Keep only a bounded fast path here.
        if (accepted.size > 512) {
          for (const old of accepted.keys()) {
            if (!pendingSends.has(old)) accepted.delete(old);
            if (accepted.size <= 512) break;
          }
        }
      }
    },
    async promptAcceptanceStatus({ clientNonce, agentId }) {
      const found = clientNonce && accepted.get(sendKey(agentId, clientNonce));
      if (found) return { outcome: 'found', record: await found };
      const chat = agents.get(agentId)?.chat;
      if (!chat || !clientNonce || !crypto.subtle) return { outcome: 'unknown-durability' };
      try {
        const id = await receiptId(clientNonce);
        const receipt = await json(chatPath(chat.id) + '/receipts/' + id);
        if (!receipt.message_id) return { outcome: 'not-found' };
        rememberEcho(receipt.message_id, clientNonce);
        return { outcome: 'found', record: { accepted: true, status: 'accepted', clientNonce,
          echoEntryId: receipt.message_id } };
      } catch { return { outcome: 'unknown-durability' }; }
    },
    async deleteChats(ids, deleteBots = false) {
      const list = Array.isArray(ids) ? ids.filter(item => typeof item === 'string' && item) : [];
      const failed = [];
      let ok = false;
      for (const id of list) {
        try {
          const entry = agents.get(id);
          const chatId = entry?.chat?.id ?? (id.startsWith('bot_') ? null : id);
          const botId = entry?.bot?.id ?? (id.startsWith('bot_') ? id : null);
          // The backend cascades bot deletion. A chat never owns its siblings.
          if (deleteBots) {
            if (!botId || botId.startsWith('bot_guide_') || botId === 'bot_default_1') {
              failed.push(id);
              continue;
            }
            await json('/api/bots/' + encodeURIComponent(botId), 'DELETE');
          } else {
            if (!chatId) { failed.push(id); continue; }
            await json(chatPath(chatId), 'DELETE');
          }
          for (const [key, row] of agents) {
            if (deleteBots ? row.bot?.id !== botId : row.chat?.id !== chatId) continue;
            if (watched?.agentId === key || (row.chat && watched?.chatId === row.chat.id)) {
              watched.cancelInitial?.();
              clearTimeout(watched.statusTimer);
              watched.source?.close();
              watched = null;
              syncTide();
            }
            agents.delete(key);
            sleepingAgents.delete(key);
          }
          ok = true;
        } catch {
          failed.push(id);
        }
      }
      if (ok) {
        try {
          const updated = await roster();
          const nextActive = (watched?.agentId && updated.some(a => a.id === watched.agentId))
            ? watched.agentId
            : (updated[0]?.id ?? null);
          publish('agents', { agents: updated, activeAgentId: nextActive });
        } catch {}
      }
      // 删除失败原先是静默的（只回 {ok, failed}），用户只知道"没删掉"却不知道为什么。
      // 复用连接中断那套提示通道，把失败条数和原因摆到对话里。
      if (failed.length && watched) {
        showFailure(watched, 'delete-failed-' + failed.length,
          '有 ' + failed.length + ' 项没能删掉，刷新后仍会在列表里。常见原因是它名下还有别的会话或上传文件未清完。');
      }
      return { ok, failed };
    },
    async submitUserForm({ agentId, entryId, values, formValues, fieldValues, value }) {
      const pending = pendingRequests.get(entryId);
      if (!pending || pending.request.type !== 'AskForm') return false;
      let submitted = values ?? formValues ?? fieldValues ?? value ?? {};
      if (typeof submitted === 'string') {
        try { submitted = JSON.parse(submitted); } catch {}
      }
      const map = {};
      if (submitted && typeof submitted === 'object' && !Array.isArray(submitted)) {
        const source = submitted.values && typeof submitted.values === 'object' ? submitted.values : submitted;
        for (const [key, item] of Object.entries(source)) {
          if (item == null || typeof item !== 'object') map[key] = String(item ?? '');
        }
      } else if (Array.isArray(submitted)) {
        for (const item of submitted) {
          if (item && typeof item === 'object') {
            const key = item.id ?? item.name ?? item.field;
            if (key) map[key] = String(item.value ?? item.answer ?? '');
          }
        }
      }
      await json(chatPath(pending.chatId) + '/requests/' + encodeURIComponent(entryId), 'POST', { value: { values: map } });
      const current = watched;
      if (current?.chatId === pending.chatId) {
        current.requests.delete(entryId);
        publishTranscript(current);
      }
      pendingRequests.delete(entryId);
      return true;
    },
    async respondToRequest({ requestId, decision }) {
      const pending = pendingRequests.get(requestId);
      const chatId = pending?.chatId ?? watched?.chatId;
      if (!requestId || !chatId) return { ok: false };
      const answer = { approved: decision !== 'deny', remember: decision === 'always' };
      await json(chatPath(chatId) + '/requests/' + encodeURIComponent(requestId), 'POST', { value: answer });
      if (watched?.chatId === chatId) {
        watched.requests.delete(requestId);
        publishTranscript(watched);
      }
      pendingRequests.delete(requestId);
      return { ok: true };
    },
    async respondToWidget({ agentId, entryId, value, dismissed = false }) {
      const pending = pendingRequests.get(entryId);
      if (!pending || agents.get(agentId)?.chat?.id !== pending.chatId) return null;
      if (dismissed && pending.request.type !== 'AskUser') return null;
      if (pending.request.type === 'AskForm') {
        let submitted = value;
        if (typeof submitted === 'string') {
          try { submitted = JSON.parse(submitted); } catch {}
        }
        const map = {};
        if (submitted && typeof submitted === 'object' && !Array.isArray(submitted)) {
          const source = submitted.values && typeof submitted.values === 'object' ? submitted.values : submitted;
          for (const [key, item] of Object.entries(source)) {
            if (item == null || typeof item !== 'object') map[key] = String(item ?? '');
          }
        } else if (Array.isArray(submitted)) {
          for (const item of submitted) {
            if (item && typeof item === 'object') {
              const key = item.id ?? item.name ?? item.field;
              if (key) map[key] = String(item.value ?? item.answer ?? '');
            }
          }
        }
        await json(chatPath(pending.chatId) + '/requests/' + encodeURIComponent(entryId), 'POST', { value: { values: map } });
        const current = watched;
        if (current?.chatId === pending.chatId) {
          current.requests.delete(entryId);
          publishTranscript(current);
        }
        pendingRequests.delete(entryId);
        return true;
      }
      let values = value;
      if (typeof values === 'string' && values.startsWith('[')) {
        try { values = JSON.parse(values); } catch {}
      }
      values = (Array.isArray(values) ? values : [values]).filter(item => typeof item === 'string');
      let answer;
      const card = pending.card ?? pending.request.card;
      if (card) {
        const chosen = values[0];
        if (pending.request.type === 'Takeover' && ['open','打开工作电脑'].includes(chosen)) {
          closePreview();
          selectedHandoff = entryId;
          document.querySelector('button[aria-label="Bot 的电脑"][aria-pressed="false"]')?.click();
          return null;
        }
        const choice = pending.request.type === 'Takeover' && chosen === '取消接管' ? 'cancel' : chosen;
        const action = (card.actions ?? []).find(item => item.id === choice || item.label === chosen);
        if (!action || typeof action.answer !== 'object') return null;
        answer = action.answer;
      } else if (pending.request.type === 'Approval') {
        const choice = values[0];
        if (!['deny', 'once', 'always'].includes(choice) || (choice === 'always' && !pending.remember)) return null;
        answer = { approved: choice !== 'deny', remember: choice === 'always' };
      } else if (pending.request.data.steps?.length > 1) {
        const picks = dismissed ? pending.request.data.steps.map(()=>[]) : choicePicks(pending.request.data.steps, value);
        if (!picks) return null;
        answer = {picks};
      } else {
        if (pending.request.data.multi_select && values.length === 1) values = values[0].split('\n');
        const labels = new Set(pending.request.data.options.map(option => option.label));
        const selected = values.filter(value => labels.has(value));
        answer = { selected: pending.request.data.multi_select ? selected : selected.slice(0, 1),
          other: pending.request.data.allow_other ? values.find(value => !labels.has(value)) ?? '' : '' };
      }
      await json(chatPath(pending.chatId) + '/requests/' + encodeURIComponent(entryId), 'POST', { value: answer });
      const current = watched;
      if (current?.chatId === pending.chatId) {
        current.requests.delete(entryId);
        publishTranscript(current);
      }
      pendingRequests.delete(entryId);
      return { ok: true };
    },
    async interruptAgentRun({ id, agentId = id }) {
      const chat = agents.get(agentId)?.chat;
      if (chat) return json(chatPath(chat.id) + '/stop', 'POST');
    },
  };

  // Keep the native file viewer and its source tab. Never load generated code
  // in the host origin or put bearer credentials in an iframe URL.
  const previewFrames = new WeakMap();
  // Only a server-bound upload may use this host bridge. Ordinary HTML shares
  // the same opaque-origin sandbox but never acquires an MCP connection.
  const appFrames = new WeakMap();
  window.addEventListener('message', async event => {
    const app = appFrames.get(event.source);
    if (!app?.current() || event.origin !== 'null' || event.data?.jsonrpc !== '2.0') return;
    const {id,method,params={}} = event.data;
    const send = body => {
      if (app.current()) event.source.postMessage({jsonrpc:'2.0', ...body}, '*');
    };
    const reply = result => send({id,result});
    const reject = (code,message) => { if (id != null) send({id,error:{code,message}}); };
    const api = (path,body) => json('/api/mcp-apps/'+encodeURIComponent(app.server_id)+path,'POST',
      {...body,view_id:app.viewId});
    try {
      if (method === 'ping') return reply({});
      if (method === 'ui/initialize') {
        app.initializing = true;
        return reply({
          protocolVersion:'2026-01-26',hostInfo:{name:'Zivora',version:'1.0'},
          hostCapabilities:{serverTools:{},serverResources:{}},
          hostContext:{theme:matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light',
            displayMode:'inline',locale:navigator.language,timeZone:Intl.DateTimeFormat().resolvedOptions().timeZone},
        });
      }
      if (method === 'ui/notifications/initialized' && app.initializing) {
        app.ready = true;
        app.initializing = false;
        send({method:'ui/notifications/tool-input',params:{arguments:app.input}});
        if (app.result) send({method:'ui/notifications/tool-result',params:app.result});
        return;
      }
      if (!app.ready || id == null) return;
      if (method === 'tools/list') return reply({tools:app.tools.map(({confirm,...schema})=>schema)});
      if (method === 'tools/call') {
        const tool = app.tools.find(t => t.name === params.name);
        if (!tool || app.pending) return reject(-32602,'工具不可用或有正在处理的请求。');
        const args = params.arguments ?? {};
        if (typeof args !== 'object' || Array.isArray(args)) return reject(-32602,'参数格式不正确。');
        app.pending = true;
        try {
          if (tool.confirm && !window.confirm('允许 '+app.name+' 执行 '+tool.name+'？\n本次操作可能更改外部数据。\n\n'+JSON.stringify(args,null,2))) {
            return reject(-32001,'本次操作已取消。');
          }
          return reply(await api('/tools/call',{tool:tool.name,arguments:args,confirmed:tool.confirm}));
        } finally { app.pending = false; }
      }
      if (method === 'resources/read' && params.uri === app.uri) {
        return reply(await api('/resources/read',{uri:app.uri}));
      }
      return reject(-32601,'当前宿主未开放该操作。');
    } catch { reject(-32603,'调用失败，请检查服务连接和授权。'); }
  });
  // A page receives one capability for its own ID, never the account token.
  const pageFrames = new WeakMap();
  window.addEventListener('message', async event => {
    const target = pageFrames.get(event.source);
    const port = event.ports[0];
    if (!target?.current() || event.data?.type !== 'zivora-page' || !port) return;
    const {op, body} = event.data;
    if (!['read', 'action', 'comment', 'progress', 'revise'].includes(op)) return;
    try {
      const response = await request('/api/pages/' + target.id + (op === 'read' ? '' : '/' + op),
        op === 'read' ? 'GET' : 'POST', op === 'read' ? undefined : body);
      if (target.current()) port.postMessage({status:response.status, ...await response.json()});
    } catch { port.postMessage({status:503}); }
    finally { port.close(); }
  });
  async function openWebPreview(frame) {
    const src = frame.getAttribute('src');
    if (previewFrames.get(frame) === src) return;
    previewFrames.set(frame, src);
    const path = decodeURIComponent(src.split('#orca-preview=')[1]);
    const id = uploadId(path);
    const panel = frame.closest('.sand-file-viewer__panel');
    if (!id || !panel) return;
    frame.setAttribute('sandbox', 'allow-scripts');
    frame.referrerPolicy = 'no-referrer';
    const current = () => frame.isConnected && frame.getAttribute('src') === src;
    pageFrames.delete(frame.contentWindow);
    appFrames.delete(frame.contentWindow);
    let ticket = 0;
    async function show(target) {
      const seq = ++ticket;
      try {
        const response = await file(target);
        if (!response) throw Error();
        const page = await response.text();
        if (response.headers.get('X-Zivora-MCP-App') === '1') {
          const viewId = uploadId(target);
          const config = await json('/api/mcp-apps/views/' + encodeURIComponent(viewId));
          if (!current() || seq !== ticket) return;
          appFrames.set(frame.contentWindow, {...config, viewId, current});
        }
        if (!current() || seq !== ticket) return;
        frame.srcdoc = `<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; base-uri 'none'; form-action 'none'">` + page;
      } catch {
        if (current() && seq === ticket) frame.srcdoc = '<body style="color:#999;font:14px system-ui">作品暂时无法打开，请重新打开或下载。';
      }
    }
    if (/^page_[a-f0-9]+$/.test(id)) {
      // The trusted shell can open an explicit source link. Its nested app
      // remains opaque with only allow-scripts and no account capability.
      frame.setAttribute('sandbox','allow-scripts allow-popups allow-popups-to-escape-sandbox');
      pageFrames.set(frame.contentWindow, {id, current});
      await show(path);
      return;
    }
    await show(path);
    if (!current() || !watched || appFrames.has(frame.contentWindow)) return;
    const { artifacts } = await json('/api/library?chat_id=' + encodeURIComponent(watched.chatId));
    if (!current()) return;
    const owner = watched;
    const selected = artifacts.find(a => a.id === id);
    if (!selected) return;
    const form = document.createElement('form');
    form.className = 'orca-edit-page';
    const input = document.createElement('input');
    input.placeholder = '基于第 ' + selected.revision + ' 版修改…';
    input.setAttribute('aria-label', '修改这版作品');
    input.maxLength = 19000;
    input.required = true;
    const submit = document.createElement('button');
    submit.textContent = '↑';
    submit.setAttribute('aria-label', '提交修改');
    const status = document.createElement('span');
    status.setAttribute('role', 'status');
    form.append(input, status, submit);
    panel.append(form);
    form.onkeydown = e => { if (e.key !== 'Escape') e.stopPropagation(); };
    form.onsubmit = async e => {
      e.preventDefault();
      const text = input.value.trim();
      if (!text || submit.disabled || !current()) return;
      if (owner.chatId !== watched?.chatId) { status.textContent = '请重新打开作品'; return; }
      input.readOnly = submit.disabled = true;
      status.textContent = '提交中';
      try {
        await json(chatPath(owner.chatId) + '/messages', 'POST', {
          text: '基于「' + selected.name + '」第 ' + selected.revision + ' 版修改：' + text,
          edit_artifact: id,
        });
        status.textContent = '已提交';
        if (current()) panel.querySelector('button[aria-label="关闭预览"]')?.click();
      } catch {
        input.readOnly = submit.disabled = false;
        status.textContent = '未能提交，请重试';
      }
    };
    const removeForm = new MutationObserver(() => {
      if (!current()) { form.remove(); removeForm.disconnect(); }
    });
    removeForm.observe(document.body, {childList:true, subtree:true, attributes:true, attributeFilter:['src']});
    const series = selected.series_id;
    if (!series) return;
    const versions = artifacts.filter(a => a.series_id === series && a.mime === 'text/html')
      .sort((a,b) => b.revision - a.revision);
    if (versions.length < 2) return;
    const select = document.createElement('select');
    select.className = 'orca-preview-revisions';
    select.setAttribute('aria-label', '预览版本');
    for (const v of versions) select.add(new Option('第 ' + v.revision + ' 版', v.id, false, v.id === id));
    // Reopen the actual attachment so source and download follow the same revision.
    select.onchange = () => {
      const target = document.querySelector(`[data-row-key^="file-${CSS.escape(select.value)}@"] button`);
      if (!target) {
        select.value = id;
        return;
      }
      panel.querySelector('button[aria-label="关闭预览"]')?.click();
      requestAnimationFrame(() => target.click());
    };
    panel.querySelector('.sand-file-viewer__header').prepend(select);
    const cleanup = new MutationObserver(() => {
      if (!current()) { select.remove(); cleanup.disconnect(); }
    });
    cleanup.observe(document.body, {childList:true, subtree:true, attributes:true, attributeFilter:['src']});
  }
  const previewSelector = 'iframe[src^="about:blank#orca-preview="]';
  new MutationObserver(records => {
    for (const change of records) {
      for (const el of change.type === 'attributes' ? [change.target] : change.addedNodes) {
        if (el.nodeType !== 1) continue;
        const frame = el.matches(previewSelector) ? el : el.querySelector(previewSelector);
        if (frame) openWebPreview(frame).catch(e => console.warn('Preview:', e.message));
      }
    }
  }).observe(document.documentElement, {childList:true, subtree:true, attributes:true, attributeFilter:['src']});

  async function file(path) {
    const id = uploadId(path);
    if (!id) return null;
    await session();
    const response = await request('/api/uploads/' + encodeURIComponent(id));
    return response.ok ? response : null;
  }

  function uploadId(path) {
    return typeof path === 'string' ? /^\/orca-files\/([\w-]+)\/[^/]+$/.exec(path)?.[1] : undefined;
  }

  function filePath({ id, name }) {
    return '/orca-files/' + encodeURIComponent(id) + '/' + encodeURIComponent(name);
  }

  async function download(path, name) {
    if (handset && uploadId(path)) {
      location.href='zivora-phone://save/'+uploadId(path)+'?name='+encodeURIComponent(name ?? fileNames.get(path) ?? '文件');
      return;
    }
    const response = await file(path);
    if (!response) return;
    const link = document.createElement('a');
    link.href = URL.createObjectURL(await response.blob());
    link.download = name ?? fileNames.get(path) ?? '文件';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  document.addEventListener('click', e => {
    const href = e.target.closest?.('a[href]')?.getAttribute('href');
    const id = /^\/?api\/uploads\/(up_[\w-]+)$/.exec(href)?.[1];
    if (!id) return;
    const path = [...fileNames.keys()].find(path => uploadId(path) === id);
    if (!path) return;
    e.preventDefault();
    e.stopPropagation();
    download(path);
  }, true);

  let deletingTitle = null;
  let lastClickedBtn = null;

  document.addEventListener('pointerdown', event => {
    const btn = event.target instanceof Element
      ? event.target.closest('[data-shell-region="sidebar"] button[aria-label], nav button[aria-label], aside button[aria-label]')
      : null;
    if (btn) lastClickedBtn = btn;
  }, true);

  function purgeLocalRoster(targetId) {
    // 渲染层的持久化 key 是 `orca.renderer.record.sand.client.slice.<account>.<slice>`，
    // 老代码只清 `orca.renderer.record.last-roster` / `last-selection` 这些旧键，
    // 删掉「当前打开的会话」后 selection/main-agent 仍指向已删除的 id，
    // 下次加载就会 roster transport-failure、侧栏空掉。这里按内容清理所有相关缓存。
    try {
      const stale = [];
      for (const key of Object.keys(localStorage)) {
        if (!/roster|selection|agent-refs|replicas|last-agent/i.test(key)) continue;
        const raw = localStorage.getItem(key);
        if (raw && targetId && raw.includes(targetId)) stale.push(key);
      }
      for (const key of stale) localStorage.removeItem(key);
      // 删掉的是当前会话时，把「当前选中」也一并清掉，避免去拉一个不存在的会话。
      for (const key of Object.keys(localStorage)) {
        if (!/selection/i.test(key)) continue;
        try {
          const parsed = JSON.parse(localStorage.getItem(key));
          const value = parsed?.value ?? parsed;
          if (value && (value.agentId === targetId || value.id === targetId || value.chatId === targetId)) {
            localStorage.removeItem(key);
          }
        } catch { /* 非 JSON 的缓存直接留着 */ }
      }
    } catch {}
  }

  // The original renderer's delete confirm depends on a transport hook that
  // the browser host does not expose, so the dialog closes without deleting.
  // Catch the confirm click, delete through the real API, purge cached roster, and reload.
  // 原版右键菜单是 Electron 原生 Menu.popup，浏览器里根本不存在，
  // 所以克隆里右键没有任何入口——自己补一个最小菜单（删除 → 确认删除）。
  let orcaMenu = null;
  function closeOrcaMenu() { orcaMenu?.remove(); orcaMenu = null; }
  function showOrcaMenu(x, y, rowId, title) {
    closeOrcaMenu();
    const menu = document.createElement('div');
    menu.id = 'orca-context-menu';
    Object.assign(menu.style, { position: 'fixed', left: x + 'px', top: y + 'px', zIndex: 999999,
      minWidth: '148px', padding: '6px', borderRadius: '10px', fontSize: '13px', lineHeight: '20px',
      background: 'light-dark(#ffffff,#1f1f1f)', color: 'light-dark(#1c1c1c,#f5f5f5)',
      border: '1px solid light-dark(rgba(0,0,0,.12),rgba(255,255,255,.14))',
      boxShadow: '0 8px 24px rgba(0,0,0,.28)' });
    const item = (label, onClick, danger) => {
      const b = document.createElement('button');
      b.textContent = label;
      Object.assign(b.style, { display: 'block', width: '100%', textAlign: 'left', padding: '6px 8px',
        background: 'transparent', border: '0', borderRadius: '6px', cursor: 'pointer',
        color: danger ? '#ff5c5c' : 'inherit', font: 'inherit' });
      b.onmouseenter = () => { b.style.background = 'light-dark(rgba(0,0,0,.06),rgba(255,255,255,.08))'; };
      b.onmouseleave = () => { b.style.background = 'transparent'; };
      b.onclick = onClick;
      menu.appendChild(b);
      return b;
    };
    // 对齐原版右键菜单（实测 8 项）：先补能力齐备的几项，删除仍放最后。
    const agent = agents.get(rowId);
    const botId = agent?.bot?.id;
    const chatId = agent?.chat?.id;
    item('个人与伙伴记忆', () => {
      closeOrcaMenu();
      window.dispatchEvent(new CustomEvent('zivora-open-memory',{detail:{botId:botId||null}}));
    });
    if (botId) {
      item('伙伴外观…', () => {
        closeOrcaMenu();
        window.zivoraDesktop.edit(seaSpecies(rowId));
      });
      item('重命名 Bot', async () => {
        closeOrcaMenu();
        const next = window.prompt('新的 Bot 名称', title);
        if (!next) return;
        try {
          await json('/api/bots/' + encodeURIComponent(botId), 'PATCH', { name: next.trim() });
          const updated = await roster();
          publish('agents', { agents: updated, activeAgentId: watched?.agentId ?? updated[0]?.id ?? null });
        } catch (error) { console.warn('[orca] rename failed', error); }
      });
    }
    if (chatId) {
      item('标为已读', async () => {
        closeOrcaMenu();
        try { await json(chatPath(chatId) + '/read', 'POST', {}); } catch {}
        await roster().then(updated => publish('agents', { agents: updated, activeAgentId: watched?.agentId ?? updated[0]?.id ?? null })).catch(() => {});
      });
    }
    item('复制对话 ID', async () => {
      closeOrcaMenu();
      try { await navigator.clipboard.writeText(chatId || rowId); } catch {}
    });
    item('置顶', () => {
      closeOrcaMenu();
      try {
        void fetch('/api/library/pin-item', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: 'Bearer ' + token } : {}) },
          body: JSON.stringify({ item_id: chatId || rowId, pinned: true }),
        });
      } catch {}
    });
    if (chatId) item('删除此会话', () => {
      closeOrcaMenu();
      confirmDialog(title, false, () => deleteRow(rowId, false));
    }, true);
    if (botId && botId !== 'bot_default_1' && !botId.startsWith('bot_guide_')) {
      item('删除 Bot 及全部会话', () => {
        closeOrcaMenu();
        confirmDialog(agent.bot.name, true, () => deleteRow(rowId, true));
      }, true);
    }
    document.body.appendChild(menu);
    orcaMenu = menu;
    setTimeout(() => document.addEventListener('pointerdown', (e) => {
      if (!menu.contains(e.target)) closeOrcaMenu();
    }, { once: true, capture: true }), 0);
  }

  function confirmDialog(title, deleteBot, onConfirm) {
    const back = document.createElement('div');
    Object.assign(back.style, { position: 'fixed', inset: '0', zIndex: 1000001,
      background: 'rgba(0,0,0,.45)', display: 'flex', alignItems: 'center', justifyContent: 'center' });
    const box = document.createElement('div');
    Object.assign(box.style, { width: '320px', padding: '18px 20px', borderRadius: '14px',
      background: 'light-dark(#fff,#1f1f1f)', color: 'light-dark(#1c1c1c,#f5f5f5)',
      boxShadow: '0 20px 50px rgba(0,0,0,.4)', fontSize: '13px', lineHeight: '1.6' });
    const heading = document.createElement('strong');
    heading.textContent = '删除「' + title + '」？';
    const detail = document.createElement('p');
    detail.textContent = deleteBot ? '将删除这个 Bot 和它的全部会话，无法恢复。' : '仅删除此会话，保留 Bot 和其他会话。删除后无法恢复。';
    box.append(heading, detail);
    const row = document.createElement('div');
    Object.assign(row.style, { display: 'flex', gap: '8px', justifyContent: 'flex-end' });
    const cancel = document.createElement('button');
    cancel.textContent = '取消';
    Object.assign(cancel.style, { padding: '7px 16px', borderRadius: '9px', cursor: 'pointer',
      border: '1px solid light-dark(rgba(0,0,0,.14),rgba(255,255,255,.2))', background: 'transparent', color: 'inherit' });
    const ok = document.createElement('button');
    ok.textContent = '删除';
    Object.assign(ok.style, { padding: '7px 16px', borderRadius: '9px', cursor: 'pointer', border: '0',
      background: '#e5484d', color: '#fff', fontWeight: '600' });
    cancel.onclick = () => back.remove();
    ok.onclick = () => { back.remove(); onConfirm(); };
    back.addEventListener('click', event => { if (event.target === back) back.remove(); });
    row.append(cancel, ok);
    box.appendChild(row);
    back.appendChild(box);
    document.body.appendChild(back);
  }

  function toast(message) {
    const el = document.createElement('div');
    el.textContent = message;
    Object.assign(el.style, { position: 'fixed', left: '50%', bottom: '72px', transform: 'translateX(-50%)',
      zIndex: 1000000, padding: '10px 16px', borderRadius: '10px', fontSize: '13px',
      background: 'light-dark(#1c1c1c,#f5f5f5)', color: 'light-dark(#fff,#1c1c1c)',
      boxShadow: '0 8px 24px rgba(0,0,0,.35)' });
    document.body.appendChild(el);
    setTimeout(() => el.remove(), 2600);
  }

  async function deleteRow(rowId, deleteBot) {
    const result = await rpc.deleteChats([rowId], deleteBot).catch(() => ({ ok: false, failed: [rowId] }));
    console.info('[orca] delete', rowId, result);
    if (!result?.ok) {
      toast('没有删掉：可能已被删除，刷新看看');
      return;
    }
    purgeLocalRoster(rowId);
    toast('已删除');
  }

  // 启动时清掉损坏的客户端持久化记录（原版报了 SAND-E0700 corrupt，会让 roster 读不出来）。
  try {
    for (const key of Object.keys(localStorage)) {
      if (!key.startsWith('orca.renderer.record.')) continue;
      const raw = localStorage.getItem(key);
      if (!raw) continue;
      try { JSON.parse(raw); } catch { localStorage.removeItem(key); console.info('[orca] dropped corrupt record', key); }
    }
  } catch {}

  // 例行任务面板：原版「例行任务」走 GetGrokBotAgentRoutines；这里用 /api/routines 渲染，
  // 入口挂在侧栏底部「连接应用」按钮旁边。
  function renderRoutineSummary() {
    const summary = watched?.routineSummary ?? '例行任务';
    const slot = [...document.querySelectorAll('p')].find(el => el.textContent.startsWith('例行任务是此 Bot'));
    const old = document.getElementById('orca-current-routines');
    if (old && (!summary || !slot || old.previousElementSibling !== slot)) {
      if (old.previousElementSibling) old.previousElementSibling.hidden = false;
      old.remove();
    }
    if (!slot) return;
    slot.hidden = true;
    let button = document.getElementById('orca-current-routines');
    if (!button) {
      button = document.createElement('button');
      button.id = 'orca-current-routines';
      button.onclick = () => openRoutineSheet(watched?.chatId);
      slot.after(button);
    }
    if (button.textContent !== summary) button.textContent = summary;
  }
  async function refreshRoutineSummary(current, records) {
    if (!current) return;
    try {
      const rows = records ?? (await json('/api/routines')).routines;
      if (current !== watched) return;
      const list = rows.filter(r => r.chat_id === current.chatId);
      const active = list.filter(r => r.enabled);
      current.routineSummary = list.length ? (active.length ? active.length + ' 项例行任务运行中' : '例行任务已暂停') +
        '\n' + (active[0] ?? list[0]).name : '例行任务';
      renderRoutineSummary();
    } catch { /* The main panel can retry independently. */ }
  }
  async function openRoutineSheet(chatId) {
    document.getElementById('orca-routine-sheet')?.remove();
    let routines = [];
    try {
      const data = await json('/api/routines');
      refreshRoutineSummary(watched, data.routines);
      routines = (data.routines ?? []).filter(r => !chatId || r.chat_id === chatId);
    } catch { toast('例行任务加载失败，请重试'); return; }
    const sheet = document.createElement('dialog');
    sheet.id = 'orca-routine-sheet';
    sheet.setAttribute('aria-label', '例行任务');
    const add = (host, tag, text, cls) => {
      const node = document.createElement(tag);
      if (cls) node.className = cls;
      node.textContent = text;
      host.append(node);
      return node;
    };
    const time = stamp => new Date(stamp * 1000).toLocaleString('zh-CN', {
      month:'numeric', day:'numeric', hour:'2-digit', minute:'2-digit'
    });
    const labels = {baseline:'已记录基线', unchanged:'没有新变化', changed:'触发提醒', queued:'已排队', completed:'已完成', disabled:'连接器已关闭'};
    const describe = status => labels[status] || (status?.includes('error') ? '检查失败' : status);
    const head = add(sheet,'header','');
    add(head,'strong','例行任务');
    const close = add(head,'button','×');
    close.setAttribute('aria-label','关闭例行任务');
    close.onclick = () => sheet.close();
    sheet.onclose = () => sheet.remove();
    sheet.onclick = e => { if (e.target === sheet) sheet.close(); };
    let events = [], pages = [];
    try {
      const [activity, library] = await Promise.all([json('/api/activity'),json('/api/pages')]);
      events = activity.scheduled.filter(r=>r.kind==='event' && (!chatId || r.chat_id===chatId));
      pages = library.pages;
    } catch { add(sheet,'p','事件连接读取失败'); }
    if (!routines.length && !events.length) add(sheet,'p','暂无例行任务');
    for (const event of events) {
      const section=add(sheet,'section','');
      const top=add(section,'div','','routine-line');
      add(top,'strong',event.chat_title+' · '+event.event_type);
      const endpoint='/api/schedules/'+encodeURIComponent(event.id);
      const toggle=add(top,'button',event.paused?'恢复':'暂停');
      toggle.onclick=async()=>{
        try {await json(endpoint+(event.paused?'/resume':'/pause'),'POST');await openRoutineSheet(chatId)}
        catch {add(section,'p','操作未完成')}
      };
      add(section,'p',event.prompt,'routine-meta');
      const label=add(section,'label','允许事件更新本对话中的记录　');
      const select=add(label,'select','');
      select.add(new Option('只读，不修改',''));
      for (const page of pages.filter(p=>p.chat_id===event.chat_id))
        select.add(new Option(page.title,page.id));
      if(event.page_id && !pages.some(p=>p.id===event.page_id))
        select.add(new Option('已授权的记录',event.page_id));
      select.value=event.page_id;
      select.onchange=async()=>{
        select.disabled=true;
        try {event.page_id=(await json(endpoint+'/page','PUT',{page_id:select.value})).page_id}
        catch {select.value=event.page_id;add(section,'p','保存失败，请刷新重试')}
        finally {select.disabled=false}
      };
    }
    for (const routine of routines) {
      const section = add(sheet, 'section', '');
      const top = add(section, 'div', '', 'routine-line');
      const title = add(top, 'strong', routine.name);
      title.title = routine.name;
      const toggle = add(top,'button', routine.enabled ? '暂停' : '恢复');
      const endpoint = '/api/routines/' + encodeURIComponent(routine.id);
      const update = async (method, data) => {
        try {
          await json(endpoint, method, data);
          await openRoutineSheet(chatId);
        } catch { add(section,'p','操作未完成，请重试。'); }
      };
      toggle.onclick = () => update('PATCH', {enabled:!routine.enabled});
      const meta = add(section,'div','','routine-meta');
      if (routine.watch) {
        const [address, condition] = routine.watch.split(' · 数值 ');
        let host = '';
        try { host = new URL(address.split(' · ')[0]).hostname; } catch {}
        add(meta,'span', host || '网页监控');
        if (condition) {
          const [value, rule] = condition.split(' · ');
          add(meta,'span',(rule.startsWith('高于') ? '上穿 ' : '跌破 ') + value + ' 时提醒');
        } else add(meta,'span',routine.watch.split(' · ').slice(1).join(' · '));
      } else add(meta,'span',routine.prompt.slice(0,110));
      const timeline = add(section,'details','');
      const summary = add(timeline,'summary', routine.enabled && routine.next_run_at ? '下次检查 ' + time(routine.next_run_at) : '已暂停');
      if (routine.last_status) add(summary,'span', ' · ' + describe(routine.last_status));
      timeline.ontoggle = async () => {
        if (!timeline.open || timeline.dataset.loaded) return;
        timeline.dataset.loaded = '1';
        try {
          const {runs} = await json(endpoint + '/runs');
          if (!runs.length) add(timeline,'p','暂无运行记录');
          for (const run of runs) {
            const entry = add(timeline,'div','','routine-run');
            add(entry,'time',time(run.started_at));
            add(entry,'span',run.result || describe(run.status));
          }
        } catch { add(timeline,'p','无法读取记录'); }
        const del = add(timeline,'button','删除任务');
        del.onclick = () => {
          del.textContent = '确认删除';
          del.onclick = () => update('DELETE');
        };
      };
    }
    document.body.append(sheet);
    sheet.showModal();
  }

  function mountHandsetButton(target) {
    if (handset || !target || document.getElementById('z-pair-phone')) return;
    const button = document.createElement('button');
    button.id = 'z-pair-phone';
    button.title = '连接手机';
    button.setAttribute('aria-label', button.title);
    button.className = target.className;
    button.innerHTML = '<svg aria-hidden="true" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><rect x="6" y="2" width="12" height="20" rx="3"/><path d="M11 18h2"/></svg>';
    button.onclick = async () => {
      if (button.disabled) return;
      button.disabled = true;
      try {
        const {account, code, routes} = await json('/api/auth/handset-code','POST',{});
        const panel = document.createElement('dialog');
        panel.className = 'z-handset-code';
        panel.setAttribute('aria-label','连接手机');
        const title = document.createElement('strong');
        title.textContent = '将手机连接到 ' + account;
        const digits = document.createElement('output');
        digits.textContent = code.match(/.{3}/g).join(' ');
        const hint = document.createElement('p');
        const wireless = routes?.lan || routes?.private;
        hint.textContent = wireless
          ? '手机打开「连接电脑或切换账号」，选「无线」，填写下方地址和配对码。'
          : routes ? '这台电脑尚未开启无线连接。用数据线连接后，在手机「连接电脑或切换账号」选 USB，输入配对码。'
                   : '在手机「连接电脑或切换账号」输入配对码。无线地址见电脑启动窗口。';
        const addresses = document.createElement('div');
        for (const [address,label] of [[routes?.lan,'同一局域网'],[routes?.private,'已加入同一私人网络']]) {
          if (!address) continue;
          const line = document.createElement('p');
          const value = document.createElement('code');
          value.style.cssText = 'display:block;user-select:text;overflow-wrap:anywhere;font-weight:600';
          value.textContent = address;
          line.append(label, value);
          addresses.append(line);
        }
        const expiryHint = document.createElement('p');
        expiryHint.textContent = '配对码 5 分钟内有效，仅可使用一次。';
        const close = document.createElement('button');
        close.textContent = '知道了';
        close.onclick = () => panel.close();
        panel.append(title, digits, hint, addresses, expiryHint, close);
        document.body.append(panel);
        const expiry = setTimeout(() => panel.close(), 300000);
        panel.onclose = () => { clearTimeout(expiry); panel.remove(); };
        panel.showModal();
      } catch { toast('配对码生成失败，请检查电脑端连接后重试'); }
      finally { button.disabled = false; }
    };
    target.insertAdjacentElement('beforebegin', button);
  }

  function mountRoutineButton() {
    renderRoutineSummary();
    const accountButton=document.querySelector('[data-sidebar-account-pill]');
    if(accountButton && accountButton.title!=='账户菜单'){
      accountButton.title='账户菜单';
      accountButton.removeAttribute('aria-labelledby');
      accountButton.setAttribute('aria-label','账户菜单');
    }
    const target = document.querySelector('button[aria-label="连接应用"]');
    mountHandsetButton(target);
    if (!target || document.getElementById('orca-routine-button')) return;
    const button = document.createElement('button');
    button.id = 'orca-routine-button';
    target.title='连接应用';
    button.title='例行任务';
    button.innerHTML='<svg aria-hidden="true" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M4 8a9 9 0 1 1-.6 6M4 3v5h5M12 7v5l3 2"/></svg>';
    button.setAttribute('aria-label', '例行任务');
    button.className = target.className;

    button.onclick = () => openRoutineSheet();
    target.insertAdjacentElement('afterend', button);
  }
  // 首屏可靠性：对齐 dune-reliability 的 boot 状态机（pending → ready / stuck / failed）。
  // 原版 120s TTL + 幂等 settle；Web 端按 12s 收紧，超时就说明白，而不是让用户对着白屏。
  window.__orcaBoot = (() => {
    const startedAt = performance.now();
    let outcome = 'pending';
    let cause = '';
    const settle = (next, why) => {
      if (outcome !== 'pending') return;
      outcome = next;
      cause = why || '';
      try {
        document.documentElement.dataset.orcaBoot = next;
        console.info('[boot]', next, cause, Math.round(performance.now() - startedAt) + 'ms');
      } catch {}
    };
    const timer = setTimeout(() => settle('stuck', 'timeout'), 12000);
    const ready = () => {
      if (document.querySelector('[data-agent-id]') || document.querySelector('.sand-message-card')) {
        clearTimeout(timer);
        settle('ready', 'first_paint');
        // 对齐 sand:renderer-boot-gate-landed / -opened 的两段式：
        // 先报告"已落地"，再置"门已开"，上层据此决定是否展示骨架屏。
        try {
          document.documentElement.dataset.orcaBootGate = 'landed';
          requestAnimationFrame(() => { document.documentElement.dataset.orcaBootGate = 'opened'; });
        } catch {}
      }
    };
    if (document.body) {
      const observer = new MutationObserver(ready);
      observer.observe(document.body, { childList: true, subtree: true });
      ready();
    } else {
      document.addEventListener('DOMContentLoaded', () => {
        const observer = new MutationObserver(ready);
        observer.observe(document.body, { childList: true, subtree: true });
        ready();
      }, { once: true });
    }
    window.addEventListener('error', event => settle('failed', 'script_error:' + (event.message || '')), { once: true });
    return { outcome: () => outcome, cause: () => cause, startedAt };
  })();

  // One disclosure in the sidebar, anchored outside the virtual conversation list.
  function mountTools() {
    const header=document.querySelector('.sand-agents-sidebar__header');
    if(!header || header.querySelector('#orca-tools')) return;
    const menu=document.createElement('div');
    menu.id='orca-tools';
    const toggle=document.createElement('button');
    toggle.textContent='Zivora';
    toggle.setAttribute('aria-label','Zivora 菜单');
    const dock=document.createElement('nav');
    dock.id='orca-dock';
    dock.popover='auto';
    toggle.type='button';
    toggle.popoverTargetElement=dock;
    dock.addEventListener('beforetoggle',event=>{
      if(event.newState==='open'){
        const rect=toggle.getBoundingClientRect();
        dock.style.left=Math.max(6,rect.left-5)+'px';
        dock.style.top=rect.bottom+5+'px';
      }
    });
    dock.addEventListener('click',()=>dock.hidePopover());
    const add=(label,file,blank=false)=>{
      const link=document.createElement('a');
      link.href=new URL(file,document.baseURI).href;
      link.textContent=label;
      if(blank){link.target='_blank';link.rel='noopener'}
      dock.append(link);
      return link;
    };
    add('模板市场','templates.html');
    add('资料库','library.html');
    const screen=add('实时画面','screen.html',true);
    const url=new URL(screen.href);
    url.searchParams.set('ws',location.origin.replace(/^http/,'ws').replace(/:\d+$/,':6081'));
    screen.href=url.href;
    add('设置','settings.html');
    if(new URLSearchParams(location.search).has('debug'))add('原型','chat-proto.html',true);
    menu.append(toggle,dock);
    header.prepend(menu);
  }
  // 主动预热登录：官方渲染器首帧就要账户信息，等业务请求触发 session() 已经太晚。
  // 这里先跑一次（内部有 getSession 缓存，不会重复登录），拿到 token 后写 localStorage。
  session().catch(() => {});

  // 画布链接 → 消息内嵌预览 + 原生交互式周日程卡（类似天气卡直出对话流，不发 .html 文件）。
  const canvasPreviewSeen = new WeakSet();
  const renderScheduleCard = (data) => {
    const COLORS = { '课程': '#38bdf8', '科研': '#a78bfa', '汇报': '#fb923c', '会议': '#f472b6', '讨论': '#f472b6', '休息': '#34d399', '学习': '#60a5fa', '电影': '#f59e0b', '出行': '#2dd4bf' };
    const DAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
    const SHORT = { '周一': '一', '周二': '二', '周三': '三', '周四': '四', '周五': '五', '周六': '六', '周日': '日' };
    const toMin = s => { const [h, m] = String(s || '0:0').split(':').map(Number); return (h || 0) * 60 + (m || 0); };
    const blocks = (data.blocks || []).map(b => ({ ...b }));
    let activeDay = '全部';

    const card = document.createElement('div');
    Object.assign(card.style, {
      background: '#161619', border: '1px solid rgba(252,252,252,.08)', borderRadius: '16px',
      padding: '14px 16px', color: '#fcfcfc', width: '100%', maxWidth: '520px',
      fontFamily: '-apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC",system-ui,sans-serif',
      boxSizing: 'border-box',
    });

    const head = document.createElement('div');
    Object.assign(head.style, { display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px', marginBottom: '10px' });
    const titleEl = document.createElement('div');
    titleEl.textContent = data.title || '本周日程';
    Object.assign(titleEl.style, { fontSize: '14.5px', fontWeight: '600', letterSpacing: '-0.01em' });
    const badge = document.createElement('div');
    const totalHrs = blocks.reduce((s, b) => s + Math.max(0, (toMin(b.end) - toMin(b.start)) / 60), 0);
    badge.textContent = `${blocks.length} 项 · ${totalHrs.toFixed(1).replace(/\.0$/, '')}h`;
    Object.assign(badge.style, { fontSize: '11.5px', color: 'rgba(252,252,252,.48)', fontVariantNumeric: 'tabular-nums' });
    head.append(titleEl, badge);

    const strip = document.createElement('div');
    Object.assign(strip.style, { display: 'flex', gap: '4px', marginBottom: '12px', flexWrap: 'nowrap', overflowX: 'auto' });

    const body = document.createElement('div');
    Object.assign(body.style, { display: 'flex', flexDirection: 'column', gap: '6px' });

    const draw = () => {
      strip.replaceChildren();
      for (const d of ['全部', ...DAYS]) {
        const count = d === '全部' ? blocks.length : blocks.filter(b => b.day === d).length;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.textContent = d === '全部' ? '全部' : SHORT[d] + (count ? '·' : '');
        const on = activeDay === d;
        Object.assign(btn.style, {
          border: '0', borderRadius: '999px', padding: '5px 10px', cursor: 'pointer',
          fontSize: '12px', fontWeight: on ? '600' : '500', flex: '0 0 auto',
          background: on ? 'rgba(252,252,252,.14)' : 'transparent',
          color: on ? '#fcfcfc' : count ? 'rgba(252,252,252,.64)' : 'rgba(252,252,252,.28)',
        });
        btn.onclick = () => { activeDay = d; draw(); };
        strip.append(btn);
      }

      body.replaceChildren();
      const shown = (activeDay === '全部' ? blocks : blocks.filter(b => b.day === activeDay))
        .slice().sort((a, b) => DAYS.indexOf(a.day) - DAYS.indexOf(b.day) || toMin(a.start) - toMin(b.start));
      if (!shown.length) {
        const emp = document.createElement('div');
        emp.textContent = '这一天暂无安排';
        Object.assign(emp.style, { fontSize: '12.5px', color: 'rgba(252,252,252,.36)', padding: '14px 4px', textAlign: 'center' });
        body.append(emp);
        return;
      }
      for (const b of shown) {
        const row = document.createElement('div');
        const col = COLORS[b.category] || '#38bdf8';
        Object.assign(row.style, {
          display: 'flex', alignItems: 'center', gap: '10px', padding: '9px 11px',
          borderRadius: '11px', background: 'rgba(255,255,255,.035)',
          border: '1px solid rgba(252,252,252,.05)',
        });
        const bar = document.createElement('span');
        Object.assign(bar.style, { width: '3px', height: '26px', borderRadius: '99px', background: col, flex: '0 0 auto' });
        const mid = document.createElement('div');
        Object.assign(mid.style, { flex: '1', minWidth: '0' });
        const t = document.createElement('div');
        t.textContent = b.title || '';
        Object.assign(t.style, { fontSize: '13.5px', fontWeight: '500', color: '#fcfcfc', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' });
        const sub = document.createElement('div');
        sub.textContent = [activeDay === '全部' ? b.day : null, `${b.start}–${b.end}`, b.note].filter(Boolean).join(' · ');
        Object.assign(sub.style, { fontSize: '11.5px', color: 'rgba(252,252,252,.48)', marginTop: '2px', fontVariantNumeric: 'tabular-nums' });
        mid.append(t, sub);
        const cat = document.createElement('span');
        cat.textContent = b.category || '日程';
        Object.assign(cat.style, { fontSize: '11px', color: col, background: 'rgba(255,255,255,.05)', padding: '3px 8px', borderRadius: '999px', flex: '0 0 auto' });
        row.append(bar, mid, cat);
        body.append(row);
      }
    };
    draw();
    card.append(head, strip, body);
    return card;
  };
  const decorateCanvasLinks = () => {
    for (const prose of document.querySelectorAll('.sand-message-prose')) {
      if (canvasPreviewSeen.has(prose)) continue;
      const m = /^zivora-schedule:\/\/([^\s]+)$/.exec((prose.textContent || '').trim());
      if (!m) continue;
      const data = window.__zivoraSchedules?.get(m[1]);
      if (!data) continue;
      canvasPreviewSeen.add(prose);
      prose.replaceChildren(renderScheduleCard(data));
      const bubble = prose.closest('.sand-message');
      if (bubble) { bubble.style.background = 'transparent'; bubble.style.padding = '0'; }
    }
    for (const link of document.querySelectorAll('a[href*="canvas-share.html"]')) {
      if (canvasPreviewSeen.has(link)) continue;
      const href = link.getAttribute('href') || '';
      if (!/store=[A-Za-z0-9_-]{4,64}/.test(href)) continue;
      canvasPreviewSeen.add(link);
      const frame = document.createElement('iframe');
      const src = new URL(href, location.href);
      src.searchParams.set('embed', '1');
      frame.src = src.href;
      frame.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-pointer-lock');
      frame.setAttribute('loading', 'lazy');
      Object.assign(frame.style, {
        width: '100%', maxWidth: '720px', height: '260px', display: 'block', marginTop: '8px',
        border: '1px solid light-dark(rgba(0,0,0,.12),rgba(255,255,255,.14))',
        borderRadius: '10px', background: 'transparent',
      });
      link.insertAdjacentElement('afterend', frame);
    }
  };
  decorateCanvasLinks();
  let canvasPreviewQueued = false;
  // orca-adapter 在 <head> 里加载，此刻 document.body 还是 null；必须等 body 就绪再观察。
  const watchCanvasLinks = () => new MutationObserver(() => {
    if (canvasPreviewQueued) return;
    canvasPreviewQueued = true;
    // 不用 rAF：无头环境里没有合成帧时 rAF 可能不触发，用 setTimeout 兜底
    setTimeout(() => { canvasPreviewQueued = false; decorateCanvasLinks(); }, 120);
  }).observe(document.body, { childList: true, subtree: true });

  if (document.body) {
    watchCanvasLinks();
  } else {
    document.addEventListener('DOMContentLoaded', watchCanvasLinks, { once: true });
  }

  setInterval(mountRoutineButton, 2000);
  setTimeout(mountRoutineButton, 1500);

  // 画布（Page）：原版用 sand-canvas:// 自定义协议在侧栏打开。浏览器里我们用自建宿主
  // （canvas-host/）渲染真机 Page 的 runtimeEsM + userModule，见 docs/CANVAS_HOST_NOTES.md。
  // widget 选项兜底仅处理当前请求的单选，其他控件留给原生渲染器。
  document.addEventListener('click', event => {
    const button = event.target instanceof Element ? event.target.closest('button') : null;
    const entryId = button?.closest('[data-entry-id]')?.dataset.entryId;
    const pending = pendingRequests.get(entryId);
    if (!pending || !watched || pending.chatId !== watched.chatId || pending.request.type !== 'AskUser') return;
    const data = pending.request.data;
    if (data?.multi_select || data?.steps?.length || pending.card) return;
    const label = button.textContent.trim();
    if (!label || !data?.options?.some(option => option.label === label)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (pending.submitting) return;
    pending.submitting = true;
    rpc.respondToWidget({ agentId: watched.agentId, entryId, value: label })
      .then(result => { if (!result?.ok) toast('选项未提交，请重试'); })
      .catch(() => toast('选项未提交，请重试'))
      .finally(() => { pending.submitting = false; });
  }, true);

  document.addEventListener('click', event => {
    const link = event.target instanceof Element ? event.target.closest('a[href*="/canvas/"]') : null;
    if (!link) return;
    event.preventDefault();
    event.stopPropagation();
    if (document.getElementById('orca-canvas-sheet')) return;
    const sheet = document.createElement('div');
    sheet.id = 'orca-canvas-sheet';
    Object.assign(sheet.style, { position: 'fixed', inset: '0', zIndex: 999997, background: 'rgba(0,0,0,.45)',
      display: 'flex', alignItems: 'center', justifyContent: 'center' });
    const panel = document.createElement('div');
    Object.assign(panel.style, { width: 'min(980px, 94vw)', height: 'min(760px, 88vh)', borderRadius: '14px',
      overflow: 'hidden', background: 'light-dark(#fff,#1c1c1c)', display: 'flex', flexDirection: 'column',
      boxShadow: '0 24px 60px rgba(0,0,0,.45)' });
    const bar = document.createElement('div');
    Object.assign(bar.style, { display: 'flex', alignItems: 'center', justifyContent: 'space-between',
      padding: '8px 12px', borderBottom: '1px solid light-dark(rgba(0,0,0,.1),rgba(255,255,255,.12))', fontSize: '13px' });
    bar.innerHTML = '<span>页面</span>';
    const close = document.createElement('button');
    close.textContent = '×';
    Object.assign(close.style, { background: 'transparent', border: '0', color: 'inherit', fontSize: '18px', cursor: 'pointer' });
    close.onclick = () => sheet.remove();
    bar.appendChild(close);
    const frame = document.createElement('iframe');
    // 带上画布的身份维度：store（哪一份页面）/ rev（哪一版）/ theme。
    // 原版是 sand-canvas://frame/store/<store>/<frame>?theme=&rev=，浏览器里用查询参数等价表达。
    const canvasUrl = new URL('./canvas-host/canvas-host.html', location.href);
    const canvasLinks = [...document.querySelectorAll('a[href*="/canvas/"], iframe[src*="sand-canvas://"]')];
    const lastCanvas = canvasLinks[canvasLinks.length - 1];
    const canvasRef = lastCanvas
      ? (lastCanvas.getAttribute('href') || lastCanvas.getAttribute('src') || '')
      : '';
    const storeMatch = canvasRef.match(/\/canvas\/([A-Za-z0-9_-]{8,})/) || canvasRef.match(/\/store\/([A-Za-z0-9_-]{8,})/);
    if (storeMatch) canvasUrl.searchParams.set('store', storeMatch[1]);
    canvasUrl.searchParams.set('theme', matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
    frame.src = canvasUrl.href;
    Object.assign(frame.style, { flex: '1', width: '100%', border: '0', background: 'transparent' });
    panel.append(bar, frame);
    // 指针通道：画布 iframe 里 captures 到的 pointer 位置（iframe 视口坐标）→ 在宿主层画原版那种
    // 真机光标；收到 null（指针离开画布）就隐藏。原版由 sand-canvas:// 主进程做同一件事。
    const cursorLayer = document.createElement('div');
    Object.assign(cursorLayer.style, { position: 'absolute', inset: '0', pointerEvents: 'none', zIndex: '2' });
    const cursor = document.createElement('div');
    Object.assign(cursor.style, {
      position: 'absolute', left: '0', top: '0', width: '13px', height: '13px', display: 'none',
      background: 'light-dark(#1c1c1c,#f5f5f5)',
      clipPath: 'polygon(0 0, 0 76%, 26% 58%, 45% 100%, 66% 91%, 47% 51%, 82% 51%)',
      filter: 'drop-shadow(0 1px 2px rgba(0,0,0,.45))',
    });
    cursorLayer.appendChild(cursor);
    Object.assign(panel.style, { position: 'relative' });
    panel.appendChild(cursorLayer);
    const onCanvasPointer = (event) => {
      if (event.source !== frame.contentWindow) return;
      const data = event.data;
      if (!data || data.type !== 'sand-canvas-frame-pointer') return;
      const at = data.at;
      if (!at || typeof at.x !== 'number' || typeof at.y !== 'number') {
        cursor.style.display = 'none';
        return;
      }
      const frameRect = frame.getBoundingClientRect();
      const panelRect = panel.getBoundingClientRect();
      const x = frameRect.left - panelRect.left + at.x;
      const y = frameRect.top - panelRect.top + at.y;
      if (x < 0 || y < 0 || x > panelRect.width || y > panelRect.height) {
        cursor.style.display = 'none';
        return;
      }
      cursor.style.display = 'block';
      cursor.style.transform = `translate(${x - 1}px, ${y - 1}px)`;
    };
    addEventListener('message', onCanvasPointer);
    const detachCanvas = sheet.remove.bind(sheet);
    sheet.remove = () => { removeEventListener('message', onCanvasPointer); detachCanvas(); };
    sheet.appendChild(panel);
    sheet.addEventListener('click', e => { if (e.target === sheet) sheet.remove(); });
    document.body.appendChild(sheet);
  }, true);

  document.addEventListener('contextmenu', event => {
    const row = event.target instanceof Element ? event.target.closest('[data-shell-region="sidebar"] [data-agent-id]') : null;
    if (!row) return;
    event.preventDefault();
    event.stopPropagation();
    const rowId = row.dataset.agentId;
    const title = (row.getAttribute('aria-label') || row.textContent || '').trim().slice(0, 24);
    showOrcaMenu(event.clientX, event.clientY, rowId, title);
  }, true);

  // 旧的「拦截渲染层确认按钮」逻辑已移除：现在删除由自定义右键菜单 + confirmDialog 驱动。


  window.orcaRenderer = {
    async openTaskChat(id) {
      const find = () => document.querySelector('[data-agent-id="'+CSS.escape(id)+'"]');
      if(!find()){
        const rows=await roster();
        if(!rows.some(row=>row.id===id))return false;
        rows.sort((a,b)=>Number(b.id===id)-Number(a.id===id));
        publish('agents',{agents:rows,activeAgentId:watched?.agentId??null});
        for(let i=0;i<12 && !find();i++)await new Promise(r=>setTimeout(r,50));
      }
      const row=find();
      row?.click();
      return !!row;
    },
    insertDraft,
    async lastScreen(agentId) {
      const chat=agents.get(agentId)?.chat;
      if (!chat) return;
      const response=await request(chatPath(chat.id)+'/last-screen');
      if (!response.ok) return;
      return {file:await response.blob(), time:Number(response.headers.get('X-Captured-At'))*1000};
    },
    pendingPhoneChat: () => [...watched?.requests.values()||[]].some(r=>r.type==='PhoneRequest') ? watched.chatId : '',
    activeBot: () => agents.get(watched?.agentId)?.bot?.id,
    pointAgent: () => document.querySelector('[data-agent-id][aria-current="page"]')?.dataset.agentId ?? watched?.agentId ?? selectedAgentId ?? firstChat?.id,
    seaSpecies,
    rpc,
    request: json,
    async memoryFacts(agentId) {
      const botId = agents.get(agentId)?.bot?.id;
      if (!botId) return [];
      const { entities } = await json('/api/memory?bot_id=' + encodeURIComponent(botId));
      return entities.map(entity => ({
        factId: entity.scope + ':' + entity.name,
        text: (entity.scope === 'bot' ? '助手记忆' : '个人背景') + ' · ' +
          entity.name + ' · ' + entity.observations.join('；'),
        learnedAtMs: Date.parse(entity.updatedAt) || 0,
      }));
    },
    activeChat: () => watched ? agents.get(watched.agentId)?.chat : null,
    botId: agentId => agents.get(agentId ?? selectedAgentId)?.bot?.id ?? '',
    subscribe(listener) { push.add(listener); return () => push.delete(listener); },
    getTheme: () => localStorage.getItem(themeKey) ?? 'dark',
    setTheme: preference => localStorage.setItem(themeKey, preference),
    async account() {
      const { user } = await session().catch(error => {
        showConnectionError(error);
        throw error;
      });
      return { id: String(user.id), email: user.email, name: user.name };
    },
    async openComputer(agentId, mode) {
      await session();
      const chat = agents.get(agentId)?.chat;
      if (!chat) return null;
      const endpoint = url('/api/control');
      endpoint.protocol = endpoint.protocol === 'https:' ? 'wss:' : 'ws:';
      endpoint.search = new URLSearchParams({ token, chat_id: chat.id, target: 'browser', mode });
      const requests = watched?.chatId === chat.id ? [...watched.requests.values()] : [];
      const takeovers = requests.filter(r => r.type === 'Takeover' && r.data?.target === 'browser');
      const handoff = takeovers.find(r => r.id === selectedHandoff) ?? (takeovers.length === 1 ? takeovers[0] : null);
      if (handoff) endpoint.searchParams.set('request_id', handoff.id);
      const socket = new WebSocket(endpoint);
      socket.handoffId = mode === 'control' ? handoff?.id : undefined;
      return socket;
    },
    async readText(path) {
      const response = await file(path);
      if (!response) return null;
      const bytes = new Uint8Array(await response.arrayBuffer());
      const limit = 1_048_576;
      return { kind: 'text', text: new TextDecoder().decode(bytes.subarray(0, limit)), bytes: bytes.length, truncated: bytes.length > limit };
    },
    async resolveImage(path) {
      const response = await file(path);
      const type = response?.headers.get('Content-Type')?.split(';')[0];
      if (!['image/png', 'image/jpeg', 'image/webp', 'image/gif', 'image/avif'].includes(type)) return null;
      const blob = await response.blob();
      return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve({ kind: 'image', src: reader.result, width: null, height: null });
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(blob);
      });
    },
    async readBytes(path, limit = Infinity) {
      const response = await file(path);
      if (!response) return null;
      let bytes = new Uint8Array(await response.arrayBuffer());
      const meta = { size: bytes.length, resolvedName: fileNames.get(path) };
      if (meta.size > limit) return { kind: 'too-large', ...meta };
      if (/^text\/csv\b/i.test(response.headers.get('Content-Type') ?? '') &&
          !(bytes[0] === 239 && bytes[1] === 187 && bytes[2] === 191)) {
        // The renderer's spreadsheet engine otherwise interprets UTF-8 as a legacy code page.
        try {
          new TextDecoder('utf-8', { fatal: true }).decode(bytes);
          const marked = new Uint8Array(bytes.length + 3);
          marked.set([239, 187, 191]);
          marked.set(bytes, 3);
          bytes = marked;
        } catch { /* let the viewer detect other encodings */ }
      }
      return { kind: 'bytes', bytes, ...meta };
    },
    async stage(filename, bytes) {
      const form = new FormData();
      form.append('file', new Blob([bytes]), filename);
      const upload = await json('/api/uploads', 'POST', form);
      const path = filePath(upload);
      fileNames.set(path, upload.name);
      return { path, filename: upload.name, size: upload.size };
    },
    download,
  };
})();
