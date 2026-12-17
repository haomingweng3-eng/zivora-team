import { useEffect, useState } from 'react'
import { ArrowLeft, Check, ChevronRight, FileText, Monitor } from 'lucide-react'
import { unifiedBridge as device } from '../services/bridge'
import { kinds, type Artifact, type MemoryKind, type Note, type Partner } from '../services/desk'

type Folder={id:string;name:string}
type Chat={id:string;title:string;updated_at:number}
type Index={enabled:boolean;assistants:Folder[];chats:Chat[]
  entries:{key:string;value:string;category:string;revision:number;updated_at:string}[]}
type Message={id:string;role:string;text:string}
type Selected={key:string;title:string;source:string;kind:MemoryKind;at?:string;revision?:number}
type Suggestion={text:string;quote:string;kind:MemoryKind;topic:string;checked?:boolean}
const small='text-[13px] leading-5 text-black/55'
const btn='inline-flex min-h-10 items-center justify-center gap-1 rounded-full bg-black/[.05] px-3 py-2 text-[13px] font-medium disabled:opacity-40'
const main=btn+' bg-[#006861]! text-white'
const field='w-full rounded-xl bg-black/[.04] p-2.5 text-[15px] leading-6 outline-none focus:ring-1 focus:ring-teal-700/40'
const row='flex w-full items-center gap-3 border-t border-black/5 py-3 text-left disabled:opacity-50'
export function KindInput({value,change}:{value:MemoryKind;change:(k:MemoryKind)=>void}){
  return <div className="flex flex-wrap gap-1.5">{(Object.keys(kinds) as MemoryKind[]).map(k=>
    <button key={k} aria-pressed={value===k} onClick={()=>change(k)} className={value===k?main:btn}>{kinds[k]}</button>)}</div>
}

