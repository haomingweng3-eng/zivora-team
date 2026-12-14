(() => {
const contextBridge = { exposeInMainWorld(name, api) { window[name] = api; } };
const webFrame = { getZoomFactor: () => 1 };
const process = { platform: navigator.platform.includes('Mac') ? 'darwin' : 'linux' };
// The installed renderer expects Electron telemetry IPC. Keep it local in this host.
window.__SENTRY_IPC__ = { 'sentry-ipc': {
  sendRendererStart() {}, sendScope() {}, sendEnvelope() {}, sendStatus() {}, sendStructuredLog() {},
} };
// Chrome cannot resolve Electron's favicon scheme. Keep external links usable.
const blankIcon = 'data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs=';
const imageSource = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src');
Object.defineProperty(HTMLImageElement.prototype, 'src', {
  ...imageSource,
  set(value) {
    if (typeof value === 'string' && !value.trim()) return this.removeAttribute('src');
    imageSource.set.call(this, typeof value === 'string' && value.startsWith('sand-favicon:') ? blankIcon : value);
  },
});
const setAttribute = HTMLImageElement.prototype.setAttribute;
HTMLImageElement.prototype.setAttribute = function(name, value) {
  if (name === 'src' && typeof value === 'string' && !value.trim()) return this.removeAttribute('src');
  setAttribute.call(this, name, name === 'src' && typeof value === 'string' && value.startsWith('sand-favicon:') ? blankIcon : value);
};

const orca = window.orcaRenderer;
const localRecords = new Map();
if (orca) {
  const prefix = 'orca.renderer.record.';
  for (const key of Object.keys(localStorage).filter(key => key.startsWith(prefix))) {
    try { localRecords.set(key.slice(prefix.length), JSON.parse(localStorage.getItem(key))); } catch {}
  }
}
const preference = orca?.getTheme() ?? 'dark';
const darkScheme = matchMedia('(prefers-color-scheme: dark)');
const theme = { preference, resolved: preference === 'system' ? (darkScheme.matches ? 'dark' : 'light') : preference };
const mainListeners = new Set();
function updateTheme(preference) {
  theme.preference = preference;
  theme.resolved = preference === 'system' ? (darkScheme.matches ? 'dark' : 'light') : preference;
  for (const listener of mainListeners) listener['theme-changed']?.({ ...theme });
}
darkScheme.addEventListener('change', () => {
  if (theme.preference === 'system') updateTheme('system');
});
const language = { preference: 'zh-CN', resolved: 'zh-CN' };
const previewAccount = 'preview@local.invalid';
const access = { state: 'granted', reason: 'unspecified' };
const experiments = { featureGates: {
  sand_simplified_right_pane: true,
  grok_bot_consistent_ia: true,
  grok_bot_all_bots_color_theming: true,
  sand_enable_accent_theming: true,
} };
const previewAgents = [
  { name: '日常总管', avatarShape: 'blob', avatarColor: 'black' },
  { name: '出行攻略', avatarShape: 'wedge', avatarColor: 'blue' },
  { name: '邮件秘书', avatarShape: 'flower', avatarColor: 'violet' },
  { name: '日程管家', avatarShape: 'pebble', avatarColor: 'cyan' },
  { name: '学习助手', avatarShape: 'cloud', avatarColor: 'brown' },
].map((agent, index) => ({
  ...agent,
  id: `00000000-0000-4000-8000-00000000000${index + 1}`,
  agentId: `00000000-0000-4000-8000-00000000000${index + 1}`,
  createdAtMs: 1760000000000 + index,
  updatedAtMs: 1760000000000 + index,
  description: '',
  avatarPhoto: null,
  avatarVersion: null,
  harness: 'temporal',
  viewerIsOwner: true,
}));
const documentDemo = [
  ['user', '把我周末要做的事整理一下。周六上午买菜，下午去图书馆，周日晚上和家人吃饭。'],
  ['assistant', '周六上午买菜、下午去图书馆，周日晚上留给家人。还没定具体时间的两项，我先按上午和下午记在清单里。'],
].map(([role, content], index) => ({
  kind: 'message', id: `preview-message-${index}`, seq: index + 1, role, content,
  timestampMs: 1760000000000 + index * 1000,
}));
const previewFilename = '周末清单.csv';
const previewPath = '/preview/' + previewFilename;
const previewCsv = '日期,时间,安排\n周六,上午,买菜\n周六,下午,图书馆\n周日,晚上,和家人吃饭\n';
const csvBytes = new TextEncoder().encode(previewCsv);
documentDemo.push({
  kind: 'send-message', id: 'preview-artifact', seq: 4, timestampMs: 1760000003000,
  message: { type: 'attachment', url: previewPath, file_name: previewFilename },
});

function previewTranscript({ id, agentId }) {
  return {
    entries: (id ?? agentId) === previewAgents[0].id ? documentDemo : [],
    nextBeforeSeq: null,
  };
}
async function orcaConnectorRows(agentId) {
  if (!orca) return [];
  const botId = orca.botId(agentId);
  const [{ connectors }, catalog] = await Promise.all([
    orca.request('/api/connectors'), orca.request('/api/plugins'),
  ]);
  const installed = new Set(catalog.installs.filter(i => i.bot_id === botId).map(i => i.plugin_id));
  const plugins = catalog.plugins.filter(p => p.manifest?.base_url && Array.isArray(p.manifest.endpoints)).map(p => ({
    id:p.id, name:p.name, description:p.manifest.description || p.slug, enabled:installed.has(p.id),
    plugin:true, botId, endpoints:p.manifest.endpoints,
  }));
  return connectors.concat(plugins);
}

async function serverRecords(botId = orca?.botId()) {
  if (!orca) return [];
  return (await orca.request('/api/mcp/servers?bot_id=' + encodeURIComponent(botId))).servers;
}

function desktopServer(s) {
  const blocked = new Set(s.disabled_tools);
  const count = s.cached_tools.filter(t => !blocked.has(t.name)).length;
  return {
    id:s.id, name:s.name, serverIdentifier:s.name, rowServerIdentifier:s.name, accountKey:'default', isTeamServer:false,
    transport:s.transport, customInstructions:s.custom_instructions || '', isEnabled:s.enabled,
    status:!s.enabled ? 'disabled' : s.cached_tools.length ? 'connected' : 'error',
    toolCount:count, disabledToolCount:s.cached_tools.length-count,
    toolPermissions:Object.fromEntries(Object.entries(s.permissions).filter(([key])=>!key.startsWith('$'))
      .concat(s.disabled_tools.map(key=>[key,'blocked']))),
    readPermission:s.permissions.$reads || 'auto_review', writePermission:'needs_approval',
  };
}

async function serverState(botId) {
  if (!orca) return {servers:[]};
  const [connections, apps] = await Promise.all([serverRecords(botId), orcaConnectorRows()]);
  const builtin = apps.filter(a=>a.enabled).map(a=>({
    id:'orca-'+a.id, pluginId:'orca-'+a.id, accountKey:'default', isTeamServer:false,
    name:a.id, serverIdentifier:'orca-'+a.id, rowServerIdentifier:'orca-'+a.id,
    transport:'local', status:'connected', customInstructions:'', toolCount:a.endpoints?.length || 0,
    disabledToolCount:0,
  }));
  return { servers:connections.map(desktopServer).concat(builtin) };
}

let lastBot;
document.addEventListener('orca-bot-selected', async () => {
  const botId = orca?.botId();
  if (!botId || botId === lastBot) return;
  lastBot = botId;
  // An empty invalidation asks the renderer to re-read membership. Nonempty
  // updates only patch the status of previously visible connections.
  for (const listener of mainListeners) listener['mcp-servers-updated']?.({servers:[]});
});

const serverPath = id => '/api/mcp/servers/' + encodeURIComponent(id);
async function changeServer(serverId, body) {
  await orca.request(serverPath(serverId), 'PATCH', body);
  return serverState();
}

  const connectorPaths = {
    trip: 'M2 13l8-4V4a2 2 0 0 1 4 0v5l8 4v2l-8-1v4l3 2v1l-5-1-5 1v-1l3-2v-4l-8 1z',
    '12306': 'M5 4q7-3 14 0v13H5z M5 11h14 M12 4v7 M8 14h.5 M15 14h.5 M8 17l-3 4 M16 17l3 4',
    browser: 'M2 5h20v15H2z M2 9h20 M6 7h.1 M9 7h.1',
    workspace: 'M2 6h8l2 2h10v12H2z M2 11h20',
    calendar: 'M3 5h18v16H3z M7 3v4 M17 3v4 M3 10h18 M8 15h3',
    mail: 'M2 5h20v14H2z M2 6l10 8L22 6',
    watch: 'M2 12Q12 -3 22 12Q12 27 2 12Z M15 12a3 3 0 1 1-6 0a3 3 0 1 1 6 0',
    documents: 'M5 2h9l5 5v15H5z M14 2v6h5 M9 12h6 M9 16h5',
    weather: 'M6 19a4 4 0 1 1 1-8a6 6 0 0 1 12 1a3.5 3.5 0 0 1 0 7z M4 7a4 4 0 0 1 7-3',
  };
const appInfo = {
  browser: ['productivity','#007aff','浏览网页，随时接管工作电脑'],
  workspace: ['productivity','#449beb','整理文件，保存工作成果'],
  calendar: ['productivity','#e94747','生成日程，导出 .ics 文件'],
  mail: ['communication','#2876ed','起草和修改邮件，核对收件人'],
  documents: ['data','#5356bd','阅读文档、表格和 PDF'],
  watch: ['data','#8756d6','定期查看网页变化'],
  weather: ['data','#168bd4','查询天气和逐小时预报'],
  trip: ['lifestyle','#2864ff','查询航班价格和酒店房态'],
  '12306': ['lifestyle','#0057a0','查询车次和票价'],
};
function appMetadata(row) {
  const [key, color, summary] = appInfo[row.id] ?? ['productivity','#777',row.description];
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="80" height="80" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" fill="${color}"/><path transform="translate(4 4)" d="${connectorPaths[row.id] ?? connectorPaths.browser}" fill="none" stroke="white" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
  const brand = {trip:'trip','12306':'rail'}[row.id];
  const iconUrl = brand ? location.origin + '/connectors/' + brand + '.ico' : 'data:image/svg+xml,' + encodeURIComponent(svg);
  return {category: {productivity:'效率',communication:'通信',data:'数据',lifestyle:'出行'}[key],
    categoryKeys:[{communication:'INBOX_AND_COLLABORATION',data:'DATA_ANALYTICS',lifestyle:'TRAVEL_AND_LIFESTYLE'}[key] ?? 'PRODUCTIVITY'], iconUrl, description:row.available === false ? '当前不可用 · ' + summary : summary};
}

async function nativeCatalog() {
  return (await orcaConnectorRows()).map(row => ({
    id: 'orca-' + row.id, pluginId: 'orca-' + row.id, pluginName: row.id,
    name: row.id, displayName: row.name, description: row.description,
    ...appMetadata(row), sourceUrls: [],
    connectors: [{ name: row.id, description: row.description }],
    skills: [], variableFields: [], unsupportedVariableFieldKeys: [],
    isPublicListed: true,
  }));
}

async function setLocalConnector(pluginId, enabled) {
  const rows = await orcaConnectorRows();
  const row = rows.find(connector => 'orca-' + connector.id === pluginId);
  if (!row) throw new Error('此连接器当前不可用');
  if (row.plugin) {
    if (!row.botId) throw new Error('请先选择一个伙伴');
    await orca.request('/api/plugins/' + encodeURIComponent(row.id) + '/install?bot_id=' +
      encodeURIComponent(row.botId), enabled ? 'POST' : 'DELETE');
  } else {
    await orca.request('/api/connectors/' + row.id, 'PATCH', { enabled });
  }
  return serverState();
}

function nativeSkill(skill) {
  return {
    id: skill.id,
    name: skill.name,
    description: `第 ${skill.revision} 版 · ${skill.reviewed ? '已审阅' : '草稿'}`,
    body: skill.body + '\n\n' + skill.steps.map((step, index) => `${index + 1}. ${step}`).join('\n'),
  };
}

function nativeRevisionId(skill) {
  return `${skill.id}:${skill.revision}`;
}

async function nativeSkillHistory({ agentId, name }) {
  if (!agentId || !name) return [];
  const agents = await orca.rpc.listAgents();
  if (!agents.some(agent => agent.id === agentId)) return [];
  const { skills } = await orca.request('/api/skills');
  const matches = skills.filter(skill => skill.name === name);
  if (matches.length !== 1) return [];
  const id = encodeURIComponent(matches[0].id);
  return (await orca.request('/api/skills/' + id + '/revisions')).revisions;
}

const skillCoordinator = {
  async getPluginSyncStatus() {
    // Locally installed workflows don't require remote skill synchronization.
    return { authBlocked:[] };
  },
  async getSubagents({id,agentId}) {
    const chat = id ?? agentId;
    if (!chat || !chat.startsWith('ses_')) return [];
    const state = await orca.request('/api/chats/'+encodeURIComponent(chat)+'/status');
    return state.workers.map(w=>({id:w.id, agentId:chat, name:w.name||w.agent, status:w.activity}));
  },
  async skillsCatalog() { return (await nativeCatalog()).flatMap(entry => entry.skills); },
  async getAgentWorkflows({ id }) {
    if (!orca || !id) return [];
    const { skills } = await orca.request('/api/skills');
    return skills.filter(skill => skill.reviewed).map(skill => ({
      ...nativeSkill(skill), source: 'workflow', sourceRef: null, pluginId: null,
      trigger: null, scheduleDescription: null, publishedByCurrentUser: false,
      createdAt: Math.round(skill.created_at * 1000), lastRunAt: null,
      nextRunAt: null, helperScripts: [], runs: [], filePath: '',
    }));
  },
  // Local connectors currently bundle no installable skills. The renderer
  // consumes only newly installed plugin skills here, never personal drafts.
  async syncPluginSkills() {
    const catalog = await nativeCatalog();
    if (catalog.some(entry => entry.skills.length)) throw new Error('连接器技能尚未安装');
    return [];
  },
};

const main = {
  subscribe(listener) {
    mainListeners.add(listener);
    const off = orca?.subscribe?.(event => {
      if (event?.kind !== 'event' || event.family !== 'agent-activity') return;
      listener?.['agent-activity']?.(event.payload);
    });
    return () => { mainListeners.delete(listener); off?.(); };
  },
  async markDeepLinksReady() {},
  async getThemeState() { return theme; },
  // --- 资料库 / 插件 / 技能 / 会话：映射到 openmuse 的真实接口 ---
  async listLibraryDocs() {
    const data = await orca.request('/api/library');
    const artifacts = Array.isArray(data?.artifacts) ? data.artifacts : [];
    return { docs: artifacts.map(item => ({
      id: item.id, title: item.name || item.title || item.id, kind: item.kind || 'file',
      createdAtMs: item.created_at ? Math.round(item.created_at * 1000) : undefined,
    })), listedAtMs: Date.now() };
  },
  async listLibraryOrders() { return { orders: [], listedAtMs: Date.now() }; },
  async listLibraryPins() { return { pins: [], listedAtMs: Date.now() }; },
  async getGrokBotAgentPlugins({agentId}={}) {
    const connectors = await orcaConnectorRows(agentId);
    return {
      marketplace: null,
      plugins: connectors.map(connector => ({
        id: 'orca-' + connector.id, name: connector.id, displayName: connector.name,
        description: connector.description || '', isPublished: true,
        status: connector.enabled === false ? 'PLUGIN_STATUS_DISABLED' : 'PLUGIN_STATUS_APPROVED',
      })),
      serviceAccountsEnabled: false,
      delegatedAuth: { available: false, shareablePluginIds: [] },
    };
  },
  async getGrokBotAgentBotSkills() {
    const data = await orca.request('/api/skills');
    const skills = Array.isArray(data?.skills) ? data.skills : [];
    return skills.map(skill => ({ id: skill.id, name: skill.name,
      description: skill.description || '', body: skill.body || '' }));
  },
  async listGrokBotAgentSessions({ agentId } = {}) {
    const data = await orca.request('/api/chats');
    const chats = Array.isArray(data?.chats) ? data.chats : [];
    return chats.filter(chat => !agentId || chat.bot_id === agentId)
      .map(chat => ({ id: chat.id, title: chat.title || '', updatedAtMs: Math.round((chat.updated_at || 0) * 1000) }));
  },
  async getGrokBotAgentLinkAccess() { return 'allowed'; },
  // 自动审查规则：对应 /api/me/auto-review（allow/block 句子、≤20 条、单条 ≤1000 字）
  async setAutoReviewInstructions({ instructions } = {}) {
    if (!orca || !instructions) return { kind: 'failed' };
    const payload = {
      isEnabled: instructions.isEnabled !== false,
      allowInstructions: Array.isArray(instructions.allowInstructions) ? instructions.allowInstructions : [],
      blockInstructions: Array.isArray(instructions.blockInstructions) ? instructions.blockInstructions : [],
      approvalMode: instructions.approvalMode || 'auto_review',
    };
    try {
      await orca.request('/api/me/auto-review', 'PATCH', payload);
      return { kind: 'saved' };
    } catch (error) {
      console.info('[orca] auto-review save failed', error?.message);
      return { kind: 'failed' };
    }
  },
  async getGrokBotAgentPreview() {
    const data = await orca.request('/api/chats');
    const chats = Array.isArray(data?.chats) ? data.chats : [];
    return { people: [], stats: { turnsLast30Days: chats.length }, popularWithRoles: [] };
  },
  async setThemePreference(preference) {
    const value = typeof preference === 'string' ? preference : preference?.preference;
    if (['dark', 'light', 'system'].includes(value)) {
      orca?.setTheme(value);
      updateTheme(value);
    }
    return theme;
  },
  async getLanguageState() { return language; },
  async getCursorAuthStatus() {
    const user = await orca?.account();
    return {
      kind: 'logged-in', authId: user?.id ?? 'preview-local', serverAuthId: user?.id ?? 'preview-local',
      email: user?.email ?? previewAccount, displayName: user?.name ?? '本地演示', profilePictureUrl: null,
      expiresAt: 4102444800000, profileReady: true, isAnysphereUser: false,
      isXaiInternalUser: false, isWorkAccount: false, accountGeneration: 1,
    };
  },
  async getOnboardingSeen() { return true; },
  async getSandAccess() { return access; },
  async getSandAccessFresh() { return access; },
  async getGrokBotTermsRecord() { return { seenAtMs: 1 }; },
  async getWindowState() { return { isFullscreen: false, isMaximized: false }; },
  async isWindowShown() { return true; },
  async getBotColorInChatEnabled() { return true; },
  async getEgressTunnelEnabled() { return false; },
  async getEgressTunnelForcedByAdmin() { return false; },
  async getWebauthnProxyEnabled() { return false; },
  async getGrokBotAgentTemplateSkills() { return []; },
  async getGrokBotUserSkills() {
    const { skills } = orca ? await orca.request('/api/skills') : { skills: [] };
    return { heldOnBox: false, skills: skills.map(nativeSkill) };
  },
  async getMcpPluginLogo({ url }) {
    if (typeof url !== 'string') return null;
    if (url.startsWith('data:image/svg+xml,') || url === location.origin + '/connectors/trip.ico' ||
        url === location.origin + '/connectors/rail.ico') return url;
    return null;
  },
  async getMcpCatalog() { return nativeCatalog(); },
  async refreshMcpCatalog() { return nativeCatalog(); },
  async getMcpTeamCatalog() { return []; },
  async getEffectivePlugins() {
    return (await orcaConnectorRows()).filter(row => row.enabled).map(row => ({
      ...appMetadata(row), pluginId: 'orca-' + row.id, name: row.id, displayName: row.name,
      installMode: 'user', isEnabled: row.enabled,
      connectors: [{ name: row.id, description: row.description }],
    }));
  },
  async installEntry({ entryId }) { return setLocalConnector(entryId, true); },
  async uninstallPlugin({ pluginId }) {
    return { removed: true, state: await setLocalConnector(pluginId, false) };
  },
  async getMcpTeamPopularity() { return {}; },
  async getMcpMarketplaceLinkNeeds() { return { bitbucketServerHostIds: [] }; },
  async listGrokBotUserBotMemories({ agentId }) {
    return orca ? orca.memoryFacts(agentId) : [];
  },
  async getMcpState() { return serverState(); },
  async addMcpServer({name, configJson}) {
    const bot_id = orca.botId();
    if (!bot_id) throw new Error('请先选择要连接的伙伴');
    const config = JSON.parse(configJson);
    if (config.auth?.CLIENT_ID) throw new Error('此连接器需要 OAuth，当前只支持 HTTP 标头认证。');
    if ((await serverRecords(bot_id)).some(s => s.bot_id === bot_id && s.name === name.trim())) {
      throw new Error('当前伙伴已有同名连接器');
    }
    const result = await orca.request('/api/mcp/servers','POST',{
      name, bot_id, transport:config.command ? 'stdio' : config.type === 'sse' ? 'sse' : 'http',
      url:config.url, headers:config.headers, command:config.command, args:config.args, env:config.env,
    });
    if (result.inspect_warning) throw new Error(result.inspect_warning);
    return serverState();
  },
  async removeMcpServer({serverId}) {
    await orca.request(serverPath(serverId),'DELETE');
    return { removed:true, state:await serverState() };
  },
  async listMcpServerTools({serverId, demand}) {
    if (serverId.startsWith('orca-')) {
      const row = (await orcaConnectorRows()).find(r=>'orca-'+r.id===serverId);
      return (row?.endpoints || []).map(t=>({name:t.name,description:t.description,inputSchema:t.parameters,
        readOnly:['GET','HEAD'].includes(t.method), disabled:false}));
    }
    let record = (await serverRecords()).find(s=>s.id===serverId);
    if (!record) return [];
    if (record.enabled && (!record.cached_tools.length || demand !== 'background')) {
      await orca.request(serverPath(serverId)+'/refresh','POST');
      record = (await serverRecords()).find(s=>s.id===serverId);
    }
    return (record?.cached_tools || []).map(t => {
      const readOnly = !!t.annotations?.read_only && !t.annotations?.destructive;
      return {name:t.name, description:t.description, inputSchema:t.input_schema,
        readOnly, isReadOnly:readOnly, readOnlyHint:readOnly,
        isDisabled:record.disabled_tools.includes(t.name),
        groupPermission:readOnly ? record.permissions.$reads || 'auto_review' : 'needs_approval',
        permission:record.disabled_tools.includes(t.name)
          ? 'blocked' : readOnly ? record.permissions[t.name] || record.permissions.$reads || 'auto_review' : 'needs_approval'};
    });
  },
  async setMcpCustomInstructions({serverId,instructions}) {
    return changeServer(serverId,{custom_instructions:instructions});
  },
  async setGrokConnectorEnabled({serverId,enabled}) { return changeServer(serverId,{enabled}); },
  async setMcpToolPermissions({serverId,tools,reads,writes}) {
    await orca.request(serverPath(serverId), 'PATCH', {tools,reads,writes});
    return main.listMcpServerTools({serverId,demand:'background'});
  },
  async getHostSidebarSections() { return null; },
  async getHostPinnedAgents() { return []; },
  async getServerPinnedAgents() { return []; },
  async getExperimentsSnapshot() { return experiments; },
  async getVoiceCallEngine() { return 'renderer'; },
  async getLocalPitmanState() { return { isRecorderReady: false, session: null }; },
  async getCursorSelectedTeam() { return { selectedTeamId: null, fallback: null }; },
  async listCursorAccounts() { return { accounts: [], activeAccountId: null }; },
  async getOktaBotCreateAvailability() { return { kind: 'unavailable' }; },
  async getGrokBotConnectedApps() { return { connections: [] }; },
  async deleteAgents(body) {
    return main.wireCall({ route: 'box:deleteAgents', body });
  },
  async wireCall({ route, body }) {
    if (typeof window !== 'undefined' && new URLSearchParams(location.search).has('debug')) console.info('[orca] wireCall', route);
    if (orca && route === 'cursor:aiserver.v1.GrokBotService/ListGrokBotSkillRevisions') {
      const history = await nativeSkillHistory(body);
      const revisions = history.map((skill, index) => {
        const prior = history[index + 1];
        const replaced = prior && nativeSkill(prior);
        return {
          id: nativeRevisionId(skill),
          author: 'GROK_BOT_SKILL_REVISION_AUTHOR_PERSON',
          atMs: Math.round(skill.created_at * 1000),
          resultVersion: String(skill.revision),
          replacedVersion: prior ? String(prior.revision) : '',
          created: !prior,
          ...(replaced && { content: replaced.body, description: replaced.description }),
        };
      });
      return { kind: 'reply', json: { revisions, skillVersion: revisions[0]?.resultVersion ?? '' } };
    }
    if (orca && route === 'cursor:aiserver.v1.GrokBotService/RevertGrokBotSkill') {
      const history = await nativeSkillHistory(body);
      const current = history[0];
      const selected = history.findIndex(skill => nativeRevisionId(skill) === body.revisionId);
      const prior = selected < 0 ? undefined : history[selected + 1];
      if (!prior || String(current.revision) !== body.skillVersion) return { kind: 'reply', json: {} };
      try {
        const restored = await orca.request('/api/skills/' + encodeURIComponent(current.id) + '/revert', 'POST', {
          revision: prior.revision, expected: current.revision,
        });
        return { kind: 'reply', json: { skill: nativeSkill(restored) } };
      } catch (error) {
        if (/\((404|409)\)$/.test(error.message)) return { kind: 'reply', json: {} };
        throw error;
      }
    }
    if (orca && route === 'cursor:aiserver.v1.GrokBotService/DismissGrokBotWidget') {
      const result = await orca.rpc.respondToWidget({agentId:body?.agentId,entryId:body?.entryId,dismissed:true});
      return {kind:'reply',json:{accepted:result?.ok === true}};
    }
    if (orca && route === 'cursor:aiserver.v1.GrokBotService/RespondGrokBotWidget') {
      const result = await orca.rpc.respondToWidget(body);
      return { kind: 'reply', json: { accepted: result?.ok === true } };
    }
    if (orca && route === 'cursor:aiserver.v1.GrokBotService/SendGrokBotDraft') {
      const result = await orca.rpc.sendDraft({ entryId: body?.entryId, draft: body?.email ?? body?.draft });
      return { kind: 'reply', json: result ?? {} };
    }
    if (orca && route === 'cursor:aiserver.v1.GrokBotService/DiscardGrokBotDraft') {
      const result = await orca.rpc.discardDraft({ entryId: body?.entryId });
      return { kind: 'reply', json: result ?? {} };
    }
    if (orca && (route === 'box:submitUserForm' || route === 'cursor:aiserver.v1.GrokBotService/SubmitGrokBotUserForm')) {
      console.info('[orca] submitUserForm keys', JSON.stringify(Object.keys(body || {})));
      const accepted = await orca.rpc.submitUserForm(body);
      return { kind: 'reply', json: { accepted: accepted === true } };
    }
    if (orca && (route === 'box:deleteAgents' || route === 'box:deleteChats')) {
      const ids = body?.ids ?? body?.agentIds ?? body?.chatIds ?? [];
      const result = await orca.rpc.deleteChats(ids, route === 'box:deleteAgents');
      return { kind: 'reply', json: {
        transcript: [], ok: result?.ok === true, refusedAgentIds: [], failedAgentIds: result?.failed ?? [],
      } };
    }
    if (orca && (route === 'box:resolveLocalToolPermission'
                 || route === 'cursor:aiserver.v1.GrokBotService/ResolveGrokBotLocalToolPermission')) {
      if (new URLSearchParams(location.search).has('debug'))
        console.info('[orca] resolveLocalToolPermission', JSON.stringify(body));
      const resolution = body?.resolution === 2 || body?.resolution === 'DENIED' ? 'deny'
        : body?.resolution === 3 || body?.resolution === 'ALWAYS' ? 'always' : 'approve';
      const ids = body?.applyToGroup && Array.isArray(body?.groupRequestIds) && body.groupRequestIds.length
        ? body.groupRequestIds : [body?.requestId].filter(Boolean);
      for (const reqId of ids) {
        await orca.rpc.respondToRequest({ requestId: reqId, decision: resolution });
      }
      return { kind: 'reply', json: { ok: true } };
    }
    if (orca && route === 'cursor:aiserver.v1.GrokBotService/GetGrokBotInviteByEmailAccess') {
      // 启动时会被调用一次；原版用它判断"通过邮箱邀请进来的 Bot 访问权"。
      // 我们没有邀请体系，返回明确的"无访问权"，渲染层就不会显示邀请横幅。
      return { kind: 'reply', json: { hasAccess: false, access: 'none', invite: null } };
    }
    if (orca && route === 'cursor:aiserver.v1.DashboardService/GetTeams') {
      return { kind: 'reply', json: { teams: [] } };
    }
    if (orca && route === 'cursor:aiserver.v1.GrokBotService/ResolveGrokBotAutoReviewApproval') {
      const ids = body?.applyToGroup && Array.isArray(body?.groupRequestIds) && body.groupRequestIds.length
        ? body.groupRequestIds
        : [body?.requestId].filter(Boolean);
      const resolution = body?.resolution === 2 || body?.resolution === 'DENIED' ? 'deny'
        : body?.resolution === 3 || body?.resolution === 'ALWAYS' ? 'always' : 'approve';
      let dispatched = false;
      for (const reqId of ids) {
        await orca.rpc.respondToRequest({ requestId: reqId, decision: resolution, approvedCommand: body?.approvedCommand });
        dispatched = true;
      }
      return { kind: 'reply', json: { dispatched, workflowId: body?.sessionId ?? '' } };
    }
    if (orca && route === 'cursor:aiserver.v1.DashboardService/GetEffectiveUserPlugins') {
      const connectors = await orcaConnectorRows();
      return { kind: 'reply', json: { plugins: connectors.filter(c => c.enabled !== false).map(connector => ({
        id: 'orca-' + connector.id, name: connector.id, displayName: connector.name,
        description: connector.description, isPublished: true, status: 'PLUGIN_STATUS_APPROVED',
        mcpServers: [{ name: connector.id, description: connector.description }],
      })) } };
    }
    if (orca && route === 'cursor:aiserver.v1.DashboardService/GetAvailableMcpServers') {
      const connectors = await orcaConnectorRows();
      return { kind: 'reply', json: { servers: connectors.map(connector => ({
        name: connector.id, displayName: connector.name, description: connector.description,
        connected: connector.enabled !== false,
      })) } };
    }
    if (orca && route === 'box:setAgentUnread' && body?.id) {
      if (!body.isUnread) await orca.request('/api/chats/' + encodeURIComponent(body.id) + '/read', 'POST');
      return { kind: 'reply', json: {} };
    }
    if (orca && route === 'cursor:aiserver.v1.DashboardService/ListMarketplaces') {
      return { kind: 'reply', json: { marketplaces: [] } };
    }
    if (orca && route === 'cursor:aiserver.v1.DashboardService/ListMarketplacePlugins') {
      const connectors = await orcaConnectorRows();
      return { kind: 'reply', json: { plugins: connectors.map(connector => ({
        id: 'orca-' + connector.id, name: connector.id, displayName: connector.name,
        description: connector.description, isPublished: true, status: 'PLUGIN_STATUS_APPROVED',
        mcpServers: [{ name: connector.id, description: connector.description }],
      })) } };
    }
    console.info('[orca] unserved route:', route);
    return { kind: 'unserved', route };
  },
  async getSandMachines() { return { machines: [], currentMachineRemoved: false }; },
  async signalBoxIntent() {},
  async reportBoxVisibility() {},
  async reportVncSession() {},
  async reportVncLiveness() {},
  async readAttachmentText({ path }) {
    if (orca) return orca.readText(path);
    return path === previewPath
      ? { kind: 'text', text: previewCsv, bytes: csvBytes.length, truncated: false }
      : null;
  },
  async resolveAttachmentMedia({ source }) { return orca?.resolveImage(source) ?? null; },
  async readAttachmentBytes({ path, maxBytes }) {
    if (orca) return orca.readBytes(path, maxBytes);
    if (path !== previewPath) return null;
    const file = { size: csvBytes.length, resolvedName: previewFilename };
    return csvBytes.length > maxBytes
      ? { kind: 'too-large', ...file }
      : { kind: 'bytes', bytes: csvBytes, ...file };
  },
  async stageAttachmentBytes({ filename, bytes }) {
    return orca?.stage(filename, bytes);
  },
  async downloadAttachment({ path, suggestedName }) {
    await orca?.download(path, suggestedName);
  },
  async downloadAttachments({ downloads }) {
    for (const { path, suggestedName } of downloads) await orca?.download(path, suggestedName);
  },
  async exposeFeatureGate() {},
  async setViewingAgent() {},
  async setUnreadFilterMenuChecked() {},
  async getCursorLoginFlight() { return { kind: 'idle' }; },
  async reportClientFailure(report) {
    // 原版的失败报告字段是 kind 特有的（如 client_persistence 带 op/outcome/slice/bytes/error），
    // 一律透传，方便定位。
    console.info('[preview] renderer fault:', JSON.stringify(report ?? {}));
  },
  async readClientPersistence({ key }) {
    return localRecords.get(key) ?? null;
  },
  async readManyClientPersistence({ include, exclude }) {
    const longest = (key, prefixes) => Math.max(0,
      ...prefixes.filter(prefix => key.startsWith(prefix)).map(prefix => prefix.length));
    return Object.fromEntries(Array.from(localRecords).filter(([key]) =>
      longest(key, include) > longest(key, exclude)));
  },
  async noteSentryConversation() {},
  async reportHeapMetrics() {},
  async writeClientPersistence({ key, value }) {
    localRecords.set(key, value);
    if (orca) localStorage.setItem('orca.renderer.record.' + key, JSON.stringify(value));
  },
  async removeClientPersistence({ key }) {
    localRecords.delete(key);
    if (orca) localStorage.removeItem('orca.renderer.record.' + key);
  },
  async listClientPersistenceKeys({ prefix }) {
    return Array.from(localRecords.keys()).filter(key => key.startsWith(prefix));
  },
  async hasMigratedClientPersistence() {
    return true;
  },
  async migrateClientPersistence() {},
};

const quietDefaults = new Proxy(Object.create(null), {
  get(_, name) {
    if (typeof name !== 'string' || name === 'then') return undefined;
    if (/^subscribe/.test(name)) return () => () => {};
    if (/^(?:is|has|can|should)/.test(name)) return async () => false;
    return async () => null;
  },
});
const desktopMain = orca ? new Proxy(main, {
  get(target, name) {
    if (Object.hasOwn(target, name)) return target[name];
    if (typeof name === 'string' && new URLSearchParams(location.search).has('debug'))
      console.info('[orca] bridge fallback:', name);
    return quietDefaults[name];
  },
}) : main;

contextBridge.exposeInMainWorld('desktop', {
  main: desktopMain,
  boot: {
    theme,
    language,
    websiteUrl: window.location.origin,
    experiments,
    isBotColorInChatEnabled: true,
    isAssistiveTechEnabled: false,
  },
  environment: {
    platform: process.platform,
    systemVersion: '15',
    isDev: false,
    isWaylandClient: false,
    usesProductionBackend: false,
    isolatedDeployment: true,
    analyticsOptedOut: true,
  },
  local: {
    getZoomFactor: () => webFrame.getZoomFactor(),
    noteRendererAlive: () => console.info('[preview] renderer alive'),
    noteBootGateLanded: () => console.info('[preview] boot gate landed'),
    noteBootGateOpened: () => console.info('[preview] boot gate opened'),
  },
});

contextBridge.exposeInMainWorld('coordinatorPort', {
  claim({ onPort }) {
    const listeners = new Set();
    const emit = data => queueMicrotask(() => {
      for (const listen of listeners) listen({ data });
    });
    const disconnect = orca?.subscribe(emit);
    return {
      request: async () => {
        const accountSlot = (await orca?.account())?.id ?? 'preview-local';
        queueMicrotask(() => onPort({
        accountSlot,
        addEventListener(type, listener) {
          if (type === 'message') listeners.add(listener);
        },
        close() { listeners.clear(); disconnect?.(); },
        start() {},
        async postMessage(message) {
          if (message.kind === 'lifecycle' && message.phase === 'hello') {
            emit({ kind: 'lifecycle', phase: 'ready', protocolVersion: 3 });
          }
          if (message.kind === 'request') {
            const previewReplies = {
              getTeachRecordingStatus: { kind: 'idle' },
              takeTeachLearningPrompts: [],
              listAgents: previewAgents,
              countAgents: previewAgents.length,
              getMainAgent: { agentId: previewAgents[0].agentId },
              getServerAgentRoster: { status: 'disabled' },
              getAgentTranscriptTail: previewTranscript(message.args),
              openAgentTail: previewTranscript(message.args),
              getBotTemplateExportPolicy: {},
              getHostStatus: { hostVersion: null, latestHostVersion: null,
                hostUpdateAvailable: null, isBusy: false, capabilities: [] },
              getTrays: [],
              getAsyncTasks: [],
              getAgentAutomations: [],
              isEgressTunnelAvailable: false,
            };
            try {
              const handler = orca && Object.hasOwn(skillCoordinator, message.method)
                ? skillCoordinator[message.method] : orca?.rpc[message.method];
              const value = handler ? await handler(message.args ?? {}) :
                Object.hasOwn(previewReplies, message.method) ? previewReplies[message.method] :
                  await quietDefaults[message.method]?.();
              emit({ kind: 'reply', requestId: message.requestId, outcome: { status: 'ok', value } });
            } catch (error) {
              console.info('[orca] coordinator failure:', message.method, error.message);
              emit({ kind: 'reply', requestId: message.requestId,
                outcome: { status: 'error', failure: { code: 'source/unavailable', message: error.message } } });
            }
          }
        },
      }));
      },
      release() { disconnect?.(); },
    };
  },
});

window.addEventListener('error', event => {
  console.info('[preview] startup error:', event.message);
});
window.addEventListener('unhandledrejection', event => {
  console.info('[preview] rejected startup operation:', event.reason?.message);
});
const bootObserver = new PerformanceObserver(list => {
  for (const mark of list.getEntries()) {
    if (mark.name.startsWith('sand.boot.')) console.info('[preview]', mark.name);
  }
});
bootObserver.observe({ type: 'mark', buffered: true });

})();
