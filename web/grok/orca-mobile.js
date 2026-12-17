// Older Android System WebView still ships on supported devices.
URL.canParse ??= (value, base) => { try { new URL(value, base); return true } catch { return false } };
URL.parse ??= (value, base) => { try { return new URL(value, base) } catch { return null } };
Promise.withResolvers ??= function() {
  let resolve, reject;
  const promise=new this((yes,no)=>{resolve=yes; reject=no});
  return {promise,resolve,reject};
};
// Add mobile shortcuts to the native conversation header and sidebar.
(() => {
  const viewport = matchMedia('(max-width:640px), (orientation:landscape) and (pointer:coarse) and (max-height:500px)');
  const icons = {
    handset: '<rect x="6" y="2" width="12" height="20" rx="3"/><path d="M10 18h4"/>',
    menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
    library: '<path d="M4 7h16v13H4zM8 4h8m-7 9h6"/>',
    computer: '<rect x="3.5" y="4.5" width="17" height="12" rx="2"/><path d="M8 21h8m-4-4v4"/>',
  };
  let mountedHeader, shortcuts;
  const root = document.documentElement;
  const handset = sessionStorage.getItem('zivora.handset');
  // Older shells draw behind Android system bars. New shells consume the insets natively.
  if (handset && !sessionStorage.getItem('zivora.nativeInsets') && innerHeight >= screen.height - 1)
    root.setAttribute('data-legacy-edge', '');
  const fullHeight = new Map();
  function keyboardLayout() {
    const height = Math.max(fullHeight.get(innerWidth) || 0, innerHeight, screen.height);
    fullHeight.set(innerWidth, height);
    root.toggleAttribute('data-compact-input', !!handset && innerHeight < height * .72);
  }
  keyboardLayout();
  window.addEventListener('resize', keyboardLayout);
  let controls = [];
  let backdrop;
  let menu;
  let pendingTab;

  function iconButton(name, label, click) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'orca-phone-control orca-phone-' + name;
    button.setAttribute('aria-label', label);
    button.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + icons[name] + '</svg>';
    button.addEventListener('click', click);
    return button;
  }

  function drawer(open) {
    document.documentElement.toggleAttribute('data-orca-drawer', open);
    if (backdrop) backdrop.hidden = !open;
    menu?.setAttribute('aria-expanded', String(open));
  }

  function chooseTab() {
    if (!pendingTab) return;
    const tab = [...document.querySelectorAll('button[role="tab"]')].find(button =>
      button.textContent.trim() === pendingTab && button.checkVisibility());
    if (tab) {
      pendingTab = null;
      tab.click();
    }
  }

  // Group details have no computer tab. Reuse the screen component with the
  // group's own session and require an explicit tap before accepting input.
  function groupComputer(agentId) {
    const panel = document.createElement('dialog');
    panel.className = 'z-room-computer';
    panel.setAttribute('aria-label','群聊工作电脑');
    const bar = document.createElement('header');
    const close = document.createElement('button');
    close.textContent = '返回';
    close.onclick = () => panel.close();
    const title = document.createElement('strong');
    title.textContent = '工作电脑';
    const toggle = document.createElement('button');
    toggle.textContent = '操作';
    toggle.disabled = true;
    const zoom = document.createElement('button');
    zoom.textContent = '放大';
    zoom.disabled = true;
    bar.append(close, title, zoom, toggle);
    const screen = document.createElement('webview');
    zoom.onclick = () => {
      const pane = screen.querySelector('.z-frame-pan');
      if (!pane) return;
      const enlarged = pane.classList.toggle('zoomed');
      zoom.textContent = enlarged ? '适应' : '放大';
      zoom.setAttribute('aria-pressed', String(enlarged));
      pane.scrollLeft = (pane.scrollWidth - pane.clientWidth) / 2;
      pane.scrollTop = (pane.scrollHeight - pane.clientHeight) / 2;
    };
    screen.setAttribute('src',location.origin + '/orca-screen?sandInteractive=1&agent=' + encodeURIComponent(agentId));
    screen.addEventListener('ipc-message', event => {
      if (event.channel !== 'sand:vnc-session') return;
      const {phase, clean} = JSON.parse(event.args[0]);
      if (phase === 'rfb_disconnect' && clean) return panel.close();
      if (phase === 'rfb_disconnect') {
        toggle.textContent = '重连';
        toggle.disabled = false;
      }
      if (phase === 'rfb_connect') {
        zoom.disabled = false;
        toggle.textContent = screen.dataset.orcaScreenMode === 'control' ? '仅查看' : '操作';
        toggle.disabled = false;
      }
    });
    toggle.onclick = () => {
      if (typeof screen.send !== 'function') return;
      toggle.disabled = true;
      const control = screen.dataset.orcaScreenMode === 'watch';
      screen.send('sand:vnc-accepts-input', control);
    };
    const leave = () => panel.close();
    document.addEventListener('orca-bot-selected', leave);
    panel.onclose = () => {
      document.removeEventListener('orca-bot-selected', leave);
      panel.remove();
    };
    panel.append(bar,screen);
    document.body.append(panel);
    panel.showModal();
  }

  function openTab(name) {
    drawer(false);
    const renderer = window.orcaRenderer;
    const chat = renderer?.activeChat?.();
    if (name === '电脑' && chat?.is_group && chat.id === renderer.pointAgent()) {
      pendingTab = null;
      return groupComputer(chat.id);
    }
    pendingTab = name;
    const identity = document.querySelector('[data-chat-identity-pill]');
    if (identity?.getAttribute('aria-expanded') !== 'true') identity?.click();
    chooseTab();
  }

  function remove() {
    drawer(false);
    controls.forEach(button => button.remove());
    controls = [];
    shortcuts?.remove();
    root.removeAttribute('data-phone-nav');
    backdrop?.remove();
    backdrop = menu = mountedHeader = pendingTab = null;
  }

  function mount() {
    if (!viewport.matches) {
      if (mountedHeader) remove();
      return;
    }
    const header = document.querySelector('[data-chat-identity-pill]')?.closest('header');
    if (!header && mountedHeader) remove();
    if (header && header !== mountedHeader) {
      remove();
      mountedHeader = header;
      menu = iconButton('menu', '打开对话列表', () =>
        drawer(!document.documentElement.hasAttribute('data-orca-drawer')));
      menu.setAttribute('aria-expanded', 'false');
      const sidebar = document.querySelector('[data-shell-region="sidebar"]');
      if (sidebar) {
        sidebar.id ||= 'orca-phone-sidebar';
        menu.setAttribute('aria-controls', sidebar.id);
      }
      controls = [
        menu, iconButton('library', '打开资料库', () => {location.href='./library.html'}),
        iconButton('computer', '打开工作电脑', () => openTab('电脑')),
      ];
      if (sessionStorage.getItem('zivora.handset')) {
        controls.push(iconButton('handset','手机权限与操作',()=>{location.href='zivora-phone://permissions?chat='+encodeURIComponent(window.orcaRenderer.pendingPhoneChat())}));
      }
      shortcuts = document.createElement('nav');
      shortcuts.className = 'orca-reach';
      shortcuts.setAttribute('aria-label', '快捷操作');
      controls.forEach((button, i) => {
        const label = document.createElement('span');
        label.textContent = ['对话','文件','电脑','手机'][i];
        button.append(label);
        shortcuts.append(button);
      });
      root.setAttribute('data-phone-nav','');
      document.body.append(shortcuts);
      backdrop = document.createElement('button');
      backdrop.type = 'button';
      backdrop.className = 'orca-phone-backdrop';
      backdrop.setAttribute('aria-label', '收起对话列表');
      backdrop.hidden = true;
      backdrop.addEventListener('click', () => drawer(false));
      document.getElementById('root').append(backdrop);
    }
    const sidebar=document.querySelector('[data-shell-region="sidebar"]');
    const account=sidebar?.querySelector('[data-sidebar-account], .sand-agents-sidebar__footer');
    if(account && !sidebar.querySelector('.orca-phone-links')){
      const links=document.createElement('nav');
      links.className='orca-phone-links';
      for(const kind of ['模板','日程','记忆','任务','文件']){
        const button=document.createElement('button');
        button.textContent=kind;
        button.onclick=()=>{drawer(false);if(kind==='模板')location.href='./templates.html';else if(kind==='文件')location.href='./library.html';else openRecords(kind)};
        links.append(button);
      }
      if (sessionStorage.getItem('zivora.handset')) {
        const phone = document.createElement('button');
        phone.textContent = '手机';
        phone.setAttribute('aria-label', '手机权限与操作');
        phone.onclick = () => { drawer(false); document.querySelector('.orca-phone-handset')?.click(); };
        links.append(phone);
      }
      account.before(links);
    }
    chooseTab();
  }

  window.addEventListener('zivora-open-week',()=>openRecords('日程'));
  window.addEventListener('zivora-open-memory',event=>openRecords('记忆',event.detail.botId));
  function openRecords(kind,bot=window.orcaRenderer.activeBot()){
    const api=window.orcaRenderer.request;
    const dialog=document.createElement('dialog');
    dialog.className='orca-records';
    const el=(parent,tag,text='')=>{
      const item=document.createElement(tag);
      item.textContent=text; parent.append(item); return item;
    };
    const head=el(dialog,'header');
    el(head,'strong',kind==='日程'?'本周日程':kind==='记忆'?'个人与伙伴记忆':'任务进展');
    el(head,'button','关闭').onclick=()=>dialog.close();
    const status=el(dialog,'small','正在读取…'), content=el(dialog,'section');
    document.body.append(dialog);
    dialog.showModal();
    let editing=false, busy=false, reminderFeedback='', watchEntry=null;
    const path='/api/memory'+(bot?'?bot_id='+encodeURIComponent(bot):'');
    async function learn(){
      watchEntry=null;
      editing=true;
      content.replaceChildren();
      status.textContent='选择不同对话里你说过的话。本次手动分析只使用勾选内容。';
      const back=el(content,'button','返回');
      back.onclick=()=>{editing=false;read()};
      try{
        const {items}=await api('/api/memory/choices');
        if(!editing||!dialog.open)return;
        const selected=new Map();
        const submit=el(content,'button','比较我的选择');
        submit.disabled=true;
        for(const item of items){
          const row=el(content,'label');
          const box=el(row,'input');box.type='checkbox';
          const body=el(row,'span');
          el(body,'small',item.title);
          el(body,'span',item.text);
          box.onchange=()=>{
            if(box.checked)selected.set(item.id,item.chat);else selected.delete(item.id);
            submit.disabled=new Set(selected.values()).size<2;
          };
        }
        submit.onclick=async()=>{
          submit.disabled=true;back.disabled=true;
          status.textContent='正在比对你选的原话…';
          try{
            const result=await api('/api/memory/choices','POST',{ids:[...selected.keys()]});
            content.replaceChildren(back);
            status.textContent=result.items.length?'核对来源，点选建议后可以改写再保存。':'没有找到足够一致的选择，未写入记忆。';
            for(const choice of result.items){
              const row=el(content,'button',choice.key+' · '+choice.value);
              for(const ref of choice.sources)el(row,'small',ref.title+' · '+ref.text);
              row.onclick=()=>form(null,choice);
            }
          }catch{status.textContent='未完成分析，未写入记忆。请稍后再试。'}
          finally{back.disabled=false;submit.disabled=false}
        };
      }catch{status.textContent='暂时无法读取候选内容'}
    }
    function form(entry,choice){
      watchEntry=null;
      status.textContent=choice?'仅在确认后写入个人记忆。':'';
      editing=true;
      content.replaceChildren();
      const title=el(content,'input'),value=el(content,'textarea');
      title.placeholder='记忆名称';title.maxLength=100;title.value=entry?.name||choice?.key||'';title.disabled=!!entry;
      value.placeholder='希望伙伴记住什么？';value.rows=5;value.maxLength=1000;
      value.value=entry?.observations.join('\n')||choice?.value||'';
      if(kind==='日程' && entry?.entityType==='个人安排'){
        const pick=document.createElement('input');
        pick.type='datetime-local';
        pick.setAttribute('aria-label','新时间');
        value.before(pick);
        const original=value.value;
        el(content,'small','原记录：'+original);
        let prefix='';
        pick.onchange=()=>{
          if(!pick.value)return;
          const note=value.value===original?'':value.value.startsWith(prefix)?value.value.slice(prefix.length):value.value;
          prefix=pick.value.replace('T',' ')+' ';
          value.value=prefix+note;
          value.focus();
          value.setSelectionRange(value.value.length,value.value.length);
        };
        value.placeholder='新时间、地点和备注';
      }
      if(entry?.repeatedChoice && entry.scope==='me'){
        const source=el(content,'details');
        source.className='z-choice-source';
        el(source,'summary','为什么会这样记？');
        const body=el(source,'div');
        source.ontoggle=async()=>{
          if(!source.open || body.childNodes.length)return;
          body.textContent='正在查找原话…';
          try{
            const query=new URLSearchParams({name:entry.name,revision:String(entry.revision)});
            const {items,similar}=await api('/api/memory/evidence?'+query);
            body.replaceChildren();
            if(similar)el(body,'small','这两条原话很相似，可能是同一个任务。可以更正或忘记这条偏好。');
            for(const item of items){
              const row=el(body,'button');
              el(row,'small',item.title+' · 查看对话');
              el(row,'span',item.text);
              row.onclick=async()=>{
                if(value.value!==entry.observations.join('\n')){
                  status.textContent='你有改动还没保存，保存后再打开对话。';return;
                }
                if(await window.orcaRenderer.openTaskChat(item.chat))dialog.close();
                else status.textContent='暂时打不开这段对话。';
              };
            }
            if(items.length<2)el(body,'small','部分原话已无法查看。');
            el(body,'small','更正或忘记后，这些原话不会再用来自动学习偏好。');
          }catch{body.textContent='暂时无法核对，请返回后重新打开。'}
        };
      }
      const save=el(content,'button','保存到账号');
      save.onclick=async()=>{
        if(!title.value.trim()||!value.value.trim())return;
        save.disabled=true;
        try{
          if(entry){
            const saved=await api('/api/memory/entities/'+encodeURIComponent(entry.name)+(entry.botId?'?bot_id='+encodeURIComponent(entry.botId):''),'PATCH',{revision:entry.revision,observations:[value.value]});
            reminderFeedback=(saved.reminder_updates||[]).map(([,message,at])=>at?'提醒时间 · '+at:message).join(' · ');
          }else await api('/api/memory/entities','POST',{key:title.value,value:value.value});
          editing=false;read();
        }catch(e){
          save.disabled=false;
          if(String(e).includes('409') && watchEntry)await watchEntry();
          else status.textContent='保存未完成，请核对内容和连接。';
        }
      };
      if(entry && entry.source!=='system'){
        if(entry.scope==='bot' && Number.isInteger(entry.personalRevision)){
          save.textContent='仅保存给当前伙伴';
          const promote=el(content,'button','设为个人偏好');
          promote.onclick=async()=>{
            if(value.value!==entry.observations.join('\n')){
              status.textContent='请先保存修改，再选择适用范围。';
              return;
            }
            promote.disabled=true;
            try{
              const data=await api(path);
              if(!value.isConnected)return;
              const local=data.entities.find(e=>e.scope==='bot'&&e.name===entry.name);
              if(local?.revision!==entry.revision || !Number.isInteger(local.personalRevision)){
                status.textContent='记录已变化，请返回重新核对。';
                return;
              }
              if(value.value!==entry.observations.join('\n'))return;
              const prior=data.entities.find(e=>e.scope==='me'&&e.revision===local.personalRevision);
              watchEntry=null;
              content.replaceChildren();
              el(content,'strong',entry.name);
              if(prior)el(content,'p','原个人偏好 · '+prior.observations.join('\n'));
              el(content,'p','新个人偏好 · '+entry.observations.join('\n'));
              el(content,'small','当前伙伴以后跟随个人偏好。其他伙伴单独设置的偏好仍然保留。');
              const confirm=el(content,'button',prior?'替换个人偏好':'确认设为个人偏好');
              const back=el(content,'button','返回');
              back.onclick=()=>form(local);
              confirm.onclick=async()=>{
                confirm.disabled=back.disabled=true;
                try{
                  await api('/api/memory/promote','POST',{bot_id:local.botId,key:local.name,
                    revision:local.revision,personal_revision:local.personalRevision});
                  reminderFeedback='已设为个人偏好';
                  editing=false;read();
                }catch{
                  status.textContent='未确认保存结果，请返回核对最新偏好。';
                  back.disabled=false;
                  back.onclick=()=>{editing=false;read()};
                }
              };
            }catch{status.textContent='暂时无法核对个人偏好。'}
            finally{promote.disabled=false}
          };
        }
        const forget=el(content,'button','忘记这条记忆');
        const conflict=el(content,'div');
        conflict.className='z-memory-conflict';
        value.after(conflict);
        let checking=false, shown=null;
        watchEntry=async()=>{
          if(checking || !value.isConnected || document.hidden)return;
          checking=true;
          try{
            const data=await api(path);
            if(!dialog.open || !value.isConnected || !editing || (save.disabled && shown===null))return;
            const current=data.entities.find(it=>it.scope===entry.scope && it.name===entry.name);
            if(current?.revision===entry.revision || shown===(current?.revision??-1))return;
            shown=current?.revision??-1;
            const draft=value.value;
            if(current && draft===entry.observations.join('\n') && current.source!=='system'){
              form(current);
              status.textContent='已同步另一端的修改。';
              return;
            }
            save.disabled=forget.disabled=true;
            content.querySelector('.z-choice-source')?.remove();
            conflict.replaceChildren();
            if(!current || current.source==='system'){
              if(draft===entry.observations.join('\n'))value.value='';
              el(conflict,'p','这条记忆已删除或不再可编辑。');
              return;
            }
            el(conflict,'strong','另一端刚刚更新了这条记忆');
            el(conflict,'p',current.observations.join('\n'));
            el(conflict,'button','使用新版').onclick=()=>form(current);
            el(conflict,'button','保留我的修改，继续编辑').onclick=()=>{
              const local=value.value;
              form(current);
              content.querySelector('textarea').value=local;
              status.textContent='已保留你的草稿，核对后再保存。';
            };
          }catch{if(value.isConnected)status.textContent='暂时无法同步，已保留你的输入。'}
          finally{checking=false}
        };
        forget.onclick=async()=>{
          if(forget.textContent!=='确认忘记'){forget.textContent='确认忘记';return}
          try{
            const params=new URLSearchParams({revision:String(entry.revision)});
            if(entry.botId)params.set('bot_id',entry.botId);
            await api('/api/memory/entities/'+encodeURIComponent(entry.name)+'?'+params,'DELETE');
            editing=false;read();
          }catch{status.textContent='记录已更新或无法删除，请返回核对。'}
        };
      }
      el(content,'button','返回').onclick=()=>{editing=false;read()};
    }
    async function read(){
      if(editing||busy||document.hidden)return;
      busy=true;
      try{
        const memory=kind==='记忆';
        const data=await api(kind==='日程'?'/api/memory/week':memory?path:'/api/activity');
        if(editing||!dialog.open)return;
        const frag=document.createDocumentFragment();
        status.textContent=reminderFeedback;
        if(!memory && handset && typeof window.zivoraReminders==='boolean'){
          const alerts=el(frag,'button',window.zivoraReminders?'手机提醒设置':'开启手机提醒');
          if(!window.zivoraReminders)el(alerts,'small','目前提醒只会出现在对话里');
          alerts.onclick=()=>{location.href='zivora-phone://reminder-settings'};
        }
        if(kind==='日程'){
          for(const plan of data.waiting_plans||[]){
            const line=el(frag,'article');
            line.className='z-week-day z-week-waiting';
            el(line,'div','待定');
            const body=el(line,'div');
            el(body,'strong',plan.title);
            el(body,'small','提醒已暂停，确定时间后自动恢复');
            const change=el(body,'button','更新时间');
            change.onclick=async()=>{
              editing=true;
              change.disabled=true;
              try{
                const entry=(await api('/api/memory')).entities.find(e=>e.scope==='me'&&e.name===plan.key);
                if(!dialog.open)return;
                if(entry?.revision===plan.revision){
                  form(entry);
                  status.textContent='选择新时间后，请在下方补上地点和备注。';
                }else{editing=false;read()}
              }catch{editing=false;change.disabled=false;status.textContent='暂时无法读取安排，请重试。'}
            };
          }
          const rows=data.events.map(e=>({day:e.start.slice(0,10),time:e.start.slice(11,16),title:e.title,source:'Zivora 日历',note:e.location}));
          for(const plan of data.personal_plans){
            const day=data.days.find(d=>plan.detail.includes(d));
            const time=plan.detail.match(/(?:^|[^0-9])((?:[01]?[0-9]|2[0-3]):[0-5][0-9])/)?.[1]?.padStart(5,'0')||'';
            const existing=rows.find(r=>r.day===day&&r.title===plan.title&&r.time===time);
            if(existing){existing.plan=plan;continue}
            rows.push({plan,day,time,title:plan.title,source:'对话记录',note:plan.detail.replace(day,'').replace(/[（(]?(?:星期|周)[一二三四五六日天][）)]?/,'').trim(),detail:plan.detail});
          }
          rows.sort((a,b)=>a.time.localeCompare(b.time));
          data.days.forEach((day,i)=>{
            const line=el(frag,'article');
            line.className='z-week-day';
            if(day===data.today)line.dataset.today='1';
            const date=el(line,'div',day===data.today?'今天':'周'+'一二三四五六日'[i]);
            el(date,'small',day.slice(5).replace('-','/'));
            const body=el(line,'div');
            const items=rows.filter(r=>r.day===day);
            for(const clash of data.overlaps||[]){
              if(clash.at.slice(0,10)!==day)continue;
              const warning=el(body,'small',clash.at.slice(11,16)+' 时间重叠 · '+clash.titles.join(' 和 '));
              warning.className='z-week-overlap';
            }
            if(!items.length)el(body,'small','暂无记录');
            for(const item of items){
              el(body,'strong',item.title);
              el(body,'span',item.source==='对话记录'?item.note:[item.time,item.note].filter(Boolean).join(' · '));
              el(body,'small',item.source);
              const plan=item.plan;
              if(plan?.start_at>Date.now()/1000){
                const labels=[[86400,'前一天'],[3600,'提前1小时'],[1800,'提前30分钟'],[900,'提前15分钟']];
                const pending=labels.filter(([lead])=>plan.start_at-lead>Date.now()/1000 && !plan.leads?.includes(lead));
                const set=(plan.leads||[]).map(lead=>labels.find(([n])=>n===lead)?.[1] ||
                  (lead===0?'准时':lead%60===0?'提前'+lead/60+'分钟':'提前'+lead+'秒'));
                if(set.length)el(body,'small',set.join('、')+'提醒 · 改期自动调整');
                if(pending.length){
                  const pick=el(body,'button','提醒我');
                  pick.className='z-week-add';
                  pick.onclick=()=>{
                    if(editing)return;
                    editing=true;
                    const choices=el(body,'div');
                    pick.after(choices);pick.hidden=true;
                    for(const [lead,label] of pending){
                      const option=el(choices,'button',label);
                      option.className='z-week-add';
                      option.onclick=async()=>{
                        choices.querySelectorAll('button').forEach(b=>b.disabled=true);
                        try{
                          await api('/api/schedules/plan','POST',{chat_id:window.orcaRenderer.pointAgent(),key:plan.key,revision:plan.revision,lead});
                          reminderFeedback='';
                        }catch(e){
                          reminderFeedback=String(e).includes('409')?'安排有变化，请核对最新时间。':'没能确认提醒，请查看任务进展。';
                        }finally{editing=false;status.textContent=reminderFeedback;read()}
                      };
                    }
                    el(choices,'button','收起').onclick=()=>{editing=false;read()};
                  };
                }
              }
              if(item.detail && plan?.start_at>Date.now()/1000 && item.time){
                const add=el(body,'button','加到手机日历');
                add.className='z-week-add';
                add.onclick=()=>{
                  dialog.close();
                  const alerts=(plan.leads||[]).map(sec=>sec===0?'准时':'提前'+sec/60+'分钟');
                  window.orcaRenderer.insertDraft('把「'+item.title+'」加到手机日历。安排是'+plan.detail+
                    (alerts.length?'提醒沿用'+alerts.join('、')+'，不要重复创建。':'不要额外加提醒。'));
                };
              }
            }
          });
          status.textContent=reminderFeedback||(rows.length?'时间有变化，直接在对话里告诉我。':'把通知截图发给我，或者直接说说这周的安排。');
          reminderFeedback='';
        }else if(memory){
          if(data.enabled)el(frag,'button','＋ 添加个人记忆').onclick=()=>form();
          else status.textContent='此账号未启用记忆';
          if(data.enabled){
            const auto=el(frag,'button',data.auto?'暂停自动学习':'开启自动学习');
            auto.onclick=async()=>{
              auto.disabled=true;
              try{await api('/api/memory/auto','PATCH',{enabled:!data.auto});read()}
              catch{auto.disabled=false;status.textContent='未能更新，请检查连接。'}
            };
            el(frag,'small',data.auto?'当前模型会结合最近的私人对话，整理安排、决定和重复偏好。可点开记录更正或忘记。':'已暂停自动学习，现有记忆仍可使用。');
            el(frag,'button','手动整理偏好').onclick=learn;
          }
          for(const entry of data.entities){
            const row=el(frag,'button');
            el(row,'small',(entry.scope==='me'?'个人':'当前伙伴')+' · '+entry.name+' · '+(entry.repeatedChoice?'根据两次选择整理':({auto:'自动整理',manual:'手动确认',explicit:'明确交代',system:'只读'}[entry.source]||'已有记忆')));
            el(row,'span',entry.observations.join('\n'));
            if(entry.source!=='system')row.onclick=()=>form(entry);
          }
        }else{
          for(const [title,items] of [['等你确认',data.needs_you],['正在处理',data.running],['待接续',data.resumable??[]],['定时任务',data.scheduled],['历史记录',data.recent.slice(0,25)]]){
            if(!items.length)continue;
            el(frag,'h4',title);
            for(const item of items){
              let label=item.chat_title||item.name||'查看对话';
              if(items===data.scheduled){
                const when=item.next_run && new Date(item.next_run*1000);
                if(item.paused)label='已暂停 · '+label;
                else if(item.waiting_for_time)label='等新时间 · '+label;
                else if(when && Number.isFinite(when.getTime())){
                  const at=when.toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
                  label=at+' · '+label;
                }
              }
              const row=el(frag,'button',label);
              if(item.partners?.length){
                row.dataset.turn=item.turn_id;
                const states={queued:'等待处理',running:'处理中',settled:'正在回传',cancelled:'已停止',delivery_failed:'回传失败'};
                const outcomes={completed:'已交回',partial:'部分完成',failed:'未完成',blocked:'遇到阻碍'};
                const lines=[];
                const latest=item.partners[0].revision_count;
                const earlier=item.partners.filter(p=>p.revision && p.revision<latest);
                for(const p of item.partners){
                  if(earlier.includes(p) && ['delivered','cancelled'].includes(p.state))continue;
                  const version=!p.revision?'版本待核对 · ':p.revision<latest?'先前要求 · ':'';
                  lines.push(version+p.name+' · '+(p.state==='delivered'
                    ?outcomes[p.outcome]||'已反馈':states[p.state]||'待核对'));
                }
                if(earlier.length){
                  if(!item.partners.some(p=>p.revision===latest))lines.unshift('修改后的要求暂无新分工');
                  const previous=earlier.filter(p=>p.state==='delivered').length;
                  if(previous)lines.push('修改前的反馈 · '+previous+' 份');
                }
                if(item.summarizing)lines.unshift('正在汇总');
                el(row,'small',lines.join('\n')).className='z-task-partners';
              }
              const summary=item.summary||item.prompt||item.request?.data?.question;
              if(summary||!item.partners?.length)el(row,'small',summary||'继续查看');
              row.onclick=async()=>{
                try{
                  const id=item.chat_id||item.session_id;
                  if(id && await window.orcaRenderer.openTaskChat(id)){dialog.close();return}
                }catch{}
                status.textContent='暂时打不开这条对话，请稍后重试。';
              };
            }
          }
          if(!frag.childNodes.length)status.textContent='还没有任务记录';
        }
        content.replaceChildren(frag);
      }catch{status.textContent='暂时连不上电脑，正在重试'}
      finally{busy=false}
    }
    read();
    const timer=setInterval(()=>editing?watchEntry?.():read(),5000);
    dialog.onclose=()=>{
      clearInterval(timer);dialog.remove();
      if(kind==='日程') window.dispatchEvent(new Event('zivora-week-changed'));
    };
  }

  document.addEventListener('click', event => {
    if (viewport.matches && event.target.closest?.('[data-shell-region="sidebar"] button[aria-label]')) drawer(false);
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && viewport.matches) drawer(false);
  });
  let mountFrame;
  new MutationObserver(() => {
    if (!viewport.matches || mountFrame) return;
    if (!pendingTab && mountedHeader?.isConnected && menu?.isConnected &&
        document.querySelector('.orca-phone-links')) return;
    mountFrame = requestAnimationFrame(() => { mountFrame = 0; mount(); });
  }).observe(document.documentElement, { subtree: true, childList: true });
  viewport.addEventListener('change', mount);
})();
