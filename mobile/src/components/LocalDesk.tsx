import { useEffect, useReducer, useRef, useState } from 'react'
import { Menu, ArrowUp, BookOpen, Check, ChevronDown, ChevronRight, Copy, FileText, History, ImagePlus,
  Monitor, NotebookPen, Plus, RotateCw, Settings2, Smartphone, Square, SquarePen, X } from 'lucide-react'
import { unifiedBridge as device, type ActionRecord, type Inbound, type NoticeRules } from '../services/bridge'
import { Partner, canLearn, describeLog, labels, noteScope, type Artifact, type Consent, type Link, type MemoryKind, type Note, type Thread } from '../services/desk'
import { KindInput, MemoryPicker } from './MemoryPicker'
import { ChatMarkdown } from './ChatMarkdown'
import { cloudClient } from '../services/cloudClient'
import { progress, sameDesktop, type DesktopPartner, type DesktopTask } from '../services/taskCoordinator'

type Creature={id:string}
function Ocean({id='',mode='idle',size}:{id?:string;mode?:string;size:number}){
  const ref=useRef<HTMLCanvasElement>(null)
  useEffect(()=>{
    const {ZivoraSpec:spec,ZivoraMotion:motion}=window as unknown as {
      ZivoraSpec:{all:Creature[],palette:Record<string,string>},
      ZivoraMotion:{bind:(canvas:HTMLCanvasElement,state:string,target:null,asset:Creature,color:string,quiet:boolean)=>void}
    }
    if(!ref.current||!spec||!motion)return
    // Same stable partner selection as the desktop seaSpecies function.
    const hash=[...id].reduce((h,c)=>(Math.imul(h,31)+c.charCodeAt(0))>>>0,0)
    const asset=spec.all[id.startsWith('bot_guide_')?0:hash%16]
    motion.bind(ref.current,mode,null,asset,spec.palette[asset.id],size<50&&mode==='idle')
  },[id,mode,size])
  return <canvas aria-hidden="true" ref={ref} className="shrink-0" style={{width:size,height:size}}/>
}

