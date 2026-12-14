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
    heads.append(el('th','指标'));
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
      status.textContent = state.selected.size ? '已选 ' + state.selected.size + ' 项 · '+[...state.selected].map(i=>options[i].name).join('、') : '选择一项继续追问';
    }
    filter.hidden = !body.querySelector('[data-same=true]') || !body.querySelector('[data-same=false]');
    filter.onclick = () => { state.diff = !state.diff; render(); };
    action.onclick = () => insertDraft('关于「' + title + '」，我想进一步了解' +
      [...state.selected].map(i => '「' + options[i].name + '」').join('和') + '，');
    header.append(el('strong',title),filter);
    footer.append(status,action);
    scroll.append(table);
    card.append(header,scroll,footer);
    // Only compare like units. Keep qualitative and mixed cells in the table.
    const series=criteria.flatMap((name,i)=>{
      const cells=options.map(o=>String(o.values[i]).trim().match(/^([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*([%人次件元份台公里千克小时分钟天米个万亿度℃]*|[a-zA-Z]{1,4})$/));
      if(cells.some(c=>!c || c[2]!==cells[0][2]))return [];
      return [{name,unit:cells[0][2],values:cells.map(c=>Number(c[1].replaceAll(',','')))}];
    });
    if(series.length && options.length>1 && options.length<=20) {
      import('./viz/plot.js').then(({plot})=>{
        if(card.isConnected)plot(card,{title,series,labels:options.map(o=>o.name)},i=>buttons[i].click());
      }).catch(()=>{});
    }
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
      if (c?.isConnected) ZivoraMotion.bind(c,c.dataset.pose,target,c.asset,ZivoraSpec.palette[c.asset.id],false,styleFor(window.zivoraAgentId));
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
    if(drawerPet) {
      const host=drawerPet.parentElement;
      if(!host.querySelector('.z-pencil')){
        const button=el('button','✎','z-pencil');
        button.title='装扮伙伴';button.setAttribute('aria-label',button.title);
        button.onclick=e=>{e.stopPropagation();edit(window.zivoraAgentId,drawerPet.asset)};
        host.append(button);
      }
    }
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
  function syncCreateDialog() {
    const dialog = document.querySelector('.sand-create-bot-dialog');
    if (!dialog || dialog.querySelector('.z-ocean-picker')) return;
    const shapeGroup = dialog.querySelector('[aria-label="角色形状"]');
    const colorGroup = dialog.querySelector('[aria-label="角色颜色"]');
    const name = dialog.querySelector('input[aria-label="Bot 名称"]');
    if (!shapeGroup || !colorGroup || !name) return;
    shapeGroup.classList.add('z-native-choice');
    colorGroup.classList.add('z-native-choice');
    const picker = el('section','','z-ocean-picker');
    const intro = el('div','','z-ocean-picker__intro');
    intro.append(el('strong','选择你的海洋伙伴'),el('span','同一套角色会出现在聊天头像、资料页和桌宠中'));
    const grid = el('div','','z-ocean-picker__grid');
    const family = [ZivoraSpec.mini,...ZivoraSpec.family];
    family.forEach((asset,index)=>{
      const button = el('button','','z-ocean-choice');
      button.type='button'; button.value=asset.id; button.setAttribute('aria-label',asset.name);
      const canvas=el('canvas'); canvas.width=96; canvas.height=96;
      const label=el('span',asset.name);
      button.append(canvas,label); grid.append(button);
      ZivoraMotion.bind(canvas,'idle',null,asset,ZivoraSpec.palette[asset.id]||ZivoraSpec.palette.body,true);
      button.onclick=()=>{
        for(const item of grid.children)item.setAttribute('aria-pressed',item===button);
        shapeGroup.querySelectorAll('button')[index % shapeGroup.querySelectorAll('button').length]?.click();
        colorGroup.querySelectorAll('button')[index % colorGroup.querySelectorAll('button').length]?.click();
        const preview=dialog.querySelector('.sand-grok-bot-mark');
        const previewCanvas=preview?.querySelector('.z-create-pet') || el('canvas','','z-create-pet');
        if(preview && !previewCanvas.parentNode) preview.append(previewCanvas);
        if(previewCanvas) ZivoraMotion.bind(previewCanvas,'idle',null,asset,ZivoraSpec.palette[asset.id]||ZivoraSpec.palette.body,false);
      };
    });
    picker.append(intro,grid);
    name.after(picker);
    grid.firstElementChild?.click();
  }
  new MutationObserver(schedulePetSync).observe(document.documentElement, { childList: true, subtree: true });
  new MutationObserver(syncCreateDialog).observe(document.documentElement, { childList: true, subtree: true });
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => syncPet());
  else syncPet();

  function sync(watched, insertDraft, avatar) {
    syncInsets();
    if (avatar?.face) syncPet(avatar);
    const title=document.querySelector('.sand-chat-header__identity');
    if (title && avatar?.face) {
      const label=ZivoraSpec.labels[avatar.face]||'';
      if(title.dataset.activity!==label)title.dataset.activity=label;
    }
    const log=document.querySelector('.sand-virtual-transcript__inner');
    if (log && watched?.chatId && log.dataset.conversation!==watched.chatId) {
      log.dataset.conversation=watched.chatId;
      if(!matchMedia('(prefers-reduced-motion: reduce)').matches)
        log.animate([{opacity:.3,translate:'0 6px'},{opacity:1,translate:'0 0'}],{duration:220,easing:'ease-out'});
    }
    if(!avatar?.face) schedulePetSync();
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
  function styleFor(id) {
    try { return JSON.parse(localStorage.getItem('zivora.style.'+id)) || {}; } catch { return {}; }
  }
  function edit(id,asset) {
    const draft={pet:asset.id,...styleFor(id)};
    const dialog=el('dialog','','z-character');
    dialog.setAttribute('aria-label','伙伴外观');
    const stage=el('canvas');
    const rail=el('div','','z-species');
    const family=[ZivoraSpec.mini,...ZivoraSpec.family];
    let pose='idle';
    function show() {
      const a=family.find(x=>x.id===draft.pet);
      ZivoraMotion.bind(stage,pose,null,a,ZivoraSpec.palette[a.id],false,draft);
      for(const b of rail.children) b.setAttribute('aria-pressed',b.value===draft.pet);
    }
    dialog.append(stage,rail);
    document.body.append(dialog);
    for (const a of family) {
      const b=el('button'), c=el('canvas');
      b.value=a.id;b.title=a.name;b.setAttribute('aria-label',a.name);
      b.append(c);rail.append(b);
      b.onclick=()=>{draft.pet=a.id;delete draft.color;show();};
      ZivoraMotion.bind(c,'idle',null,a,ZivoraSpec.palette[a.id],true);
    }
    function options(label,values,selected,change) {
      const row=el('div',label);
      const group=el('div');
      row.append(group);dialog.append(row);
      for(const [name,v] of values) {
        const b=el('button',name);
        b.setAttribute('aria-pressed',selected===v);
        b.onclick=()=>{
          for (const btn of group.children) btn.setAttribute('aria-pressed',btn===b);
          change(v);show();
        };
        group.append(b);
      }
      return group;
    }
    const colors=options('配色',[['原色',undefined],['深海','#304962'],['珊瑚','#ed896d'],['晴空','#67b6db'],['琥珀','#ffb543']],draft.color,v=>draft.color=v);
    for (const [i,b] of [...colors.children].entries()) if(i) {
      b.title=b.textContent;b.setAttribute('aria-label',b.title);b.textContent='';
      b.style.setProperty('--ink',['','#304962','#ed896d','#67b6db','#ffb543'][i]);
    }
    rail.addEventListener('click',e=>{if(e.target.closest("button")) colors.firstChild.click()});
    options('神态',[['自然','plain'],['微笑','smile'],['眨眼','wink']],draft.expression||'plain',v=>draft.expression=v);
    options('性格',[['沉静',.7],['自在',1],['活泼',1.25]],draft.speed||1,v=>draft.speed=draft.energy=v);
    options('试动作',Object.entries(ZivoraSpec.labels).filter(([k])=>k!=='sleep').map(([k,v])=>[v,k]),pose,v=>pose=v);
    const footer=el('footer'),cancel=el('button','取消'),save=el('button','保存');
    footer.append(cancel,save);dialog.append(footer);
    cancel.onclick=()=>dialog.close();
    save.onclick=()=>{
      localStorage.setItem('zivora.style.'+id,JSON.stringify(draft));
      dialog.close();document.dispatchEvent(new Event('zivora-pet'));
    };
    dialog.onclose=()=>dialog.remove();
    dialog.showModal();show();
  }
  window.zivoraDesktop = {sync,styleFor};
})();