export function MemoryPicker({p,done,clip}:{p:Partner;done:()=>void;clip?:string}){
  const [index,setIndex]=useState<Index>()
  const [bot,setBot]=useState<Folder>()
  const [conversation,setChat]=useState<{chat:Chat;messages:Message[];artifacts:Artifact[]}>()
  const [selected,setSelected]=useState<Selected|undefined>(()=>clip?{key:'clip:'+crypto.randomUUID(),title:'我选中的资料',source:clip,kind:'fact'}:undefined)
  const [selection,setSelection]=useState(clip||'')
  const [proposals,setProposals]=useState<Suggestion[]>([])
  const [error,setError]=useState('')
  const [pending,setPending]=useState('')
  const [who]=useState(()=>JSON.stringify([p.info.host,p.info.account]))
  const linkOk=()=>!p.data.localOnly&&p.info.connected&&JSON.stringify([p.info.host,p.info.account])===who
  async function act(label:string,fn:()=>Promise<void>){
    if(pending)return
    setPending(label);setError('')
    try{if(!linkOk())throw Error('请连接原来的 Zivora 账号。');await fn()}
    catch(e){setError(e instanceof Error?e.message:String(e))}finally{setPending('')}
  }
  function openFolder(b?:Folder){
    return act('读取电脑目录',async()=>{
      const items=await device.zivora<Index>({op:'sources',...(b?{bot:b.id}:{})})
      setBot(b);setIndex(items)
    })
  }
  useEffect(()=>{if(!clip)void openFolder()},[])
  useEffect(()=>{document.querySelector('[data-memory-picker]')?.parentElement?.scrollTo(0,0)},
    [bot,conversation,selected,proposals.length])
  function open(item:Selected){setSelected(item);setSelection(item.source);setProposals([]);setError('')}
  function back(){
    setError('')
    if(proposals.length)setProposals([])
    else if(selected&&!clip)setSelected(undefined)
    else if(conversation)setChat(undefined)
    else if(bot)void openFolder()
    else done()
  }
  function read(c:Chat){
    void act('打开所选对话',async()=>{
      const h=await device.zivora<{messages:Message[];artifacts:Artifact[]}>({op:'history',chat:c.id})
      setChat({chat:c,messages:h.messages.filter(m=>m.text.trim()).reverse(),artifacts:h.artifacts})
    })
  }
  function documentOf(f:Artifact){
    void act('读取这份文件',async()=>{
      let body=''
      if(f.kind==='page'){
        const r=await device.zivora<{page:{sections:{heading:string;body?:string;items?:string[]}[]}}>({op:'page',id:f.id})
        body=r.page.sections.map(s=>[s.heading,s.body,...s.items||[]].filter(Boolean).join('\n')).join('\n\n')
      }else body=(await device.zivora<{text:string}>({op:'document',id:f.id})).text
      if(!body)throw Error('这份文件没有可直接读取的文字。')
      open({key:'file:'+f.id,title:f.name,source:body,kind:'fact',revision:f.revision})
    })
  }
  function propose(){
    void act('请 Zivora 对照原文提炼',async()=>{
      const {items}=await device.zivora<{items:Suggestion[]}>({op:'suggest',text:selection})
      const withSource=items.filter(s=>s.quote&&selection.includes(s.quote)&&selected!.source.includes(s.quote))
      if(!withSource.length)throw Error('没有找到带原句依据的长期记忆。可以选择原文保存。')
      setProposals(withSource)
    })
  }
  function revise(i:number,changes:Partial<Suggestion>){setProposals(proposals.map((s,j)=>j===i?{...s,...changes}:s))}
  const prior=(s:Suggestion)=>p.data.notes.find(n=>n.origin?.key===who+':'+selected?.key&&
    (n.origin.quote===s.quote||selected?.key.startsWith('record:')&&proposals.length===1&&!!selected?.revision))
  const kept=proposals.filter(s=>s.checked&&s.text.trim())
  function save(){
    if(!selected||!kept.length)return
    void act('保存并从手机回读',async()=>{
      const notes:Note[]=kept.map(s=>({id:prior(s)?.id||crypto.randomUUID(),source:s.text.trim(),
        kind:s.kind,topic:s.topic.trim(),origin:{key:who+':'+selected.key,title:selected.title,quote:s.quote,
          revision:selected.revision,at:selected.at}}))
      if(new Set(notes.map(n=>n.id)).size<notes.length)throw Error('多项修改指向同一条旧记录，请选择其中一项。')
      await p.importRecords(notes)
      done()
    })
  }
  const usable=!!selection.trim()&&selection.length<=5000&&!!selected?.source.includes(selection)
  return <div data-memory-picker="" className="space-y-3">
    <button className={btn} disabled={!!pending} onClick={back}><ArrowLeft size={14}/> {proposals.length?'重新选择原文':selected||conversation||bot?'上一级':'个人记忆'}</button>
    {error&&<p role="alert" className="break-words text-sm text-amber-800">{error}</p>}
    {pending&&<p className="text-sm text-teal-800">{pending}…</p>}
    {selected?<><div className="break-words font-medium">{selected.title}</div>
      {proposals.length?<><p className={small}>核对原句和适用范围。只保存你勾选的内容及其依据，不会改写电脑资料。</p>
        {proposals.map((s,i)=>{
          const old=prior(s)
          return <div key={i} className="space-y-2.5 border-t border-black/10 py-2">
            <label className="flex min-h-10 items-center gap-2 text-sm font-medium"><input type="checkbox" className="size-5 accent-teal-800" checked={!!s.checked} onChange={()=>revise(i,{checked:!s.checked})}/>{old?'替换手机上的旧版本':'保留这条记录'}</label>
            {old&&<p className={small}>手机旧版 · {old.source}</p>}
            <KindInput value={s.kind} change={kind=>revise(i,{kind})}/>
            <textarea className={field} aria-label="记忆内容" rows={3} value={s.text} onChange={e=>revise(i,{text:e.target.value})}/>
            <input className={field} aria-label="适用范围" maxLength={60} placeholder="适用的项目或范围（可选）" value={s.topic} onChange={e=>revise(i,{topic:e.target.value})}/>
            <p className={small+' whitespace-pre-wrap break-words'}>原句 · {s.quote}</p>
          </div>
        })}
        <div className="sticky bottom-0 bg-white py-2"><button className={main+' w-full'} disabled={!!pending||!kept.length} onClick={save}><Check size={15}/>确认存到手机 · {kept.length} 条</button></div>
      </>:<>
        <p className={small}>选一段连续原文，删除前后无关部分即可。最多 5000 字。</p>
        <textarea className={field} aria-label="选中的原文" rows={Math.min(12,Math.max(4,Math.ceil(selection.length/22)))}
          value={selection} onChange={e=>setSelection(e.target.value)}/>
        {!usable&&<button className="text-sm text-teal-800" onClick={()=>setSelection(selected.source)}>恢复原文 · 请只保留原文中连续的一段</button>}
        <div className="flex flex-wrap gap-2">
          <button className={btn} disabled={!!pending||!usable} onClick={()=>setProposals([{text:selection.trim(),kind:selected.kind,topic:'',quote:selection.trim(),checked:true}])}>保留原文</button>
          <button className={main} disabled={!!pending||!usable} onClick={propose}>发给 Zivora 提炼</button>
        </div>
        <p className={small}>保留原文只在手机处理。提炼会把上面这段文字交给 Zivora 配置的模型，按接口计费。结果经你确认后才会存入手机。</p>
      </>}
    </>:conversation?<><p className="font-medium">{conversation.chat.title}</p>
      <p className={small}>选择单条消息或可读交付物。助手回复需要你核实。</p>
      {conversation.artifacts.filter(f=>f.kind==='page'||f.mime.startsWith('text/')||f.mime==='application/json').map(f=>
        <button className={row} key={f.id} disabled={!!pending} onClick={()=>documentOf(f)}><FileText size={16}/>{f.name}</button>)}
      {conversation.messages.map(m=><button key={m.id} className={row} disabled={!!pending} onClick={()=>open({
        key:'chat:'+conversation.chat.id+':'+m.id,title:conversation.chat.title+' · '+(m.role==='user'?'我的原文':'助手回复'),source:m.text,kind:'fact'})}>
        <span><span className={small}>{m.role==='user'?'我':'助手'}</span><span className="line-clamp-3 break-words">{m.text}</span></span></button>)}
      {!conversation.messages.length&&!conversation.artifacts.length&&<p className={small}>还没有可读的对话内容。</p>}
    </>:index?<><p className={small}>只在你选中时打开对话或文件。没有选中的内容不会写入手机记忆。</p>
      <p className="font-medium">{bot?.name||'我的 Zivora'} · {index.entries.length} 条记录</p>
      {!index.enabled&&<p className={small}>此账号的长期记忆已关闭。</p>}
      {index.entries.map(e=><button key={e.key} className={row} disabled={!!pending} onClick={()=>open({
        key:'record:'+JSON.stringify([bot?.id||'',e.key]),title:[bot?.name||'Zivora',e.key].join(' · '),
        source:e.key+' · '+e.value,at:e.updated_at,revision:e.revision,kind:e.category==='工作记录'?'experience':e.category==='偏好'?'preference':'fact'})}>
        <span className="min-w-0"><span className={small}>{e.category} · {e.key}</span><span className="line-clamp-2 break-words">{e.value}</span></span>
      </button>)}
      {index.chats.length>0&&<p className="font-medium">最近的个人对话与文件</p>}
      {index.chats.map(c=><button key={c.id} disabled={!!pending} className={row} onClick={()=>read(c)}>
        <span className="min-w-0 flex-1 truncate">{c.title}</span><ChevronRight size={15}/></button>)}
      {index.assistants.length>0&&<p className="font-medium">按伙伴查看工作记录</p>}
      {index.assistants.map(b=><button className={row} disabled={!!pending} key={b.id} onClick={()=>openFolder(b)}><Monitor size={16}/>{b.name}</button>)}
      {!index.entries.length&&!index.chats.length&&<p className={small}>这里还没有可带回的记录。你也可以从手机分享文字或通知。</p>}
    </>:null}
  </div>
}

