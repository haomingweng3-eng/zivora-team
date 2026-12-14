import ICAL from './ical.min.js';

const pad = v=>String(v).padStart(2,'0');
const clock = m=>pad(Math.floor(m/60))+':'+pad(m%60);
const drafts = new Map();

export async function mount(block,file,request,insertDraft) {
  const response = await request('/api/uploads/'+encodeURIComponent(file.id));
  if (!response.ok) return;
  const cal = new ICAL.Component(ICAL.parse(await response.text()));
  const events = cal.getAllSubcomponents('vevent');
  if (events.length!==1 || cal.hasProperty('method')) return;
  const event = new ICAL.Event(events[0]);
  if (event.isRecurring() || event.startDate.isDate || !event.uid?.startsWith('orca-') ||
      [event.startDate,event.endDate].some(d=>d.zone!==ICAL.Timezone.utcTimezone)) return;
  const start = event.startDate.toJSDate(), end = event.endDate.toJSDate();
  const local = d=>new Date(d-d.getTimezoneOffset()*60000).toISOString().slice(0,16);
  const original = {day:local(start).slice(0,10),at:start.getHours()*60+start.getMinutes(),mins:(end-start)/60000};
  if(original.mins<1 || original.at+original.mins>1440 || original.mins%1 || start.getSeconds()) return;
  const draft=drafts.get(file.id) || {...original};
  const card=document.createElement('section');
  card.className='z-event';
  card.innerHTML=`<header><div class="date-leaf"><small></small><b></b></div>
    <div><strong></strong><div class="place"></div></div><button type="button">还原</button></header>
    <div class="dates"><input aria-label="日期" type="date"><input type="time" aria-label="开始时间"><span>→</span><input type="time" aria-label="结束时间"></div>
    <div class="track"><input aria-label="拖动改期，保留时长" type="range" min="0" step="1"></div>
    <div class="hours"><span>0 时</span><span>6</span><span>12</span><span>18</span><span>24 时</span></div>
    <output aria-live="polite"></output>
    <footer><a></a><button>继续修改</button><button>下载日历</button></footer>`;
  const source=card.querySelector('a');
  source.textContent='原文件';
  source.title=file.name;
  source.tabIndex=0;
  source.setAttribute('role','button');
  source.onkeydown=e=>{if(e.key==='Enter')source.click()};
  const [day,from,to,slider]=card.querySelectorAll('input');
  const [reset,edit,save]=card.querySelectorAll('button');
  const output=card.querySelector('output');
  card.querySelector('strong').textContent=event.summary;
  const zone=new Intl.DateTimeFormat('zh-CN',{timeZoneName:'long'}).formatToParts(start).find(x=>x.type==='timeZoneName').value;
  const pretty=day=>new Date(day+'T12:00').toLocaleDateString('zh-CN',{month:'long',day:'numeric',weekday:'short'});
  const date=m=>new Date(draft.day+'T'+clock(m===1440?0:m)+':00');
  function paint() {
    day.value=draft.day;from.value=clock(draft.at);to.value=clock((draft.at+draft.mins)%1440);
    slider.max=1440-draft.mins;slider.value=draft.at;
    slider.setAttribute('aria-valuetext',from.value+' – '+to.value);
    slider.style.setProperty('--length',draft.mins/14.4+'%');
    reset.hidden=Object.keys(original).every(k=>original[k]===draft[k]);
    card.querySelector('.date-leaf small').textContent=Number(draft.day.slice(5,7))+' 月';
    card.querySelector('.date-leaf b').textContent=Number(draft.day.slice(-2));
    card.querySelector('.place').textContent=[pretty(draft.day).slice(-2),event.location,draft.mins+' 分钟',zone].filter(Boolean).join(' · ');
    card.classList.toggle('modified',!reset.hidden);
    output.textContent=reset.hidden?'':'未提交的修改　原定 '+pretty(original.day)+' '+clock(original.at)+'–'+clock(original.at+original.mins);
    save.textContent=reset.hidden?'下载日历':'下载修改版';
    drafts.set(file.id,draft);
  }
  slider.oninput=()=>{draft.at=Math.min(+slider.max,Math.round(+slider.value/15)*15);paint()};
  slider.onkeydown=e=>{
    if(!['ArrowLeft','ArrowRight'].includes(e.key)) return;
    e.preventDefault();draft.at=Math.min(+slider.max,Math.max(0,draft.at+(e.key==='ArrowLeft'?-15:15)));paint();
  };
  day.onchange=()=>{if(day.value) draft.day=day.value;paint()};
  from.onchange=to.onchange=e=>{
    const a=from.valueAsNumber/60000,b=to.valueAsNumber/60000;
    const length=e.target===from?draft.mins:(b===0?1440:b)-a;
    if(length>0 && a+length<=1440){draft.at=a;draft.mins=length;paint()}
    else {paint();output.textContent='请选同一天内的有效时段'}
  };
  reset.onclick=()=>{Object.assign(draft,original);paint()};
  edit.onclick=()=>insertDraft('把「'+event.summary+'」'+(reset.hidden?'改成':'改到 '+pretty(draft.day)+' '+from.value+'–'+to.value+'，其他安排不变。请再给我一份日历文件。'));
  const utc=d=>ICAL.Time.fromJSDate(d,true);
  const sequence=event.sequence || 0;
  save.onclick=()=>{
    const first=date(draft.at),last=date(draft.at+draft.mins);
    if(draft.at+draft.mins===1440) last.setDate(last.getDate()+1);
    if(local(first)!==draft.day+'T'+from.value || last-first!==draft.mins*60000) {
      output.textContent='时区切换，请重选时间';return;
    }
    event.startDate=utc(first);event.endDate=utc(last);
    event.sequence=sequence+Number(!reset.hidden);
    events[0].updatePropertyWithValue('dtstamp',utc(new Date()));
    const link=document.createElement('a');
    link.href=URL.createObjectURL(new Blob([cal.toString()+'\r\n'],{type:'text/calendar'}));
    link.download=event.summary+'.ics';link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),30000);
  };
  paint();
  if (block.isConnected && block.dataset.calendar===file.id) {
    block.append(card);
    source.onclick=async()=>{
      const result=await request('/api/uploads/'+encodeURIComponent(file.id));
      if(!result.ok){output.textContent='原文件暂时无法下载';return}
      const a=document.createElement('a');
      a.href=URL.createObjectURL(await result.blob());a.download=file.name;a.click();
      setTimeout(()=>URL.revokeObjectURL(a.href),30000);
    };
  }
}
