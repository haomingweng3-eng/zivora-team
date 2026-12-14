import './chart.umd.min.js';
const colors=['#80bafe','#f4aa78','#64c9b2','#c0a1ff','#e889a9'];
const reduce=matchMedia('(prefers-reduced-motion: reduce)');

export function plot(host,data,onSelect) {
  const controls=document.createElement('div'),area=document.createElement('div'),canvas=document.createElement('canvas');
  controls.className='z-modes';area.className='z-plot';
  canvas.role='img';canvas.setAttribute('aria-label',data.title);
  area.append(canvas);
  host.querySelector('header').append(controls);
  host.querySelector('header').after(area);
  const table=host.querySelector('.z-matrix');
  let graph;
  const units=[...new Set(data.series.map(s=>s.unit))];
  const unit=document.createElement('select');
  unit.ariaLabel='指标单位';
  for(const name of units) unit.add(new Option(name||'数值',name));
  if(units.length>1)controls.append(unit);
  const modes=[['bar','柱状'],['line','折线'],['table','表格']];
  const buttons=modes.map(([id,name])=>{
    const b=document.createElement('button');b.textContent=name;
    b.onclick=()=>display(id);
    controls.append(b);return b;
  });
  function display(mode) {
    graph?.destroy();
    buttons.forEach((b,i)=>b.setAttribute('aria-pressed',modes[i][0]===mode));
    unit.hidden=mode==='table';
    area.hidden=mode==='table';table.hidden=!area.hidden;
    const filter=host.querySelector('header>button');
    if(filter)filter.style.display=area.hidden?'':'none';
    if(area.hidden)return;
    unit.onchange=()=>display(mode);
    const ink=getComputedStyle(host).getPropertyValue('color');
    const series=data.series.filter(s=>s.unit===unit.value);
    graph=new Chart(canvas,{type:mode,data:{labels:data.labels,datasets:series.map((s,i)=>({
      label:s.name,data:s.values,borderRadius:5,maxBarThickness:38,categoryPercentage:.7,
      backgroundColor:colors[i%colors.length],borderColor:colors[i%colors.length],borderWidth:mode==='line'?2:0,pointRadius:4
    }))},options:{responsive:true,maintainAspectRatio:false,color:ink,
      animation:reduce.matches?false:{duration:360,easing:'easeOutQuart'},
      interaction:{mode:'index',intersect:false},
      onClick:(e,items)=>{if(items.length)onSelect(items[0].index)},
      plugins:{legend:{position:'bottom',labels:{usePointStyle:true,pointStyle:'circle',boxHeight:7,padding:16}},
        tooltip:{backgroundColor:'#161616f5',borderColor:'#ffffff22',borderWidth:1,cornerRadius:12,padding:14,boxWidth:8,boxHeight:8,usePointStyle:true,bodySpacing:7,bodyFont:{size:13},titleMarginBottom:10,callbacks:{label:c=>c.dataset.label+'  '+c.formattedValue+unit.value}}},
      scales:{x:{grid:{display:false},border:{display:false},ticks:{color:ink}},
        y:{beginAtZero:true,border:{display:false},grid:{color:'rgba(140,140,140,.22)'},ticks:{color:ink,maxTicksLimit:6,callback:v=>v+unit.value}}}
    }});
  }
  display('bar');
  const observer=new MutationObserver(()=>{if(!host.isConnected){graph?.destroy();observer.disconnect()}});
  observer.observe(document.body,{childList:true,subtree:true});
}