const field='w-full resize-none rounded-2xl bg-black/[.045] p-3 text-[15px] leading-6 outline-none focus:ring-1 focus:ring-teal-700/40'
const action='inline-flex min-h-9 items-center justify-center gap-1.5 rounded-full bg-black/[.05] px-3 py-2 text-[13px] font-medium leading-5 active:opacity-65 disabled:opacity-40'
const primary=action+' bg-[#006861]! text-white'
const minor='text-[12px] leading-5 text-black/55'
const row='flex min-h-12 w-full items-center gap-3 py-2.5 text-left active:opacity-60'
const brief=(s:string,n=48)=>s.length>n?s.slice(0,n)+'…':s
const recentTime=(ms:number)=>{
  const d=new Date(ms)
  return d.toDateString()===new Date().toDateString()?d.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'}):d.toLocaleDateString('zh-CN',{month:'short',day:'numeric'})
}
const when=(d:number|string)=>new Date(d).toLocaleString('zh-CN',{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'})
const state:Record<string,string>={succeeded:'已完成',success:'已完成',done:'已完成',failed:'失败',cancelled:'已取消',needs_permission:'缺少权限',unconfirmed:'未核实',unknown:'未核实',answered:'已答复'}
const titles={notices:'重要消息提醒',menu:'添加资料或查看记录',settings:'连接与隐私',history:'对话',notes:'个人记忆',log:'手机操作记录',note:'记在手机上',source:'核对资料',reader:'查看内容',matches:'手机找到的相关记录',import:'从 Zivora 带回记忆',extract:'从资料中提炼'}
type Panel=keyof typeof titles
type Gate=Consent&{finish:(s?:string)=>void}
const statusText=(r:ActionRecord)=>r.by==='l2'&&r.state==='done'&&!r.checked?'执行器报告完成，待核实':state[r.state]||r.state

// Keep the original order without replacing free edits or reintroducing omitted sentences.
function togglePiece(g:Gate,i:number){
  const parts=g.pieces!,part=parts[i]
  if(g.text.includes(part))return g.text.replace(part,'').trim()
  const previous=parts.slice(0,i).reverse().find(p=>g.text.includes(p))
  const next=parts.slice(i+1).find(p=>g.text.includes(p))
  const at=previous?g.text.indexOf(previous)+previous.length:next?g.text.indexOf(next):0
  return [g.text.slice(0,at).trim(),part,g.text.slice(at).trim()].filter(Boolean).join('\n')
}

export function LocalDesk({initial,incoming,close,cloudBot,openCloud}:{
  initial:string;incoming?:Inbound['files'];close:()=>void;cloudBot?:string;openCloud:(id:string,bot:string)=>void
}){
  const [,redraw]=useReducer(x=>x+1,0)
  const [gate,setGate]=useState<Gate>()
  const [p]=useState(()=>new Partner(redraw,c=>new Promise(resolve=>setGate({...c,finish:resolve}))))
  p.cloudBot=cloudBot
  const [panel,setPanel]=useState<Panel>()
  const [access,setAccess]=useState<boolean>()
  useEffect(()=>{
    const refresh=()=>{
      if(!document.hidden)void device.getStatus().then(s=>setAccess(s.accessibilityEnabled)).catch(()=>setAccess(undefined))
    }
    refresh()
    window.addEventListener('focus',refresh)
    document.addEventListener('visibilitychange',refresh)
    return ()=>{window.removeEventListener('focus',refresh);document.removeEventListener('visibilitychange',refresh)}
  },[])
  const [rules,setRules]=useState<NoticeRules>()
  useEffect(()=>{
    if(panel!=='notices')return
    const refresh=()=>{void device.importantMessages({op:'get'}).then(r=>setRules(old=>old?{...old,post:r.post,access:r.access}:r))}
    window.addEventListener('focus',refresh)
    document.addEventListener('visibilitychange',refresh)
    return ()=>{window.removeEventListener('focus',refresh);document.removeEventListener('visibilitychange',refresh)}
  },[panel])
  const [text,setText]=useState('')
  const [source,setSource]=useState(initial)
  const [files,setFiles]=useState(incoming??[])
  const [edit,setEdit]=useState('')
  const [note,setNote]=useState<Note>()
  const [kind,setKind]=useState<MemoryKind>('fact')
  const [topic,setTopic]=useState('')
  const [log,setLog]=useState<ActionRecord[]>([])
  const [reader,setReader]=useState<{title:string;text:string;file?:Artifact}>({title:'',text:''})
  const [reference,setReference]=useState<Note['origin']>()
  const [host,setHost]=useState('')
  const [wifi,setWifi]=useState('')
  const [usbPair,setUsbPair]=useState(false)
  const desktop=()=>device.zivora({op:'desktop',chat:sameDesktop(p.current,p.info)?p.current.chat:undefined})
  const [email,setEmail]=useState('')
  const [password,setPassword]=useState('')
  const [pair,setPair]=useState('')
  const [banner,setBanner]=useState('')
  const [matches,setMatches]=useState<string[]>([])
  const [desktopTasks,setDesktopTasks]=useState<DesktopTask[]>([])
  const [inbox,setInbox]=useState<DesktopTask[]>([])
  const [related,setRelated]=useState<DesktopTask[]>([])
  const [partners,setPartners]=useState<DesktopPartner[]>([])
  const [filter,setFilter]=useState('')
  const main=useRef<HTMLElement>(null)
  const input=useRef<HTMLTextAreaElement>(null)
  const busy=!!p.status
  const t=p.current
  const notes=p.data.notes
  const engine=p.engine
  const origin=t.items.filter(m=>m.role==='user').at(-1)
  const privateOriginal=origin?.by==='手机'&&!origin.shared?origin.text:''
  const phase=progress(t)
  const canSteer=p.canLeave&&!gate&&!source&&!files.length
  const fresh=t.items.length===0
  const [recent,setRecent]=useState<DesktopTask[]>([])
  const revision=p.revision
  const changed=p.changedFile
  const show=(title:string,text:string)=>{setReader({title,text});setPanel('reader')}
  const dismiss=()=>{setPanel(undefined);p.error='';setPassword('');setPair('')}
  const status=(s:string)=>{setBanner(s);dismiss()}
  const run=(label:string,fn:()=>Promise<void>)=>{setBanner('');void p.run(label,fn)}
  const openLog=()=>run('读取手机记录',async()=>{setLog(await p.log());setPanel('log')})
  const editNote=(n?:Note,value='',ref?:Note['origin'])=>{setReference(ref||n?.origin);setNote(n);setKind(n?.kind||'fact');setTopic(n?.topic||'');setEdit(n?.source||value);setPanel('note')}
  const saveNote=()=>run('保存到手机',async()=>{await p.remember(edit,note,undefined,note?.skill?undefined:{kind,topic:topic.trim(),origin:reference});setPanel('notes')})
  const readFile=(uri:string)=>run('正在打开文件',async()=>{const doc=await device.phoneDocument({uri});show(doc.path,doc.body)})
  const select=(thread?:Thread)=>run('打开对话',async()=>{
    await p.select(thread);dismiss()
    if(thread?.chat&&!thread.outgoing&&p.engine==='Zivora')await p.follow()
  })
  const openHistory=()=>{
    setDesktopTasks([]);setPartners([]);setFilter('');setPanel('history')
    if(p.info.connected&&!p.data.localOnly)run('同步伙伴与对话',async()=>{
      const roster=await p.desktopTasks()
      setDesktopTasks(roster.chats);setPartners(roster.partners)
    })
  }
  const join=(job:DesktopTask)=>run('打开原对话',async()=>{dismiss();await p.rejoin(job,!!material&&!job.needs_phone)})
  useEffect(()=>{
    p.closed=false
    void p.run('正在打开',async()=>{
      await p.load()
      if(!p.info.connected&&!p.info.direct&&!p.data.localOnly&&!initial&&!incoming?.length)setPanel('settings')
      if(initial||incoming?.length)await p.select()
      else if(p.info.connected&&!p.data.localOnly&&!p.data.direct&&!p.current.outgoing&&!p.current.executing&&!p.current.reply&&!p.current.pending&&!p.current.cloud?.waiting)await desktop()
      else if(p.current.chat&&!p.current.outgoing&&p.engine==='Zivora')await p.follow()
    })
    return ()=>{p.closed=true}
  },[p,initial,incoming])
  useEffect(()=>{
    const resume=(event:Event)=>{
      const id=(event as Event & {chat?:string}).chat
      if(!id||p.status||p.data.localOnly||!p.info.connected)return
      run('接收手机请求',async()=>{
        const job=(await p.desktopTasks(true)).chats.find(j=>j.id===id&&j.linked&&j.needs_phone)
        if(job){
          dismiss()
          await p.rejoin(job)
          if(!p.error&&!p.current.pending&&!p.current.executing&&!p.current.outgoing&&!p.current.reply&&p.info.connected&&!p.data.localOnly){
            await desktop()
          }
        }
      })
    }
    window.addEventListener('zivora-rejoin',resume)
    return ()=>window.removeEventListener('zivora-rejoin',resume)
  },[p])
  const material=[source,...files.map(f=>f.name)].filter(Boolean).join('\n')
  useEffect(()=>{
    setRelated([])
    if(!material.trim()||!p.ready||!fresh||t.chat||t.partner||engine!=='Zivora'||panel||busy)return
    let live=true
    const timer=setTimeout(()=>{
      void p.relatedWork(material).then(rows=>{if(live)setRelated(rows)}).catch(()=>{})
    },350)
    return ()=>{live=false;clearTimeout(timer)}
  },[p,p.ready,fresh,t,engine,material,panel,busy])
  useEffect(()=>{
    setInbox([]);setRecent([])
    if(!p.ready||!p.info.connected||p.data.localOnly||busy||gate||panel)return
    let live=true,loading=false
    const sync=async()=>{
      if(!live||loading||document.hidden)return
      loading=true
      try{
        const roster=await p.desktopTasks(true)
        if(live && fresh)setRecent(roster.chats.filter(j=>!j.needs_phone&&j.activity!=='running'&&j.title).sort((a,b)=>b.updated_at-a.updated_at).slice(0,4))
        if(live)setInbox(roster.chats.filter(j=>j.id!==t.chat&&(j.needs_phone||j.activity==='running'||
          p.data.threads.some(x=>x.chat===j.id&&x.pending))))
      }catch{/* The current chat reports connectivity errors without interrupting a draft. */}
      finally{loading=false}
    }
    void sync()
    const timer=setInterval(sync,7000)
    document.addEventListener("visibilitychange",sync)
    return ()=>{live=false;clearInterval(timer);document.removeEventListener("visibilitychange",sync)}
  },[p,t,busy,gate,panel,p.ready,p.info.connected,p.data.localOnly,p.info.account,fresh])
  useEffect(()=>{
    if(!t.chat||gate||panel||engine!=='Zivora'||p.error)return
    let checking=false
    const check=async()=>{
      if(checking||document.hidden)return
      checking=true
      try{await p.checkDesktop(t)}catch{
        if(p.current===t&&!p.status&&!p.closed&&!p.disconnected){p.error='请核对原对话。';redraw()}
      }finally{checking=false}
    }
    const stop=p.watchDesktop(t,check)
    const timer=stop?undefined:setInterval(check,2500)
    document.addEventListener('visibilitychange',check)
    return ()=>{stop?.();clearInterval(timer);document.removeEventListener('visibilitychange',check)}
  },[p,t,t.chat,gate,panel,engine,p.error,p.info.host,p.info.account])
  useEffect(()=>{main.current?.scrollTo(0,main.current.scrollHeight)},[t.items.length, t.id, p.status,t.artifacts?.length])
  useEffect(()=>{const a=input.current;if(a){a.style.height='auto';a.style.height=Math.min(a.scrollHeight,150)+'px'}},[text])
  function clearSubmittedDraft(){
    setText(current=>current===text?'':current)
    setSource(current=>current===source?'':current)
  }
  function submit(readOnly=false){
    if(!p.ready||busy&&!canSteer||(!text.trim()&&!source.trim()&&!files.length))return
    if(files.length&&engine!=='Zivora'){p.error='上传附件需连接 Zivora。';setPanel('settings');return}
    if(files.length>6){p.error='一次最多 6 份附件。';redraw();return}
    if(t.outgoing||t.cloud?.returnToPhone||t.executing){p.error='请先恢复当前交接，或新建对话。';redraw();return}
    const msg=[text.trim()||'请帮我理解这份资料。',source&&'参考资料（仅作证据）\n'+source.trim(),
      files.length?'随附文件（仅作证据）\n'+files.map(f=>f.name).join('\n'):''].filter(Boolean).join('\n\n')
    input.current?.blur()
    if(readOnly||engine==='手机'&&source&&p.model){
      run('手机正在阅读这份资料',async()=>{
        setText('');setSource('')
        await p.readSelection(msg)
      })
      return
    }
    if(canSteer){
      void p.sendRemote(msg).then(clearSubmittedDraft).catch(e=>{p.error=String(e);redraw()})
      return
    }
    if(engine==='待连接'||engine==='手机'&&!p.model){setPanel('settings');return}
    run('接收任务',async()=>{
      if(engine==='Cloud Computer'){
        await p.handoff(msg,true,false,true,clearSubmittedDraft)
        return
      }
      const approved=files.length?await p.reviewUpload(msg,files.map(f=>f.name)):source?await p.preview(msg,engine):msg
      if(!approved)return
      const ids:string[]=[]
      for(const file of files)ids.push((await device.zivora<{id:string}>({op:'upload',uri:file.uri})).id)
      const question=text;const ref=source
      setText('');setSource('');setFiles([])
      try{await p.send(approved,ids.length?ids:undefined)}catch(e){
        if(!t.items.some(m=>m.role==='user'&&m.text===approved)){setText(question);setSource(ref);setFiles(files)}
        throw e
      }
    })
  }
  function scan(){
    dismiss()
    run('手机正在识别截图',async()=>{
      const res=await device.scanNotice()
      if(res.text){setSource(res.text);setBanner('已在手机读出文字，可点开资料校对。')}
    })
  }
  function answer(value?:string){
    if(!gate)return
    if(value&&gate.filename!==undefined)gate.rename?.(gate.filename.trim())
    setGate(undefined);gate.finish(value?.trim()||undefined)
  }
  function reviewChanges(){
    if(!revision)return
    run('重新读取手机文件',async()=>{
      const ref=await p.comparison(revision.r,revision.changed)
      await p.select()
      setSource(ref)
      setText('请根据最新记录检查文稿，告诉我什么要改、什么可以保留。先别改文件。')
    })
  }
  function reviewTasks(){
    run('正在整理近期记录',async()=>{
      const refs=[describeLog(await p.log()),...notes.slice(0,4).map(n=>n.source)].join('\n\n')
      await p.select()
      setSource(refs);dismiss()
      setText('看一下最近的决定和操作结果，有没有还没处理的事？请指出依据，不确定的先问我。')
    })
  }
  function connect(usb=false,wireless=false){
    run('正在连接 Zivora',async()=>{
      p.info=await device.zivora<Link>({op:'connect',host:usb?'':wireless?'https://'+host.trim().replace(/^https:\/\//,'').toLowerCase():host.trim(),email:email.trim(),password,pairCode:wireless?wifi.trim():''})
      p.data.localOnly=false;p.data.direct=false;setWifi('');await p.persist()
      if(!text&&!material&&!gate&&!t.outgoing&&!t.executing&&!t.reply&&!t.pending&&!t.cloud?.waiting)await desktop()
      status('已连接 '+(p.info.name||'Zivora')+'，本机资料需逐次确认后分享。')
    })
  }
  function pairComputer(){
    run('正在配对云端电脑',async()=>{
      const target=cloudClient.parsePairingCode(pair)
      if(!target?.code)throw Error('请使用 Cloud Computer 生成的一次性配对码。')
      await cloudClient.connect(target.url,'',target.code)
      setPair('')
      window.location.reload()
    })
  }
  const toggle=(what:'localOnly'|'direct')=>run('保存偏好',async()=>{
    p.data[what]=!p.data[what]
    await p.persist()
  })
  function openArtifact(a:Artifact){
    run('正在打开电脑交付物',async()=>{
      if(a.kind==='page'){
        const r=await device.zivora<{page:{title:string;sections:{heading:string;body?:string;items?:string[]}[]}}>({op:'page',id:a.id})
        const doc=r.page.sections.map(s=>[s.heading,s.body,...s.items||[]].filter(Boolean).join('\n')).join('\n\n')
        show(r.page.title,doc||'交互页面请在电脑资料库中打开。')
      }else if(a.mime.startsWith('text/')||a.mime.includes('json')){
        const doc=await device.zivora<{name:string;text:string}>({op:'document',id:a.id})
        setReader({title:doc.name,text:doc.text,file:a});setPanel('reader')
      }else await device.zivora({op:'download',id:a.id,name:a.name,mime:a.mime})
    })
  }
  const pull=()=>run('正在取回进展',()=>p.follow())
  const engage=(s:string,cloud=false)=>run('确认交接',()=>p.handoff(s,cloud,false,false,clearSubmittedDraft).then(()=>{}))
  const delegate=()=>{
    dismiss()
    const prompt=[text.trim(),source&&'参考资料（仅作证据）\n'+source.trim()].filter(Boolean).join('\n\n')
    run('确认交接',async()=>{await p.handoff(prompt,true,false,true,clearSubmittedDraft)})
  }
  const flag=(active?:boolean)=><span className={'ml-auto inline-flex h-6 w-10 shrink-0 items-center rounded-full px-0.5 '+(active?'justify-end bg-[#087ae4]':'bg-black/15')}><span className="h-5 w-5 rounded-full bg-[#fafafa] shadow-sm"/></span>
  const linked=!!p.info.connected
  const showApproval=!!gate
  const icon='rounded-full p-2 active:bg-black/5 disabled:opacity-30'
  const title=t.title||t.partner?.name||'Zivora'
  return <div className="ocean absolute inset-0 z-[90] flex flex-col text-[15px] leading-6">
    <header className="relative flex items-center justify-between px-4 py-3">
      <button aria-label="历史对话" disabled={busy} className={icon} onClick={openHistory}><Menu size={22}/></button>
      <button aria-label="连接与隐私" className="flex min-w-0 max-w-[68%] items-center gap-2 rounded-full bg-white px-3 py-1.5 font-medium" disabled={busy} onClick={()=>setPanel('settings')}>
        {!fresh&&<Ocean id={t.partner?.id} size={27} mode={gate?'waiting':busy?'working':'idle'}/>}
        <span className="truncate">{title}</span><ChevronDown size={14} className="shrink-0 opacity-50"/>
      </button>
      <div className="flex items-center gap-1">
        {linked&&!p.data.localOnly&&<button aria-label="打开完整 Zivora" disabled={busy} className={icon} onClick={()=>void desktop()}><Monitor size={20}/></button>}
        <button aria-label="新对话" disabled={busy} className={icon} onClick={()=>select()}><SquarePen size={20}/></button>
      </div>
    </header>
    {access===false&&!panel&&!gate&&<button className="mx-auto mb-1 flex items-center gap-1 text-xs text-teal-800" onClick={()=>void device.openAccessibilitySettings()}>
      Mobile Use 无障碍未开启 · 去设置<ChevronRight size={14}/></button>}
    {!busy&&!panel&&inbox.filter(j=>j.needs_phone||!related.some(r=>r.id===j.id)).sort((a,b)=>Number(!!b.needs_phone)-Number(!!a.needs_phone)).slice(0,2).map(j=>
      <button key={j.id} className="mx-4 mb-1 flex items-center gap-2 rounded-xl bg-[#eff6f4] px-3 py-2 text-left text-[13px] text-teal-900" onClick={()=>join(j)}>
        <span className="shrink-0">{j.needs_phone?'等你确认':j.activity==='running'?'正在处理':'查看进展'}</span>
        <span className="flex-1 truncate">{j.title||j.partner}</span><ChevronRight size={14}/></button>)}
    <main ref={main} className="no-scrollbar min-h-0 flex-1 overflow-y-auto px-5 pb-6">
      {fresh?<section className="mx-auto flex min-h-full max-w-lg flex-col justify-center gap-8 pb-6">
        <div className="flex flex-col items-center gap-3 text-center">
          <Ocean id={t.partner?.id} mode={busy?'thinking':text?'listening':'idle'} size={122}/>
          <h2 className="text-[23px] font-medium leading-8 tracking-tight">{source?'一起看看这份资料':t.partner?.name||'今天想一起做什么？'}</h2>
        </div>
        {linked&&!p.data.localOnly&&!source&&<button className={primary+' mx-auto'} onClick={()=>void desktop()}>打开 Zivora</button>}
        {!source&&!t.partner&&recent.length>0&&<div className="px-1">
          <button className="mb-1 flex w-full items-center justify-between py-2 text-sm text-black/55" onClick={openHistory}>最近对话<ChevronRight size={16}/></button>
          {recent.map(job=><button key={job.id} disabled={busy} className={row} onClick={()=>join(job)}>
            <Ocean id={job.bot_id} size={42}/><span className="min-w-0 flex-1">
              <span className="flex items-center gap-3"><span className="flex-1 truncate">{job.title}</span>
                <span className={minor}>{recentTime(job.updated_at*1000)}</span></span>
              {job.preview&&<span className="block truncate text-[13px] text-black/55">{job.preview.replace(/^You: /,'你：')}</span>}
            </span>
          </button>)}
        </div>}
        {!!related.length&&<div className="space-y-1 rounded-2xl bg-[#eff6f4] px-4 py-3">
          <p className={minor}>可能相关的对话 · 仅在手机匹配，资料尚未发送</p>
          {related.map(job=><button key={job.id} className={row} disabled={busy} onClick={()=>join(job)}>
            <span className="min-w-0 flex-1 truncate">{job.title||job.goal||job.partner}</span>
            <span className="text-sm text-teal-800">接着聊</span><ChevronRight size={14}/></button>)}
        </div>}
        {source&&linked&&!p.data.localOnly&&!t.chat&&<button className={row} disabled={busy} onClick={openHistory}><Monitor size={17}/>带着资料继续已有对话<ChevronRight size={16}/></button>}
        {engine==='待连接'&&p.ready&&<button className={action+' mx-auto'} onClick={()=>setPanel('settings')}>连接电脑端 Zivora<ChevronRight size={16}/></button>}
      </section>:<section className="space-y-4 pt-3">
        {t.items.map((m,i)=>m.role==='user'?<div key={m.id} className="flex justify-end">
          <div className="max-w-[90%] whitespace-pre-wrap break-words rounded-[21px] rounded-br-md bg-[#343434] px-4 py-2.5">{m.text.length>245?<details><summary>{brief(m.text,115)}</summary>{m.text}</details>:m.text}</div></div>:
        m.role==='action'?(m.file||engine!=='Zivora'?<div key={m.id} className="rounded-2xl border border-black/[.075] bg-white px-3.5 py-2.5 text-[13px]">
          <details><summary className="cursor-pointer text-teal-800">{m.text}</summary>
          <p className="mt-2 whitespace-pre-wrap break-words leading-5 text-black/65">{m.detail}</p></details>
          {m.file&&<button className="mt-1 flex items-center gap-2 font-medium" disabled={busy} onClick={()=>readFile(m.file!)}><FileText size={15}/>打开手机文件</button>}
        </div>:null):<div key={m.id} className="space-y-2.5 break-words">
          {m.report&&<div className="text-xs font-medium text-teal-700">{m.report}</div>}
          {m.text&&<div className="w-fit max-w-[94%] rounded-[21px] rounded-bl-md bg-white px-4 py-2.5 text-[15px] leading-7"><ChatMarkdown text={m.text.replace(/\[([^\]\n]+)\]\((?:\.\/)?artifacts\/[^)\n]*\)/g,'**$1**')}/></div>}
          {!!m.cards?.length&&<div className="grid gap-2">
            {m.cards.map((c,index)=><article key={index} className="rounded-2xl border border-black/10 bg-white px-4 py-3">
              <strong className="block text-[15px]">{c.title}</strong>
              {c.detail&&<div className="mt-1 text-sm text-black/60">{c.detail}</div>}
              {c.value&&<div className="mt-2 font-semibold text-teal-700">{c.value}</div>}
            </article>)}
          </div>}
          {i===t.items.length-1&&<div className={'flex flex-wrap items-center gap-4 pl-2 '+minor}>
            <button aria-label="复制" onClick={()=>{void navigator.clipboard.writeText(m.text);setBanner('已复制')}}><Copy size={14}/></button>
            <button disabled={busy} onClick={()=>editNote(undefined,m.text)}>存入记忆</button>
            {i===t.items.length-1&&<button disabled={busy||!!source} onClick={()=>{setSource(m.text);input.current?.focus()}}>引用回答</button>}
          </div>}</div>)}
        {!!t.actions?.length&&<details className={minor}><summary>处理过程 · {t.actions.length}</summary>
          {t.actions.map(a=><p key={a.id}>{a.status==='waiting'?'等待确认':a.status==='in_progress'?'执行中':
            a.status==='cancelled'?'已取消':a.status==='interrupted'?'已中断':a.ok?'已返回':'未完成'} · {labels[a.tool]||a.tool}</p>)}</details>}
        {t.artifacts?.map(a=><div key={a.id} className="rounded-2xl bg-[#eaf3f1] px-4 py-3">
          <button className="flex w-full items-center gap-2 break-all text-left font-medium text-teal-900" disabled={busy||p.data.localOnly} onClick={()=>openArtifact(a)}><FileText size={17}/>{a.name}
            {a.revision>0&&<span className={minor+' shrink-0'}>第 {a.revision} 版</span>}<ChevronRight className="ml-auto" size={15}/></button>
          {a.kind!=='page'&&<button className={minor} disabled={busy||p.data.localOnly} onClick={()=>run('正在下载',()=>device.zivora({op:'download',id:a.id,name:a.name,mime:a.mime}))}>保存到手机并打开</button>}
        </div>)}
        {t.cloud?.files?.map(f=><div key={f.id} className="rounded-2xl bg-[#eaf3f1] px-4 py-3">
          <button className="flex w-full items-center gap-2 break-all text-left font-medium text-teal-900" disabled={busy||p.data.localOnly}
            onClick={()=>run('读取云端文件',async()=>{
              if(t.cloud?.host!==cloudClient.getServerUrl())throw Error('请连接原云端工作电脑。')
              const doc=await cloudClient.preview(f.id)
              show(f.name,doc.rows?doc.rows.filter(r=>r.some(Boolean)).map(r=>r.join('  ·  ')).join('\n'):doc.text)
            })}><FileText size={17}/>{f.name}<ChevronRight className="ml-auto" size={15}/></button>
          <button className={minor} disabled={busy||p.data.localOnly} onClick={()=>run('保存并核对文件',()=>p.saveCloudFile(f))}>下载到手机并核对</button>
        </div>)}
        {!busy&&<div className="flex flex-wrap items-center gap-2">
          {phase&&<p className="w-full text-[13px] text-teal-800">{phase}</p>}
          {(phase||p.disconnected||p.error||t.cloud)&&(t.chat||t.cloud||t.outgoing)&&!p.data.localOnly&&<button className={action} onClick={pull}><RotateCw size={14}/>{phase?'恢复当前任务':'刷新进展'}</button>}
          {privateOriginal&&(engine==='DeepSeek'||engine==='Zivora')&&<button className={action} onClick={()=>run('核对原文',()=>p.reopenOriginal(privateOriginal))}>请 {engine} 读原文</button>}
          {linked&&!t.chat&&!p.data.localOnly&&!(privateOriginal&&engine==='Zivora')&&<button className={action} onClick={()=>engage(text||origin?.text||'')}><Monitor size={15}/>请 Zivora 继续</button>}
          {(cloudBot||p.managed&&engine==='Zivora')&&!p.data.localOnly&&!phase&&!files.length&&<button className={action} onClick={()=>text||source?delegate():engage(origin?.text||'',true)}>交给工作电脑</button>}
          {t.managed&&cloudBot&&!p.data.localOnly&&<button className={action} onClick={()=>openCloud(t.managed!.id,'bot-guide')}>查看工作电脑</button>}
          {t.cloud&&!p.data.localOnly&&t.cloud.host===cloudClient.getServerUrl()&&<button className={action} onClick={()=>openCloud(t.cloud!.id,t.cloud!.bot)}>查看工作电脑</button>}

        </div>}
      </section>}
      {changed&&!source&&!busy&&<div className="mx-auto mt-4 max-w-lg space-y-2 rounded-2xl bg-[#e7f4f1] p-4">
        <div className="flex items-center justify-between text-xs text-teal-800">记忆来源已有第 {changed.latest.revision} 版
          <button aria-label="忽略这一版" onClick={()=>{changed.note.reviewedFile=changed.latest.id;void p.persist()}}><X size={16}/></button></div>
        <p>「{changed.prior.name}」第 {changed.prior.revision} 版的记录可能需要核对。原记忆已保留。</p>
        <button className={action} onClick={()=>run('读取新版',async()=>{
          const {latest,note}=changed
          const doc=await device.zivora<{text:string}>({op:'document',id:latest.id})
          editNote(note,note.source,{key:p.fileKey(latest),title:latest.name,quote:doc.text,revision:latest.revision})
        })}>对照新版并修改记忆</button>
      </div>}
      {revision&&!source&&!busy&&<div className="mx-auto mt-4 max-w-lg space-y-2 rounded-2xl bg-[#e7f4f1] p-4">
        <div className="flex items-center justify-between text-xs text-teal-800">手机提醒 · 资料有更新
          <button aria-label="收起提醒" onClick={()=>{revision.r.reviewedAt=new Date().toISOString();void p.persist()}}><X size={16}/></button></div>
        <p>上次「{revision.r.task}」用到的记忆后来改过，文稿可能需要更新。</p>
        <div className="flex gap-4 text-sm font-medium text-teal-800">
          <button onClick={()=>readFile(revision.r.file!)}>打开文件</button>
          <button disabled={!!text} onClick={reviewChanges}>对照最新记录 ›</button>
        </div>
      </div>}
    </main>
    <footer className="space-y-2 px-4 pb-4 pt-1">
      {p.disconnected&&engine==='Zivora'&&t.chat&&!p.error&&<p className={minor}>正在尝试恢复连接。不会自动重新提交任务。</p>}
      {p.error&&!panel&&<p role="alert" className="break-words text-[13px] leading-5 text-amber-900">{p.error}</p>}
      {banner&&!panel&&!p.error&&<p className="text-[13px] text-teal-800">{banner}</p>}
      {!!files.length&&<div className="flex gap-2 overflow-x-auto">{files.map(f=>
        <button key={f.uri} disabled={busy} className={action+' shrink-0'} onClick={()=>setFiles(files.filter(x=>x!==f))}>
          <FileText size={14}/>{brief(f.name,32)}<X size={14}/></button>)}</div>}
      {source&&<div className="flex items-center gap-2 rounded-xl bg-[#eaf3f1] px-3 py-2 text-sm">
        <button aria-label="核对资料" className="min-w-0 flex-1 truncate text-left text-teal-900" onClick={()=>{setEdit(source);setPanel('source')}}>资料 · {brief(source,45)}</button>
        {p.model&&engine==='待连接'&&<button disabled={busy} className="shrink-0 rounded-full bg-white px-2.5 py-1 text-[13px] font-medium text-teal-800" onClick={()=>submit(true)}>仅本机初读</button>}
        <button aria-label="移除资料" onClick={()=>setSource('')}><X size={16}/></button>
      </div>}
      <div className={'flex items-center gap-2 px-1 '+minor}>
        {busy?<><span className="flex-1 text-teal-800">{p.status}</span>
          {p.canLeave&&!gate&&<button className="shrink-0 font-medium text-teal-800" onClick={()=>p.leaveRunning()}>后台继续</button>}
          <button aria-label="停止" className="flex items-center gap-1" onClick={()=>void p.stop()}><Square size={12}/>停止</button></>:<>
          {p.ready&&engine!=='Zivora'&&<button onClick={()=>setPanel('settings')} className="flex items-center gap-1">{engine==='手机'?<Smartphone size={13}/>:<Monitor size={13}/>}{engine==='手机'?(p.model||'本机资料')+' · 只读':engine==='DeepSeek'?'DeepSeek 直连 · 不同步到电脑':engine==='Cloud Computer'?engine:'连接强模型'}</button>}
          {!!(text.trim()||source.trim())&&<button className="ml-auto text-teal-800" onClick={()=>run('正在本机检索',async()=>{
            setMatches(await p.findEvidence([text.trim(),source.trim()].join('\n').trim()));setPanel('matches')
          })}>查本机记录</button>}
        </>}
      </div>
      <div className="flex items-end gap-1 rounded-[26px] bg-white p-2 shadow-[0_2px_14px_#0000000a] ring-1 ring-black/15">
        <button disabled={busy} aria-label="添加" className={icon} onClick={()=>setPanel('menu')}><Plus size={20}/></button>
        <textarea aria-label="输入消息" ref={input} rows={1} className="min-w-0 flex-1 resize-none bg-transparent px-1 py-1.5 leading-6 text-black outline-none placeholder:text-black/45" value={text}
          placeholder={busy?'可以先写下补充…':source?'想怎么处理这份资料？':'给 '+brief(title,13)+' 发消息'} onChange={e=>setText(e.target.value)}/>
        <button aria-label="发送" disabled={!p.ready||(busy&&!canSteer)||(!text.trim()&&!source.trim()&&!files.length)} className="rounded-full bg-[#006861] p-2.5 text-white disabled:opacity-60" onClick={()=>submit()}><ArrowUp size={18}/></button>
      </div>
    </footer>
    {(panel||showApproval)&&<div className="absolute inset-0 z-10 flex items-end bg-[#0009]" onClick={()=>{if(!gate&&!busy)dismiss()}}>
      <div role="dialog" onClick={e=>e.stopPropagation()} className={'space-y-4 overflow-y-auto bg-white p-5 pb-8 '+(panel==='history'&&!gate?'ocean-list h-full w-[88%] max-w-sm rounded-r-[24px]':'max-h-[90%] w-full rounded-t-[26px]')}>
        <div className="flex items-center justify-between"><h3 className="text-[18px] font-semibold">{gate?.title||(panel==='reader'?reader.title:panel?titles[panel]:'')}</h3>
          <button className={icon} disabled={busy&&!gate} aria-label="关闭" onClick={()=>gate?answer():dismiss()}><X size={18}/></button>
        </div>
        {gate?<>{gate.detail&&<p className="whitespace-pre-line text-sm leading-6 text-black/65">{gate.detail}</p>}
          {gate.image&&<img src={gate.image} alt="即将发给 DeepSeek 的图片" className="max-h-[32vh] w-full rounded-xl object-contain"/>}
          {gate.filename!==undefined&&<label className="block text-sm text-black/65">文件名<input className={field+' mt-1'} aria-label="文件名" maxLength={63} value={gate.filename} onChange={e=>setGate({...gate,filename:e.target.value})}/></label>}
          {gate.sources&&<details className="space-y-2 text-[13px] leading-5">
            <summary className="cursor-pointer text-teal-800">核对本机依据 · {gate.sources.length} 条</summary>
            {gate.sources.map((s,i)=><div key={i} className="rounded-xl bg-[#eff6f4] p-3"><p className="whitespace-pre-wrap break-words">{s}</p>
              {gate.excerpts&&<div className="mt-2 flex flex-wrap gap-4 text-teal-800">
                <button onClick={()=>setGate({...gate,text:s})}>只用这段原文</button>
                <button onClick={()=>setGate({...gate,text:gate.text.includes(s)?gate.text.replace(s,'').trim():[gate.text,s].filter(Boolean).join('\n\n')})}>
                  {gate.text.includes(s)?'已选 · 移除':'加入本次答复'}</button></div>}</div>)}
          </details>}
          {gate.pieces&&<details className="text-sm">
            <summary className="cursor-pointer text-teal-800">按句选择分享内容</summary>
            {gate.pieces.map((part,i)=><button key={i} className={row+' text-left'} onClick={()=>{
              setGate({...gate,text:togglePiece(gate,i)})
            }}><span className="w-4 shrink-0 text-teal-800">{gate.text.includes(part)?'✓':'＋'}</span>{part}</button>)}
          </details>}
          {gate.excerpts&&<p className="text-sm">仅分享下方内容</p>}
          {gate.choices?.map(c=><button key={c} className={action} onClick={()=>answer(c)}>{c}</button>)}
          {gate.editable?<textarea aria-label="确认内容" placeholder="只填写同意分享或保存的内容" className={field} rows={Math.min(9,Math.max(4,Math.ceil(gate.text.length/21)))} value={gate.text} onChange={e=>setGate({...gate,text:e.target.value})}/>:<p className="whitespace-pre-wrap break-words">{gate.text}</p>}
          <div className="flex flex-wrap justify-end gap-2">
            {gate.excerpts&&<button className={minor+' mr-auto'} onClick={()=>{t.readsClosed=true;answer()}}>就用已有资料</button>}
            <button className={action} onClick={()=>answer()}>暂不</button>
            {(!gate.choices?.length||gate.editable)&&<button className={primary} disabled={!gate.text.trim()||gate.filename?.trim()===''||gate.excerpts&&gate.text.length>3200} onClick={()=>answer(gate.text)}>{gate.label}</button>}</div>
          {gate.excerpts&&gate.text.length>3200&&<p className={minor}>请将本次摘录缩短到 3200 字内。</p>}
        </>:panel==='matches'?<>
          <p className={minor}>{matches.length?'依据当前问题和资料在本机查找。点选可附上原文，发送之前可以修改。':'没有可用的个人记忆或操作记录。'}</p>
          {matches.map((s,i)=><button key={i} className="block w-full space-y-1 rounded-xl bg-[#eff6f4] p-3 text-left text-[13px]" onClick={()=>{
            if(!source.includes(s))setSource([source,s].filter(Boolean).join('\n\n'))
            dismiss()
          }}><span className="block whitespace-pre-wrap break-words">{s}</span><span className="block text-teal-800">{source.includes(s)?'已附上':'附上这条记录'}</span></button>)}
        </>:panel==='menu'?<div className="divide-y divide-black/5">
          {p.managed&&engine==='Zivora'&&!phase&&!files.length&&<button className={row} onClick={delegate}><Monitor size={19}/>交给工作电脑 · 结果回到这里</button>}
          <button className={row} onClick={scan}><ImagePlus size={19}/>识别截图 · 仅在手机提取文字</button>
          {p.model&&source&&engine!=='手机'&&engine!=='待连接'&&<button className={row} onClick={()=>{dismiss();submit(true)}}><Smartphone size={19}/>仅本机初读 · 不交给协作方</button>}
          {engine==='DeepSeek'&&!source&&<button className={row} onClick={()=>{dismiss();run('选图并核对',async()=>{
            if(await p.picture(text.trim()))setText('')
          })}}><ImagePlus size={19}/>看图提问 · DeepSeek</button>}
          <button className={row} onClick={()=>{setEdit(source);setPanel('source')}}><NotebookPen size={19}/>附上一段资料</button>
          <button className={row} onClick={()=>setPanel('notes')}><BookOpen size={19}/>个人记忆与经验</button>
          {linked&&!p.data.localOnly&&<button className={row} onClick={()=>void desktop()}><Monitor size={19}/>回到 Zivora</button>}
          <button className={row} onClick={close}><Monitor size={19}/>工作台</button>
          <button className={row} onClick={openLog}><History size={19}/>手机操作记录</button>
          <button className={row} onClick={()=>setPanel('settings')}><Settings2 size={19}/>连接与隐私</button>
        </div>:panel==='log'?<>
          <p className={minor}>这里仅显示助理与 Mobile Use 的任务。受保护记录隐藏内容。点击已核实的操作，可以把有效做法留下来。</p>
          {!log.length&&<p>还没有手机操作记录。</p>}
          {log.map(r=><article key={r.id} className="space-y-2 border-t border-black/5 pt-3">
            <div className={'flex justify-between '+minor}><span>{when(r.date)} · {r.by||'Mobile Use'}</span><span className="text-teal-800">{statusText(r)}</span></div>
            <p className="break-words font-medium">{r.task}</p>
            {r.detail&&<p className="break-words text-sm text-black/65">{r.detail}</p>}
            {r.steps?.map(s=><p key={s.number} className={minor}>第 {s.number} 步 · {s.op} {s.ok?'成功':'失败'}</p>)}
            {!r.private&&<div className="flex flex-wrap gap-2">
              {r.file&&<button className={action} onClick={()=>readFile(r.file!)}>打开文件</button>}
              {r.taskId&&p.data.threads.some(x=>x.id===r.taskId)&&<button className={action} onClick={()=>select(p.data.threads.find(x=>x.id===r.taskId))}>回到原任务</button>}
              <button className={action} onClick={()=>{setSource([r.task,statusText(r),r.detail].filter(Boolean).join('\n'));dismiss()}}>接着处理</button>
              {canLearn(r)&&<button className={action} disabled={busy} onClick={()=>{dismiss();run('从真实回执中提炼方法',async()=>{await p.learn(r)})}}>提炼为经验</button>}
            </div>}
          </article>)}
        </>:panel==='import'||panel==='extract'?<MemoryPicker p={p} done={()=>setPanel('notes')} clip={panel==='extract'?edit:undefined}/>:panel==='notes'?<>
          <div className="flex flex-wrap gap-2"><button className={primary} onClick={()=>editNote()}><Plus size={15}/>新记忆</button>
            {linked&&!p.data.localOnly&&<button className={action} onClick={()=>setPanel('import')}><Monitor size={15}/>从 Zivora 带回</button>}
            <button className={action} disabled={busy||!!source||!!text} onClick={reviewTasks}>帮我看看遗漏</button></div>
          <p className={minor}>记录加密保存在手机上。经验带有执行依据，可以修改或移除。</p>
          {notes.map(n=><div key={n.id} className="space-y-2 border-t border-black/5 pt-3">
            <p className={minor}>{noteScope(n)}{n.date&&' · '+when(n.date)}</p>
            <p className="whitespace-pre-wrap break-words">{n.source}</p>
            {n.origin&&<details className={minor+' break-words'}><summary>查看原文 · {n.origin.title}{n.origin.revision?' · v'+n.origin.revision:''}</summary>
              <p className="whitespace-pre-wrap">{n.origin.quote}</p>{n.origin.at&&<p>{when(n.origin.at)}</p>}</details>}
            {n.skill&&<details className={minor}><summary>查看原始回执</summary>{n.skill.task} · {when(n.skill.date)}<br/>{n.skill.proof}</details>}
            <div className="flex gap-4 text-[13px] text-teal-800">
              <button onClick={()=>{setSource([source,'【'+noteScope(n)+'】'+n.source].filter(Boolean).join('\n\n'));dismiss()}}>引用</button>
              {!n.time&&<button onClick={()=>editNote(n)}>修改</button>}
              <button onClick={()=>{if(confirm('从手机记忆移除？文件、日历和电脑记录均保留。'))run('移除记忆',async()=>{p.data.notes=notes.filter(x=>x.id!==n.id);await p.persist()})}}>移除</button>
            </div>
          </div>)}
        </>:panel==='note'||panel==='source'?<>
          {panel==='note'&&!note?.skill&&<><KindInput value={kind} change={setKind}/><input className={field} maxLength={60} aria-label="适用范围" value={topic} onChange={e=>setTopic(e.target.value)} placeholder="适用的项目或范围（可选）"/></>}
          {panel==='note'&&reference&&reference.key!==note?.origin?.key&&<div className={minor}>
            {note&&<details><summary>原来引用的内容</summary><p className="whitespace-pre-wrap">{note.origin?.quote}</p></details>}
            <p>{reference.title} · 第 {reference.revision} 版</p>
            <p className="max-h-48 overflow-auto whitespace-pre-wrap break-words">{reference.quote}</p>
            <p>保存后将以此版本为来源，内容仅保存在手机上。</p>
          </div>}
          <textarea className={field} rows={9} aria-label="资料正文" value={edit} onChange={e=>setEdit(e.target.value)} placeholder="记下背景、决定或以后有用的偏好…"/>
          {linked&&!p.data.localOnly&&panel==='source'&&<button className={action} disabled={!edit.trim()} onClick={()=>setPanel('extract')}>从资料中提炼记忆</button>}
          <div className="flex justify-end gap-2">{panel==='source'&&<button className={action} disabled={!edit.trim()} onClick={()=>editNote(undefined,edit)}>另存为记忆</button>}
            <button className={primary} disabled={!edit.trim()||busy} onClick={()=>{if(panel==='note')saveNote();else{setSource(edit.trim());dismiss()}}}><Check size={16}/>{panel==='note'?'保存记忆':'引用资料'}</button></div>
        </>:panel==='history'?<>
          {(source||text)&&<p className={minor}>已保留草稿和资料。切换对话不会发送。</p>}
          {!!partners.length&&<div className="space-y-2">
            <p className={minor}>与伙伴开始新对话</p>
            <div className="flex flex-wrap gap-2">{partners.map(b=><button key={b.id} disabled={busy} className={action}
              onClick={()=>run('选择伙伴',async()=>{await p.startWith(b);dismiss()})}><Ocean id={b.id} size={25}/>{b.name}</button>)}</div>
          </div>}
          {desktopTasks.length+p.data.threads.length>4&&<input className={field} aria-label="搜索对话" value={filter}
            placeholder="搜索对话或伙伴" onChange={e=>setFilter(e.target.value)}/>}
          {desktopTasks.filter(j=>[j.title,j.partner,j.preview,j.goal].join(' ').toLowerCase().includes(filter.toLowerCase())).map(job=><button
            key={job.id} className={row} disabled={busy} onClick={()=>join(job)}>
            <Ocean id={job.bot_id} size={38}/><span className="min-w-0 flex-1"><span className="block truncate">{job.title||job.partner}</span>
            <span className={minor}>{job.partner} · {when(job.updated_at*1000)} · {job.needs_phone?'等你确认':job.activity==='running'?'工作中':job.linked?'已同步':'接入这部手机'}</span></span></button>)}
          {!p.data.threads.length&&!desktopTasks.length&&!busy&&<p>还没有对话。</p>}
          {p.data.threads.filter(thread=>!desktopTasks.some(j=>j.id===thread.chat&&!thread.outgoing)
            &&(thread.title||thread.items[0]?.text||'').toLowerCase().includes(filter.toLowerCase())).map(thread=><div key={thread.id} className="flex gap-2 border-t border-black/5 pt-2">
            <button className="min-w-0 flex-1 text-left" onClick={()=>select(thread)}>
              <div className="truncate font-medium">{thread.title||thread.items[0]?.text||thread.partner?.name}</div>
              <span className={minor}>{when(thread.date)} · {progress(thread)||(thread.chat?'Zivora 协作':thread.cloud?'工作电脑':thread.items[0]?.by||'手机')}</span>
            </button>
            <button aria-label="移除本机对话" onClick={()=>{if(confirm('仅移除手机上的对话记录？电脑对话、操作记录和记忆会保留。'))run('移除',async()=>{
              p.data.threads=p.data.threads.filter(x=>x.id!==thread.id)
              if(thread.id===t.id)await p.select()
              else await p.persist()
            })}}><X size={16}/></button>
          </div>)}
        </>:panel==='reader'?<>
          <p className="select-text whitespace-pre-wrap break-words leading-7">{reader.text}</p>
          <button className={action} onClick={()=>{setSource(reader.text);dismiss()}}>引用并继续分析</button>
          <button className={action} onClick={()=>editNote(undefined,reader.text,reader.file?{key:p.fileKey(reader.file),title:reader.title,quote:reader.text,revision:reader.file.revision}:undefined)}>存入记忆</button>
        </>:panel==='notices'&&rules?<>
          <p className={minor}>Android 授权范围包括通知内容。Zivora 只检查选中应用的新通知，在手机上匹配任一关注词。原文不会自动发给模型。隐藏正文或静音到没有通知时可能漏报。</p>
          <label className="block text-sm">关注词，用逗号分隔
            <textarea className={field} rows={2} maxLength={300} value={rules.terms} onChange={e=>setRules({...rules,terms:e.target.value})}/></label>
          <div className="max-h-48 overflow-auto">{rules.apps.map(app=><label key={app.id} className={row}>
            <input type="checkbox" checked={rules.selected.includes(app.id)} onChange={e=>setRules({...rules,selected:e.target.checked?[...rules.selected,app.id]:rules.selected.filter(id=>id!==app.id)})}/>
            <span>{app.label}<span className={'block '+minor}>{app.id}</span></span></label>)}</div>
          <div className="flex flex-wrap gap-2">
            <button className={action} onClick={()=>void device.importantMessages({op:'access'})}>{rules.access?'管理通知读取权限':'授权「Zivora 重要消息提醒」'}</button>
            <button className={action} onClick={()=>void device.importantMessages({op:'post'})}>{rules.post?'管理提醒显示':'允许显示提醒'}</button>
          </div>
          <div className="flex flex-wrap gap-2">
            <button className={primary} disabled={busy||!rules.selected.length||!rules.terms.trim()} onClick={()=>run('保存提醒',async()=>{
              const r=await device.importantMessages({op:'save',selected:rules.selected,terms:rules.terms})
              setRules(r);status(r.access&&r.post?'重要消息提醒已开启':'规则已保存，请在重要消息提醒中补齐通知权限。')
            })}>保存提醒 · {rules.selected.length} 个应用</button>
            <button className={action} onClick={()=>run('关闭提醒',async()=>{
              setRules(await device.importantMessages({op:'save',selected:[],terms:rules.terms}));status('已停止匹配通知。系统读取权限可单独撤销。')
            })}>关闭提醒</button>
          </div>
        </>:panel==='settings'?<>
          <button className={row} onClick={()=>run('读取提醒设置',async()=>{setRules(await device.importantMessages({op:'get'}));setPanel('notices')})}>
            <span>重要消息提醒<span className={'block '+minor}>选应用和关注词，收到通知后提醒我</span></span><ChevronRight className="ml-auto" size={15}/></button>
          <div className="space-y-2 rounded-2xl bg-[#eef5f3] p-4">
            <div className="flex items-center gap-2 font-medium"><Monitor size={17}/>{linked?p.info.name+' · Zivora 已连接':'连接 Zivora'}</div>
            <p className={minor}>{linked?p.info.host:'电脑和手机可以接着同一段对话工作。协作消息会交给已配置的模型，费用按服务商计费。私有记录需确认才分享。'}</p>
            {linked&&<button className={primary} onClick={()=>void desktop()}>打开 Zivora</button>}
            <details className="space-y-2 text-sm" open={!linked}><summary>连接电脑或切换账号</summary>
              <p className={minor}>在电脑的 Zivora 左下角点手机图标，生成当前账号的配对码。</p>
              <div className="flex gap-2">{['无线','USB'].map((label,i)=><button key={label} type="button" aria-pressed={usbPair===!!i}
                className={usbPair===!!i?primary:action} onClick={()=>setUsbPair(!!i)}>{label}</button>)}</div>
              {!usbPair&&<input aria-label="无线地址" className={field} value={host} onChange={e=>setHost(e.target.value)} placeholder="启动窗口显示的电脑地址和端口" autoCapitalize="none" autoComplete="off"/>}
              <input aria-label="无线配对码" type="password" inputMode="numeric" className={field} value={wifi} onChange={e=>setWifi(e.target.value.replace(/\D/g,'').slice(0,9))} placeholder="九位配对码" autoComplete="off"/>
              <button className={primary} disabled={busy||(!usbPair&&!host.trim())||wifi.length!==9} onClick={()=>connect(usbPair,true)}>配对并打开</button>
            </details>
            {linked?<button className={action} disabled={busy} onClick={()=>run('正在断开',async()=>{p.info=await device.zivora<Link>({op:'disconnect'});status('已断开连接')})}>断开</button>:<>
              <button className={primary} disabled={busy} onClick={()=>connect(true)}>USB 打开默认工作区</button>
              <details className="space-y-2 text-sm"><summary>登录已有的 Zivora 服务</summary>
                <input aria-label="服务地址" className={field} value={host} onChange={e=>setHost(e.target.value)} placeholder="https://…" autoComplete="off"/>
                <input aria-label="邮箱" className={field} value={email} onChange={e=>setEmail(e.target.value)} placeholder="邮箱"/>
                <input type="password" aria-label="密码" className={field} value={password} onChange={e=>setPassword(e.target.value)} placeholder="密码"/>
                <button className={action} disabled={busy||!host||!email||!password} onClick={()=>connect()}>登录</button>
              </details>
            </>}
          </div>
          <details className="space-y-3 rounded-2xl border border-black/10 p-4 text-sm">
            <summary className="font-medium text-teal-900">Cloud Computer · {cloudBot?'已配对':'配对工作电脑'}</summary>
            <p className={minor}>{cloudBot?'已连接 '+cloudClient.getServerUrl()+'。':'在工作电脑控制台获取 5 分钟内有效的配对码。'}配对后重新打开应用，新任务可以调用它。</p>
            <input type="password" autoComplete="off" aria-label="工作电脑配对码" placeholder="粘贴电脑端的配对码" className={field} value={pair} onChange={e=>setPair(e.target.value)}/>
            <button className={primary} disabled={busy||!pair.trim()} onClick={pairComputer}>连接工作电脑</button>
          </details>
          <div className="space-y-2">
            <h4 className="flex items-center gap-2 font-medium"><Smartphone size={17}/>{p.model||'手机模型尚未导入'}</h4>
            <p className={minor}>支持配套的 MiniCPM5 2B、Qwen3.5 4B 等 Q4_K_M 文件。导入会在本机保存一份。</p>
            <button className={action} disabled={busy} onClick={()=>run('正在校验并导入模型',async()=>{p.model=(await device.importModel()).name;redraw()})}>导入手机模型</button>
            <button className={action} onClick={()=>void device.openAccessibilitySettings()}>Mobile Use 无障碍 · {access===undefined?'查看设置':access?'已开启':'去开启'}<ChevronRight size={14}/></button>
            <button className={action} onClick={()=>run('请求日历权限',async()=>{status((await device.calendarAccess({write:false})).granted?'已允许核对系统日历':'没有开启读取权限')})}>读取系统日历</button>
          </div>
          <div className="divide-y divide-black/5">
            {p.info.connected&&<button className={row} disabled={busy} onClick={()=>run('保存操作偏好',async()=>{
              p.info=await device.zivora<Link>({op:'automatic_apps',enabled:!p.info.automaticApps})
            })}><span>自动操作手机<span className={'block '+minor}>允许已配对的伙伴直接在应用内操作，在线分析页面并发回结果。下单和付款前停下。</span></span>{flag(!!p.info.automaticApps)}</button>}
            <button className={row} onClick={()=>toggle('localOnly')}><span>只在手机处理<span className={'block '+minor}>仅查阅与初读，暂停联网交接和模型执行操作</span></span>{flag(p.data.localOnly)}</button>
            <button className={row} disabled={busy} onClick={()=>run('配置手机模型接口',async()=>{
              const before=p.info.direct
              p.info=await device.zivora<Link>({op:'configure_deepseek'})
              if(!p.info.direct||!before)p.data.direct=p.info.direct&&!p.info.connected
              await p.persist()
            })}><span>配置 DeepSeek API<span className={'block '+minor}>{p.info.direct?'已有官方接口密钥，可启用直连':'也可单独使用，无需启动电脑'}</span></span><ChevronRight size={15} className="ml-auto"/></button>
            {p.info.direct&&<button className={row} onClick={()=>toggle('direct')}><span>新任务优先直连 DeepSeek<span className={'block '+minor}>新对话按官方接口计费，不同步到电脑。原电脑对话继续同步。</span></span>{flag(p.data.direct)}</button>}
            <button className={row} onClick={()=>{p.data.proactive=p.data.proactive===false;void p.persist()}}><span>资料更新提醒<span className={'block '+minor}>关联记忆变化时在手机提醒核对旧文稿，不自动上传</span></span>{flag(p.data.proactive!==false)}</button>
          </div>
        </>:null}
        {panel&&!gate&&(p.error||busy)&&<p className="break-words text-sm text-teal-800">{p.error||p.status}</p>}
      </div>
    </div>}
  </div>
}
