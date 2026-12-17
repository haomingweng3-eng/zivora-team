import { unifiedBridge as device } from './bridge'

export type Block={start:number;end:number;label:string;id?:number}
const minute=60000
const pad=(n:number)=>String(n).padStart(2,'0')
const hm=(t:number)=>pad(new Date(t).getHours())+':'+pad(new Date(t).getMinutes())
const day=(d:Date)=>(d.getMonth()+1)+'月'+d.getDate()+'日 周'+'日一二三四五六'[d.getDay()]
export function stamp(b: Block) {
  const start=new Date(b.start),end=new Date(b.end)
  const until=start.toDateString()===end.toDateString()?'':day(end)+' '
  return day(start)+' '+hm(b.start)+'–'+until+hm(b.end)
}

export function clockContext() {
  const now=new Date()
  const days=Array.from({length:8},(_,i)=>{
    const d=new Date(now)
    d.setDate(now.getDate()+i)
    return (['今天','明天','后天'][i]||'')+day(d)
  })
  return now.getFullYear()+'年 '+days.join('，')+'，当前时间 '+hm(+now)
}

// Search a half-open interval. Occupancy on either side cannot extend the user's window.
export async function inspectRange(a:Record<string,string>, local:Block[]) {
  const start=+new Date(a.start),end=+new Date(a.end)
  if(!Number.isFinite(start)||!Number.isFinite(end)||end<=start||end-start>31*86400000)
    throw Error('请明确日期和开始、结束时间，单次可查询 31 天。')
  const minutes=Number(a.minutes||0)
  if(!Number.isInteger(minutes)||minutes<0)throw Error('所需分钟数应为非负整数。')
  const data=await device.calendarBusy({from:String(start),until:String(end)})
  const blocks:Block[]=[...data.blocks,...local.filter(b=>!b.id||!data.granted)]
  const conflicts=blocks.filter(b=>b.start<end&&b.end>start).sort((a,b)=>a.start-b.start)
  const free:Block[]=[]
  let cursor=Math.max(start,Math.ceil(Date.now()/minute)*minute)
  for(const b of [...conflicts,{start:end,end}]) {
    const finish=Math.floor(b.start/minute)*minute
    if(finish>cursor)free.push({start:cursor,end:finish,label:'空档'})
    cursor=Math.max(cursor,Math.ceil(b.end/minute)*minute)
  }
  const length=minutes*minute
  const candidates=free.filter(b=>b.end-b.start>=length)
  const result=minutes?[
    '所需连续时长 '+minutes+' 分钟。'+(candidates.length?'以下是范围内可用的选择。':'范围内没有可行时间。请先征得用户同意再更改范围或时长。'),
    ...candidates.map(b=>'最早 '+stamp({...b,end:b.start+length})+
      (b.end-b.start>length?'，最晚 '+stamp({...b,start:b.end-length}):''))
  ]:[]
  const range={start,end,label:a.title||''}
  const info=[(data.granted?'系统日历与本机日程':'仅本机记录，未获系统日历读取权限，无法核实所有冲突')+' · '+stamp(range),
    ...result,...conflicts.map(b=>'占用 '+stamp(b)),
    ...free.map(b=>'空档 '+stamp(b)+'，'+(b.end-b.start)/minute+' 分钟')].join('\n')
  const titles=conflicts.map(b=>stamp(b)+' '+b.label).join('\n')
  return {range,conflicts,info,titles,granted:data.granted}
}
