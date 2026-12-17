// Display data only. A card never grants permission to follow links or execute actions.
export type ResultCard={title:string;detail:string;value:string}
type Worker={id:string;agent:string;activity:string;name?:string;progress?:string}
export function progressText(work:{progress?:string;workers?:Worker[]}){
  const phases=work.workers?.map(w=>{
    if(w.activity==='summarizing')return '正在汇总伙伴的结果'
    if(w.agent==='cloud_computer')return w.activity==='reconnecting'?'正在重新连接工作电脑':'工作电脑正在处理'
    if(w.progress)return w.progress
    const who=w.name||'伙伴'
    if(w.activity==='settled')return who+'已回报'
    if(w.activity==='queued')return '正在联系'+who
    return who+'正在处理'
  })||[]
  const labels=[...new Set(phases)]
  if(labels.length)return labels.slice(0,2).join(' · ')+(labels.length>2?' 等 '+labels.length+' 项':'')
  return work.progress||'正在处理'
}

const text=(v:unknown)=>typeof v==='string'||typeof v==='number'?String(v).trim().slice(0,150):''
function obj(v:unknown):Record<string,unknown>{
  return v&&typeof v==='object'&&!Array.isArray(v)?v as Record<string,unknown>:{}
}
export function resultCards(raw:unknown):ResultCard[]{
  const cards:ResultCard[]=[]
  if(!Array.isArray(raw))return cards
  for(const entry of raw){
    const card=obj(obj(entry).card)
    if(card.kind==='weather'){
      const weather=obj(card.weather),temp=text(obj(weather.current).temperatureC)
      if(temp)cards.push({title:text(weather.locationLabel)||'当前天气',detail:text(weather.dateDay),value:temp+' °C'})
    }
    const products=card.kind==='shopping'
    const rows=products?obj(card.shopping).items:card.kind==='places'?card.places:null
    if(!Array.isArray(rows))continue
    for(const item of rows.slice(0,8)){
      const row=obj(item),title=text(products?row.title:row.name)
      if(!title)continue
      const price=text(row.price)
      cards.push({title,detail:text(products?row.merchant:row.address),
        value:products?(price?[text(row.currency),price].filter(Boolean).join(' '):''):text(row.note)})
    }
  }
  return cards.slice(0,8)
}
