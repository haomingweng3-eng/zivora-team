import { unifiedBridge as device } from './bridge'
import { cloudClient, type CloudArtifact } from './cloudClient'
import type { Link, Thread } from './desk'

// The root session owns linked work. The phone holds unsent drafts and receipts.
export type Transfer = {
  step:string; text:string; host:string; account?:string; delegateCloud?:boolean; attachments?:string[]
  to:'Zivora'|'Cloud Computer'; bot?:string; partner?:string; request?:string; returnToPhone?:boolean
}
export type WorkComputer = {
  bot:string; id:string; host:string; step?:string; run?:string; request?:string
  waiting?:boolean; returnToPhone?:boolean; result?:string; files?:CloudArtifact[]
}
export type DesktopPartner = {id:string; name:string}
export type DesktopTask = {id:string; phone_task_id:string|null; title:string; updated_at:number; linked:boolean;
  partner:string; bot_id?:string; preview?:string; goal?:string; basis?:string[]; activity:string; needs_phone?:boolean}

export function progress(t:Thread){
  if(t.outgoing)return '等待'+t.outgoing.to+'确认接收'
  if(t.executing)return '核对手机执行结果'
  if(t.reply)return '等待电脑接收答复'
  if(t.cloud?.waiting)return '工作电脑处理中'
  if(t.cloud?.returnToPhone)return '工作电脑结果待核对'
  if(t.pending)return '等待 Zivora 进展'
  return ''
}

export function sameDesktop(t:Thread,link:Link) {
  return link.connected&&t.host===link.host&&(!t.account||t.account===link.account)
}

// Persist one approved outgoing step before the first HTTP call. On reconnection
// reuse both IDs. Neither an app restart nor a lost response is a new instruction.
export async function deliver(t:Thread,link:Link,save:()=>Promise<void>){
  const x=t.outgoing
  if(!x)return
  const entry=t.items.find(i=>i.id===x.step)
  if(!entry)throw Error('未找到原始交接，已暂停。')
  if(x.to==='Zivora'){
    if(!link.connected||link.host!==x.host||x.account!==link.account||(t.chat&&!sameDesktop(t,link)))
      throw Error('请连接发起交接时使用的 Zivora 账号。')
    if(!t.chat){
      const c=await device.zivora<{id:string;phone_task_id:string;bot?:DesktopPartner}>({
        op:'new',task:t.id,title:x.text.slice(0,48),cloud:!!x.bot,partner:x.partner})
      if(c.phone_task_id!==t.id)throw Error('电脑没有确认原任务编号，请更新配套服务。')
      t.chat=c.id;t.host=x.host;t.account=x.account;t.pairedTask=true
      if(c.bot)t.partner={id:c.bot.id,name:c.bot.name}
      await save()
    }
    const ack=await device.zivora<{message_id:string}>({op:'send',chat:t.chat,step:x.step,
      task:t.pairedTask?t.id:undefined,text:x.text,delegateCloud:x.delegateCloud,attachments:x.attachments})
    entry.id=ack.message_id
    t.pending=true;t.readsClosed=false;t.approved=[x.text]
  }else{
    if(!x.bot||x.host!==cloudClient.getServerUrl()||(t.cloud&&t.cloud.host!==x.host))
      throw Error('请连接原工作电脑。')
    if(!t.cloud){
      const {thread}=await cloudClient.createQuickThread(x.text.slice(0,38),x.bot,t.id)
      if(thread.id!=='conv-phone-'+t.id)throw Error('工作电脑没有确认原任务编号，请更新配套服务。')
      t.cloud={id:String(thread.id),bot:x.bot,host:x.host}
      await save()
    }
    const c=t.cloud
    const prior=await cloudClient.executionReceipt(c.id,x.step)
    const ack=prior.accepted?prior:await cloudClient.sendMessage(c.id,x.text,[],x.step)
    c.step=x.step;c.run=ack.run_id;c.request=x.request;c.waiting=true
    c.returnToPhone=x.returnToPhone;c.result=undefined
    if(entry.role==='action')entry.text='工作电脑已接收'
  }
  entry.shared=true
  t.outgoing=undefined
  await save()
}

export async function cloudOutcome(c:WorkComputer){
  if(c.result)return {text:c.result,files:[] as CloudArtifact[]}
  if(!c.step||c.host!==cloudClient.getServerUrl())throw Error('请在原工作电脑中核对进展。')
  const ack=await cloudClient.executionReceipt(c.id,c.step)
  if(!ack.accepted||ack.thread_id!==c.id||ack.run_id!==c.run)
    throw Error('没有找到匹配的执行回执，未重新派发。')
  if(['waiting_approval','waiting_takeover'].includes(ack.status))
    throw Error('工作电脑需要你的确认。请打开「查看工作电脑」处理后回来刷新。')
  if(['queued','running'].includes(ack.status))return
  if(ack.status==='completed'&&ack.outcome==='succeeded'&&ack.message)
    return {text:ack.message.content,files:ack.message.attachments||[]}
  const reason:Record<string,string>={interrupted:'服务重启，执行中断',failed:'执行失败',cancelled:'已取消'}
  return {text:'工作电脑 · '+(reason[ack.status]||'结果未核实')+'。请核对原任务，未自动重试。',files:[]}
}
