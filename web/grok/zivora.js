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
      if (c?.isConnected) ZivoraMotion.bind(c,c.dataset.pose,target,c.asset,ZivoraSpec.palette[c.asset.id],false,lastPet.style);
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
    if (next?.face) {
      lastPet=next;sendLook();
      if(requested!==null && (!requested||requested===window.zivoraAgentId) && document.querySelector('.sand-chat-header__avatar')) {
        requested=null;history.replaceState(null,'',location.pathname);requestAnimationFrame(()=>edit());
      }
    }
    const { face, speciesId } = lastPet;
    const species = ZivoraSpec.all.find(a=>a.id===speciesId);
    const asset = species || ZivoraSpec.mini;
    pet = mountPet(pet, document.querySelector('.sand-chat-header__avatar'), face, asset);
    drawerPet = mountPet(drawerPet, document.querySelector('.sand-info-pane .sand-grok-bot-mark.sand-agent-avatar'), face, asset);
    if(drawerPet) {
      const host=drawerPet.parentElement;
      if(!host.querySelector('.z-pencil')){
        const button=el('span','✎','z-pencil');
        button.title='装扮伙伴';button.setAttribute('aria-label',button.title);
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
    if (!dialog) {
      if(creation){creation=null;sendLook()}
      return;
    }
    if(dialog.querySelector('.z-ocean-picker')) return;
    const name=dialog.querySelector('input[aria-label="Bot 名称"]');
    if(!name) return;
    name.parentElement.classList.add('z-create');
    name.after(picker({...ZivoraSpec.defaultLook('mini'),speed:1,energy:1,follow:true,expression:'plain'},look=>{creation=look;sendLook()}));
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
  const prefix='zivora.ocean.v2.';
  let preview, creation, socket, sent, requested=new URLSearchParams(location.search).get('appearance');
  function styleFor(botId,id,fallback) {
    if(preview?.botId===botId) return preview.look;
    function read(key) {
      try {return JSON.parse(localStorage.getItem(key))} catch {return null}
    }
    const saved=read(prefix+botId);
    if(saved) return saved;
    const old=read('zivora.style.'+id)||{};
    const look={...ZivoraSpec.defaultLook(old.pet||fallback),speed:old.speed||1,energy:old.energy||1,expression:old.expression||'plain',follow:true};
    if(old.color) {
      look.body_color=old.color;
      look.eye_color=autoEye(old.color);
    }
    return look;
  }
  const autoEye=color=>OpenBot.toHex(OpenBot.autoEyeColor(OpenBot.parseHex(color)));
  function save(botId,look) {localStorage.setItem(prefix+botId,JSON.stringify(look))}
  const refresh=()=>document.dispatchEvent(new Event('zivora-pet'));
  window.addEventListener('storage',e=>{if(e.key?.startsWith(prefix)) refresh()});

  function sendLook() {
    if(document.hidden||!lastPet.style||socket?.readyState!==1) return;
    const msg=JSON.stringify({chat:window.zivoraAgentId,look:creation||preview?.look||lastPet.style,preview:!!(creation||preview)});
    if(msg!==sent) {socket.send(msg);sent=msg}
  }
  function connect() {
    if(document.hidden||socket||!['127.0.0.1','localhost'].includes(location.hostname)) return;
    socket=new WebSocket('ws://127.0.0.1:19863');
    socket.onopen=()=>{sent=null;sendLook()};
    socket.onclose=()=>{socket=null;setTimeout(connect,8000)};
  }
  document.addEventListener('visibilitychange',connect);
  window.addEventListener('focus',()=>{connect();sent=null;sendLook()});
  connect();

  function button(label,fn) {
    const b=el('button',label); b.type='button';b.onclick=fn;return b;
  }
  function picker(initial,change) {
    const root=el('section','','z-ocean-picker'), look=root.look={...initial};
    const top=el('div','','z-preview'),stage=el('canvas'),info=el('div'),title=el('strong');
    const grid=el('div','','z-school'),controls=el('div','','z-controls');
    let pose='idle', gaze=null;
    const colors=new Map();
    function draw() {
      const a=ZivoraSpec.all.find(x=>x.id===look.avatar_id);
      ZivoraMotion.bind(stage,pose,gaze,a,look.body_color,false,look);
    }
    function update() {
      if(look.auto_eyes) look.eye_color=autoEye(look.body_color);
      title.textContent=ZivoraSpec.all.find(a=>a.id===look.avatar_id).name;
      for(const b of grid.children) {
        b.setAttribute('aria-pressed',b.value===look.avatar_id);
        b.show(!b.matches(':hover'));
      }
      for(const [key,row] of colors) {
        for(const b of row.querySelectorAll('button')) b.setAttribute('aria-pressed',b.value===look[key].toLowerCase());
        for(const input of row.querySelectorAll('input')) input.value=look[key];
      }
      auto.checked=look.auto_eyes;
      draw();change?.(look);
    }
    function select(label,items,value,fn) {
      const s=el('select');s.setAttribute('aria-label',label);
      for(const [k,v] of Object.entries(items)) s.add(new Option(v,k));
      s.value=value;s.onchange=()=>{fn(s.value);draw()};return s;
    }
    function check(label,key) {
      const l=el('label',label),c=el('input');c.type='checkbox';c.checked=look[key];
      c.onchange=()=>{look[key]=c.checked;update()};l.prepend(c);controls.append(l);return c;
    }
    const auto=check('自动眼色','auto_eyes');
    check('视线跟随','follow');
    controls.append(button('恢复默认配色',()=>{Object.assign(look,ZivoraSpec.defaultLook(look.avatar_id));update()}));
    const states=el('div','','z-poses');
    for(const [k,v] of Object.entries(ZivoraSpec.labels)) {
      const b=button(v,()=>{pose=k;for(const item of states.children)item.setAttribute('aria-pressed',item===b);draw()});
      b.setAttribute('aria-pressed',k===pose);states.append(b);
    }
    const settings=el('div','','z-settings');
    settings.append(title,select('神态',{plain:'自然',smile:'微笑',wink:'眨眼'},look.expression,v=>{look.expression=v;update()}),
      select('节奏',{'0.7':'沉静',1:'自在','1.25':'活泼'},look.speed,v=>{look.speed=look.energy=Number(v);update()}));
    info.append(settings,states);top.append(stage,info);root.append(top,grid);
    root.onpointermove=e=>{
      const r=stage.getBoundingClientRect();
      gaze={x:Math.tanh((e.clientX-r.left-r.width/2)/80),y:Math.tanh((e.clientY-r.top-r.height/2)/80)};draw();
    };
    root.onpointerleave=()=>{gaze=null;draw()};
    const looks=new Map();
    for(const a of ZivoraSpec.all) {
      const b=button('',()=>{
        looks.set(look.avatar_id,{...look});
        const saved=looks.get(a.id);
        const colors=saved||ZivoraSpec.defaultLook(a.id);
        for(const key of ['avatar_id','body_color','eye_color','auto_eyes']) look[key]=colors[key];
        update();
      });
      b.value=a.id;b.title=a.name;b.setAttribute('aria-label',a.name);
      const c=el('canvas');b.append(c);grid.append(b);
      const show=b.show=quiet=>ZivoraMotion.bind(c,'idle',null,a,ZivoraSpec.palette[a.id],quiet,a.id===look.avatar_id?look:looks.get(a.id));
      b.onpointerenter=()=>show(false);b.onpointerleave=()=>show(true);show(true);
    }
    for(const [key,label] of [['body_color','身体'],['eye_color','眼睛']]) {
      const row=el('div','','z-colors');row.append(el('span',label));colors.set(key,row);
      function apply(value) {look[key]=value;if(key==='eye_color')look.auto_eyes=false;update()}
      for(const {value,name} of [{value:'#131522',name:'墨黑'},...OpenBot.PALETTE]) {
        const b=button('',()=>apply(value));b.value=value;b.title=name;b.setAttribute('aria-label',label+' '+name);
        b.style.backgroundColor=value;row.append(b);
      }
      const native=el('input'),hex=el('input');
      native.type='color';native.setAttribute('aria-label','自定义'+label+'颜色');native.oninput=()=>apply(native.value);
      hex.type='text';hex.maxLength=7;hex.setAttribute('aria-label',label+' HEX');
      hex.oninput=()=>{if(/^#?[a-f0-9]{6}$/i.test(hex.value))apply('#'+hex.value.replace('#',''))};
      hex.onblur=()=>hex.value=look[key];
      hex.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();hex.blur()}};
      row.append(native,hex);root.append(row);
    }
    root.append(controls);update();return root;
  }
  function edit({botId,style}=lastPet) {
    if(!botId||document.querySelector('.z-character')) return;
    const dialog=el('dialog','','z-character'),footer=el('footer');
    dialog.setAttribute('aria-label','伙伴外观');
    const body=picker(style,look=>{preview={botId,look};refresh()});
    footer.append(button('取消',()=>dialog.close()),button('保存',()=>{save(botId,body.look);dialog.close()}));
    dialog.append(el('h2','伙伴外观'),body,footer);
    dialog.onclose=()=>{preview=null;dialog.remove();refresh()};
    document.body.append(dialog);dialog.showModal();
  }
  document.addEventListener('click',e=>{
    if(e.target.closest('.sand-info-pane [aria-label="编辑 Bot 头像"],.sand-info-pane .z-pencil')) {
      e.preventDefault();e.stopPropagation();edit();
    }
  },true);
  document.addEventListener('contextmenu',e=>{
    if(e.target.closest('.sand-chat-header__identity,.sand-chat-header__avatar')){
      e.preventDefault();e.stopPropagation();edit();
    }
  },true);
  window.zivoraDesktop={sync,edit,styleFor,save,creationLook:()=>document.querySelector('.sand-create-bot-dialog .z-ocean-picker')?.look};
})();
