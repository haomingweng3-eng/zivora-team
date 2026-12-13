// Desktop presentation layer. Keep the transcript, keyboard handling and file viewer native.
(() => {
  const el = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const choices = new Map();
  function comparison(message, insertDraft) {
    const {title, criteria, options} = message.data;
    const card = el('section', '', 'z-compare');
    const header = el('header');
    const filter = el('button', '只看差异');
    const table = el('table');
    table.style.minWidth = (96 + options.length * 152) + "px";
    const scroll = el('div', '', 'z-matrix');
    const footer = el('footer');
    const action = el('button', '引用到对话');
    const status = el('span');
    status.setAttribute('aria-live', 'polite');
    const state = choices.get(message.id) || {selected:new Set(), diff:false};
    choices.set(message.id, state);
    if (choices.size > 100) choices.delete(choices.keys().next().value);
    const heads = table.createTHead().insertRow();
    heads.append(el('th','方案'));
    const buttons = options.map((option, i) => {
      const cell = el('th');
      const button = el('button', option.name);
      button.onclick = () => {
        if (state.selected.has(i)) state.selected.delete(i);
        else state.selected.add(i);
        render();
      };
      cell.append(button);
      heads.append(cell);
      return button;
    });
    const body = table.createTBody();
    criteria.forEach((name, i) => {
      const row = body.insertRow();
      row.append(el('th', name));
      const cells = options.map(o => o.values[i]);
      for (const value of cells) row.append(el('td', value));
      row.dataset.same = String(new Set(cells).size === 1);
    });
    function render() {
      filter.setAttribute('aria-pressed', state.diff);
      filter.textContent = state.diff ? '显示全部' : '只看差异';
      for (const row of body.rows) row.hidden = state.diff && row.dataset.same === 'true';
      buttons.forEach((button,i) => {
        button.setAttribute('aria-pressed',state.selected.has(i));
        for (const row of table.rows) row.cells[i+1].classList.toggle('chosen',state.selected.has(i));
      });
      action.disabled = !state.selected.size;
      status.textContent = state.selected.size ? '已选 ' + state.selected.size + ' 个方案' : '点选方案，可继续追问';
    }
    filter.hidden = !body.querySelector('[data-same=true]') || !body.querySelector('[data-same=false]');
    filter.onclick = () => { state.diff = !state.diff; render(); };
    action.onclick = () => insertDraft('关于「' + title + '」，我想进一步了解' +
      [...state.selected].map(i => '「' + options[i].name + '」').join('和') + '，');
    header.append(el('strong',title),filter);
    footer.append(status,action);
    scroll.append(table);
    card.append(header,scroll,footer);
    render();
    return card;
  }

  function scrollHost(node, boundary) {
    for (; node && !node.matches(boundary); node = node.parentElement) {
      if (/^(auto|scroll)$/.test(getComputedStyle(node).overflowY)) return node;
    }
  }

  // Virtual rows are positioned by the renderer. Reserve space on the viewport only.
  function syncInsets() {
    const log = document.querySelector('main.sand-chat .sand-virtual-transcript__inner');
    const list = document.querySelector('.sand-agents-sidebar .sand-agent-item');
    if (log && !log.closest('.z-log')) scrollHost(log,'.sand-chat')?.classList.add('z-log');
    if (list && !list.closest('.z-list')) scrollHost(list.parentElement,'.sand-agents-sidebar')?.classList.add('z-list');
  }

  let pet, drawerPet, target = null, lastPet = { face: 'idle', speciesId: 'mini' }, rafPending = false;
  function aim(point) {
    target = point;
    for (const c of [pet, drawerPet]) {
      if (c?.isConnected) ZivoraMotion.bind(c,c.dataset.pose,target,c.asset,ZivoraSpec.palette[c.asset.id]);
    }
  }
  document.addEventListener('pointermove', e => {
    const active = [pet, drawerPet].find(c => c?.isConnected);
    if (!active || e.pointerType === 'touch') return;
    const r = active.getBoundingClientRect();
    const dx = e.clientX-r.left-r.width/2, dy = e.clientY-r.top-r.height/2;
    if (Math.hypot(dx,dy) < 240) aim({x:Math.tanh(dx/80),y:Math.tanh(dy/80)});
    else if (target) aim(null);
  },{passive:true});
  document.addEventListener('pointerleave',()=>aim(null));

  function mountPet(canvasRef, host, face, asset) {
    if (!asset || !host) {
      canvasRef?.remove();
      return null;
    }
    if (!canvasRef || canvasRef.parentNode !== host) {
      canvasRef?.remove();
      canvasRef = el('canvas','','z-pet');
      canvasRef.setAttribute('role','img');
      host.append(canvasRef);
    }
    if (canvasRef.asset !== asset || canvasRef.dataset.pose !== face) {
      canvasRef.asset = asset;
      canvasRef.dataset.pose = face;
      canvasRef.setAttribute('aria-label',asset.name+' · '+ZivoraSpec.labels[face]);
    }
    return canvasRef;
  }

  function syncPet(next) {
    if (next?.face) lastPet = { face: next.face, speciesId: next.speciesId || 'mini' };
    const { face, speciesId } = lastPet;
    const species = [ZivoraSpec.mini,...ZivoraSpec.family].find(a=>a.id===speciesId);
    const asset = species || ZivoraSpec.mini;
    pet = mountPet(pet, document.querySelector('.sand-chat-header__avatar'), face, asset);
    drawerPet = mountPet(drawerPet, document.querySelector('.sand-info-pane .sand-grok-bot-mark.sand-agent-avatar'), face, asset);
    aim(target);
  }

  function schedulePetSync() {
    if (rafPending) return;
    rafPending = true;
    requestAnimationFrame(() => {
      rafPending = false;
      const headerHost = document.querySelector('.sand-chat-header__avatar');
      const drawerHost = document.querySelector('.sand-info-pane .sand-grok-bot-mark.sand-agent-avatar');
      if ((headerHost && !headerHost.querySelector('.z-pet')) || (drawerHost && !drawerHost.querySelector('.z-pet'))) {
        syncPet();
      }
    });
  }
  new MutationObserver(schedulePetSync).observe(document.documentElement, { childList: true, subtree: true });
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => syncPet());
  else syncPet();

  function sync(watched, insertDraft, avatar) {
    syncInsets();
    if (avatar?.face) syncPet(avatar);
    else schedulePetSync();
    const header = document.querySelector('.sand-agents-sidebar__header');
    if (header && !header.querySelector('.z-brand')) {
      const brand = el('div','Zivora','z-brand');
      brand.title = '知意而行 · 知你所想，行你所愿';
      header.prepend(brand);
    }
    for (const m of watched?.messages.values() ?? []) {
      if (m.kind !== 'openmuse.comparison' || !m.data?.options?.length) continue;
      const row = document.querySelector('[data-row-key^="'+CSS.escape(m.id)+'@"]');
      const block = row?.querySelector('.sand-message-block');
      if (!block || block.querySelector('.z-compare')) continue;
      block.append(comparison(m,insertDraft));
    }
  }
  window.zivoraDesktop = {sync};
})();
