"""Read-only observations and handoff-locked actions shared by browser surfaces."""
import asyncio
import base64
import contextlib
import hashlib
import io
import json
import re
import time
from collections import deque
from urllib.parse import urlsplit

from PIL import Image, ImageDraw, ImageFont

ROOTS = r"""
const roots=[];
function walk(root,x=0,y=0,depth=0) {
 if (!root || depth>10 || roots.length>=128) return;
 roots.push({root,x,y});
 for(const e of root.querySelectorAll('*')){
   if(e.shadowRoot) walk(e.shadowRoot,x,y,depth+1);
   if(e.tagName==='IFRAME' && e.contentDocument){
     const r=e.getBoundingClientRect();
     walk(e.contentDocument,x+r.left+e.clientLeft,y+r.top+e.clientTop,depth+1);
   }
 }
}
walk(document);
const all=s=>roots.flatMap(({root})=>Array.from(root.querySelectorAll(s)));
const text=e=>(e.innerText||e.textContent||'').trim();
const find=s=>typeof s==='object'?roots[s.root]?.root.querySelectorAll('*')[s.index]:all(s)[0];
"""
READ_PAGE_JS = r"""(maxChars)=>{""" + ROOTS + r"""
const items=[],texts=[],notices=[];
for(const [k,{root,x,y}] of roots.entries()){
 if(root.body) texts.push(root.body.innerText);
 else texts.push(...Array.from(root.children,e=>e.innerText||''));
 for(const [index,e] of root.querySelectorAll('*').entries()){
   const tag=e.localName, type=e.type||'', role=e.getAttribute('role')||'';
   if(e.matches('[role=alert],[role=status],[aria-live=polite],[aria-live=assertive]') &&
      e.getClientRects().length && getComputedStyle(e).visibility!=='hidden' && !e.isContentEditable)
     notices.push(text(e).slice(0,400));
   const editable=(e.isContentEditable && !e.parentElement?.isContentEditable)||role==='textbox';
   // QQ Mail mounts its actual input only after the address editor receives focus.
   const recipient=e.matches('.receiver-editor-wrap .xmail-cmp-accounts-editor.receiver-editor');
   const input=['input','textarea'].includes(tag)||editable||recipient;
   if(!input && e.matches('.mail-compose-receivers,.compose-draft-content-scroll,.receiver-editor-wrap .mail-compose-field-label,.receiver-editor-wrap .mail-compose-field-label *'))continue;
   if(!input && !e.matches('a,button,select,summary,canvas,[onclick],[tabindex],[role=button],[role=tab],[role=menuitem],[role=combobox],[role=radio],[role=option],[role=checkbox],[role=link]') &&
       !(e.matches('div,span,li') && e.children.length<3 && getComputedStyle(e).cursor==='pointer'))continue;
   const r=e.getBoundingClientRect();
   if(!r.width || !r.height || getComputedStyle(e).visibility==='hidden')continue;
   const gx=Math.round(x+r.left+r.width/2),gy=Math.round(y+r.top+r.height/2);
   const visible=gx>=0 && gy>=0 && gx<innerWidth && gy<innerHeight;
   const secret=/password|one-time-code|cc-number|cc-csc/i.test(type+' '+e.autocomplete);
   const field=recipient && e.closest('.receiver-editor-wrap').querySelector('.label-text')?.innerText.trim();
   const label=(field||e.getAttribute('aria-label')||e.labels?.[0]?.innerText||(!input && e.innerText)||e.title||
       e.placeholder||e.name||(['submit','button'].includes(type)?e.value:'')||'').trim().replace(/\s+/g,' ').slice(0,100);
   const recipients=recipient && Array.from(e.querySelectorAll('.xmail-cmp-account'),chip=>{
      const address=[chip,...chip.querySelectorAll('[title],[email],[data-email]')].flatMap(n=>
        [n.title,n.getAttribute('email'),n.getAttribute('data-email'),n.innerText]).find(v=>v&&v.includes('@'));
      return address||text(chip)+'（仅昵称，地址未显示）';
   });
   items.push({tag:editable?'editor':tag,type:recipient?'recipient':type||role,role,label,visible,focused:root.activeElement===e,
    selector:e.id?'#'+CSS.escape(e.id):'',root:k,index,disabled:!!e.disabled||e.getAttribute('aria-disabled')==='true',
    checked:!!e.checked||e.getAttribute('aria-checked')==='true', value:secret?'***':recipient?
      [...recipients,e.querySelector('input')?.value].filter(Boolean).join('；').slice(0,320):
      String(e.value??(editable?e.innerText:'')).slice(0,160),
    x:gx,y:gy,w:Math.round(r.width),h:Math.round(r.height),
    rank:(visible?0:4)+(input?0:tag==='button'||tag==='a'||role==='button'?1:2)});
 }
}
const elements=items.sort((a,b)=>a.rank-b.rank).slice(0,160);
elements.forEach((e,i)=>{e.id=i+1;delete e.rank});
return {url:location.href,stamp:performance.timeOrigin,title:document.title,notices:notices.filter(Boolean).slice(-8),
 text:texts.join('\n').replace(/\n{3,}/g,'\n\n').slice(0,maxChars),elements,
 challenge:all('img,canvas,iframe').filter(e=>e.offsetWidth>=40 && e.offsetHeight>=32)
 .map(e=>[e.id,e.className,e.alt,e.title].join(' ')).join(' ').slice(0,1500)};
}"""

EXTRACT = {
    "tables": """return all('table,[role=table],[role=grid]').slice(0,60).map(t=>{
      const rows=Array.from(t.querySelectorAll('tr,[role=row]')).slice(0,2000);
      const cells=r=>Array.from(r.querySelectorAll('th,td,[role=cell],[role=gridcell],[role=columnheader]'),e=>text(e).slice(0,1000));
      const headers=rows[0]?.querySelector('th,[role=columnheader]')?cells(rows.shift()):[];
      return {headers,rows:rows.map(cells)};
    })""",
    "links": """return all('a[href]').filter(e=>/^https?:/.test(e.href)).slice(0,1000)
        .map(e=>({text:text(e).slice(0,240),url:e.href}))""",
}


def readonly(expr):
    # Compile a small grammar. No part of an arbitrary script is executed.
    expr = expr.strip()
    if expr in ("document.title", "document.body.innerText", "document.body.textContent", "location.href"):
        return "return " + expr
    m = re.fullmatch(r"""document\.querySelector(All)?\((['"])(.{1,500}?)\2\)\.(length|textContent|innerText|href|title|ariaLabel)""", expr)
    if not m or bool(m[1]) != (m[4] == "length"):
        raise ValueError("只允许 document.title、document.body.innerText、document.querySelector('CSS').textContent 或 querySelectorAll(...).length 等只读查询")
    return "return all(" + json.dumps(m[3]) + ")" + ("" if m[1] else "[0]?") + "." + m[4]


def marks(raw, elements):
    image = Image.open(io.BytesIO(raw)).convert("RGB")
    draw = ImageDraw.Draw(image, "RGBA")
    font = ImageFont.load_default(size=14)
    for e in elements[:60]:
        if not e["visible"]:
            continue
        x, y = max(0,e["x"]-e["w"]//2), max(0,e["y"]-e["h"]//2)
        draw.rectangle((x,y,x+e["w"],y+e["h"]), outline=(255,15,15,210), width=2)
        label = f"[{e['id']}]"
        y = y-17 if y>=17 else y
        draw.rectangle((x,y,x+draw.textlength(label,font=font)+5,y+16),fill="black")
        draw.text((x+2,y),label,font=font,fill="white")
    buf = io.BytesIO()
    image.save(buf,"JPEG",quality=88)
    return buf.getvalue()


class NetworkLog:
    def __init__(self):
        self.responses = deque(maxlen=20)

    def event(self, msg):
        p = msg.get("params", {})
        if msg.get("method") == "Page.frameNavigated" and not p.get("frame",{}).get("parentId"):
            self.responses.clear()
        if msg.get("method") != "Network.responseReceived" or p.get("type") not in ("XHR","Fetch"):
            return
        res = p["response"]
        if "json" not in res.get("mimeType","").lower():
            return
        url = urlsplit(res["url"])
        if url.scheme in ("http","https") and not re.search("token|password|cookie|secret|session|oauth|/login",url.path,re.I):
            self.responses.append((p["requestId"], {"url":url.scheme+"://"+url.netloc.split("@")[-1]+url.path,
                                                    "status":res["status"]}))

    async def extract(self, cdp):
        def clean(obj):
            if isinstance(obj, list):
                return [clean(x) for x in obj]
            if isinstance(obj, dict):
                return {k:clean(v) for k,v in obj.items()
                        if not re.search(r"cookie|token|password|passwd|pwd|secret|auth|session|api.?key|credential|csrf|signature",k,re.I)}
            if isinstance(obj,str):
                return re.sub(r"(?i)(?:Bearer\s+|(?:token|cookie|password|secret|session|api.?key)=)[^\s&]+|[\w-]{32,}", "***", obj)
            return obj

        await cdp.eval_json("document.readyState")
        for rid, item in list(self.responses):
            if "body" in item:
                continue
            with contextlib.suppress(Exception):
                res = await cdp.send("Network.getResponseBody", {"requestId":rid})
                body = res["body"]
                val = json.loads(base64.b64decode(body) if res.get("base64Encoded") else body)
                item["body"] = json.dumps(clean(val),ensure_ascii=False).encode()[:4096].decode(errors="ignore")
        return [item for _,item in self.responses if "body" in item]


async def enrich_ax(cdp, elements):
    tree = await cdp.send("Accessibility.getFullAXTree")
    roles = {"button","link","textbox","combobox","checkbox","radio","tab","menuitem","searchbox"}
    remaining = {e["id"]:e for e in elements}
    queries = 0
    for node in tree["nodes"]:
        role = node.get("role",{}).get("value")
        backend = node.get("backendDOMNodeId")
        if not remaining or role not in roles or not backend:
            continue
        name = str(node.get("name",{}).get("value",""))
        matches = [e for e in remaining.values() if name and e["label"]==name]
        if len(matches)!=1:
            if queries >= 40:
                continue
            queries += 1
            try:
                quad = (await cdp.send("DOM.getBoxModel",{"backendNodeId":backend}))["model"]["border"]
                matches = [e for e in remaining.values() if abs(e["x"]-(quad[0]+quad[4])/2)<3
                           and abs(e["y"]-(quad[1]+quad[5])/2)<3]
            except Exception:
                continue
        if len(matches)==1:
            e = remaining.pop(matches[0]["id"])
            e.update(role=role,backendDOMNodeId=backend,label=name[:100] or e["label"])
            if not e["value"] and e["type"]!="password":
                e["value"] = str(node.get("value",{}).get("value",""))[:160]


class BrowserActions:
    _observation = None

    async def _js(self, expression):
        if self._cdp:
            return await self._cdp.eval_json(expression)
        return await self._page.evaluate(expression)

    async def send_dialog(self):
        """Bind a blank-subject warning to this tab and draft. Never persist form contents."""
        state = await self._js("(()=>{"+ROOTS+r"""
          const hits=[];
          for(const {root,x,y} of roots){
            for(const e of root.querySelectorAll('button,a,input[type=button],[role=button],[onclick],div,span')){
              if(e.childElementCount || !/^(确定|确认|继续发送|确认发送|仍然发送)$/.test(text(e)||e.value||''))continue;
              const r=e.getBoundingClientRect(),cx=r.left+r.width/2,cy=r.top+r.height/2;
              if(!r.width || !r.height || root.elementFromPoint(cx,cy)!==e)continue;
              const box=e.closest('dialog,[role=dialog],[role=alertdialog],[aria-modal=true],[class*="dialog" i],[class*="modal" i]');
              let p=e.parentElement;
              for(let i=0;i<8 && p && p!==root.body;i++,p=p.parentElement){
                const msg=text(p).replace(/\s/g,'');
                if(msg.length>240)break;
                if(!/主题/.test(msg)||!/发送/.test(msg)||!/为空|空白|未填|未写|没[有填写输]|未输|无主题|不填/.test(msg))continue;
                if(!box && !/取消/.test(msg))continue;
                if(/删除|付款|密码|验证|授权|格式错误|附件|风险/.test(msg))break;
                hits.push({x:cx+x,y:cy+y,msg});
                break;
              }
            }
          }
          if(hits.length!==1)return null;
          const fields=all('input[type=text],input:not([type]),input[type=email],textarea,[contenteditable=true],[role=textbox],[email],[data-email]')
            .filter(e=>e.getClientRects().length && !/password|one-time-code/i.test(e.autocomplete||''))
            .map(e=>[e.value??text(e),e.getAttribute('email'),e.getAttribute('data-email')]);
          return {...hits[0],state:[performance.timeOrigin,location.href,fields,document.body.innerText]};
        })()""")
        if not state:
            return None
        digest = hashlib.sha256(json.dumps(state,ensure_ascii=False).encode()).hexdigest()
        return (self.surface_id,self.handoff.version,digest), state["x"], state["y"]

    async def _prepare_address(self, address):
        """Select an unfinished address before insertText, without altering unrelated fields."""
        if not re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+",address):
            return ""
        return await self._js(r"""(address=>{
          let e=document.activeElement;
          for(let i=0;i<10;i++){
            const inner=(e?.shadowRoot||e?.contentDocument)?.activeElement;
            if(!inner)break;
            e=inner;
          }
          if(!e?.matches('input:not([type]),input[type=text],input[type=email],[contenteditable=true]'))return '';
          const label=[e.id,e.name,e.placeholder,e.getAttribute('aria-label'),e.parentElement?.className].join(' ');
          const receiver=e.closest('.xmail-cmp-accounts-editor.receiver-editor');
          const recipient=!!receiver||/收件人|抄送|密送|recipient|addrinput|\b(to|cc|bcc)\b/i.test(label);
          const old=(e.value??e.innerText).trim();
          if(!recipient && e.type!=='email' && !(old.includes('@') && address.endsWith(old)))return '';
          const parent=receiver||e.parentElement;
          if(recipient && parent && parent!==document.body &&
             [...parent.querySelectorAll('[email],[data-email],[title]')].some(x=>x!==e &&
               [x.title,x.getAttribute('email'),x.getAttribute('data-email')].includes(address)))return 'chip';
          if(receiver?.querySelector('.xmail-cmp-account'))return 'conflict';
          if(!old)return '';
          if(old===address)return 'same';
          if(!address.startsWith(old)&&!address.endsWith(old))return 'conflict';
          if(e.isContentEditable)e.ownerDocument.getSelection().selectAllChildren(e);
          else e.select();
          return '';
        })("""+json.dumps(address)+")")

    async def _activation(self, x=None, y=None):
        """Identify the actual target just before a click or Enter, without copying field values."""
        point = [float(x), float(y)] if x is not None and y is not None else None
        return await self._js(r"""(p=>{
          let root=document, e;
          for(let depth=0;depth<10;depth++){
            e=p?root.elementFromPoint(...p):root.activeElement;
            if(!e) return '';
            if(e.shadowRoot){root=e.shadowRoot;continue}
            if(!e.contentDocument) break;
            const r=e.getBoundingClientRect();
            if(p)p=[p[0]-r.left-e.clientLeft,p[1]-r.top-e.clientTop];
            root=e.contentDocument;
          }
          if(!e) return '';
          if(e.closest('.mail-compose-receivers,.receiver-editor-wrap'))return 'edit';
          const field=e.isContentEditable||e.matches('textarea,input:not([type=submit],[type=button]),[role=textbox],[role=combobox]');
          if(field){
            if(p||e.isContentEditable||e.matches('textarea,[role=combobox],[type=search]')||
               /收件人|抄送|密送|recipient|address|\b(?:to|cc|bcc)\b|搜索/i.test([e.placeholder,e.name,e.getAttribute('aria-label')].join(' ')))return 'edit';
            e=e.form?.querySelector('button:not([type]),button[type=submit],input[type=submit]');
            if(!e)return 'edit';
          }
          e=e.closest('button,a,input,[role=button],[onclick]')||e;
          const label=(e.getAttribute('aria-label')||e.innerText||e.title||e.value||'').trim().replace(/\s/g,'');
          if(/^(?:立即|确认)?发送(?:邮件|消息)?(?:\(|（|$)|^send(?:mail|message)?$/i.test(label))return 'send';
          if(/^(?:确认|立即)?(?:提交|登记|报名|下单|支付|付款|发布|删除|购买)|^(?:submit|checkout|purchase)$/i.test(label))return 'submit';
          return '';
        })(""" + json.dumps(point) + ")")

    async def _observe(self, run_id, max_chars):
        page = await self._js(f"({READ_PAGE_JS})({int(max_chars)})")
        if not isinstance(page,dict):
            self._observation = None
            return {"text":"","elements":[]}
        self._observation = (run_id,self.surface_id,page["stamp"],page["elements"])
        if self._cdp and page["elements"]:
            with contextlib.suppress(Exception):
                await enrich_ax(self._cdp, page["elements"])
        return page

    async def _element(self, run_id, ident):
        cached = self._observation
        if cached and cached[:2]==(run_id,self.surface_id) and 1 <= int(ident) <= len(cached[3]):
            el = cached[3][int(ident)-1]
            valid = await self._js("(()=>{"+ROOTS+"const s="+json.dumps(el)+";"+r"""
                const e=find(s), o=roots[s.root];
                if(!e || e.localName!==s.tag && s.tag!=='editor' || s.selector && !e.matches(s.selector)) return false;
                if(e.disabled || e.getAttribute('aria-disabled')==='true') return false;
                if(s.tag==='editor' && !e.isContentEditable && e.getAttribute('role')!=='textbox') return false;
                if(s.label && e.matches('button,a,[role=button]')){
                    const name=(e.getAttribute('aria-label')||e.innerText||e.title||'').trim().replace(/\s+/g,' ').slice(0,100);
                    if(name && name!==s.label)return false;
                }
                const r=e.getBoundingClientRect();
                return performance.timeOrigin==="""+json.dumps(cached[2])+""" &&
                  Math.abs(o.x+r.left+r.width/2-s.x)<2 && Math.abs(o.y+r.top+r.height/2-s.y)<2;
            })()""")
            if valid and el["visible"] and not el["disabled"]:
                return el
        raise ValueError("元素编号无效、不可见或页面已变更，请刷新 browser_read_page")

    async def agent_action_tool(self, run_id, name, args):
        async with self.handoff.agent_action(run_id):
            await self.ensure_started()
            cdp = self._cdp
            details = {}
            mode = str(args.get("mode",""))
            value = str(args.get("value",""))
            if name == "browser_press_key":
                key = str(args["key"])
                modifiers = args.get("modifiers") or []
                if key.lower() == "enter" and not modifiers:
                    details["activation"] = await self._activation()
                if cdp:
                    await cdp.press_key(key, modifiers)
                else:
                    await self._page.keyboard.press("+".join([*modifiers,key]))
            elif name == "browser_tabs":
                if not cdp:
                    raise ValueError("多标签页需要 CDP")
                result = await cdp.tabs(args["action"], str(args.get("target_id","")))
                await self._sync_meta()
                return result
            elif name == "browser_extract":
                if mode == "json_apis":
                    if not cdp:
                        raise ValueError("接口采集需要 CDP")
                    data = await cdp.network.extract(cdp)
                else:
                    query = readonly(args.get("expression","")) if mode=="eval_readonly" else EXTRACT[mode]
                    data = await self._js("(()=>{"+ROOTS+query+"})()")
                    if data is None:
                        raise ValueError("未找到元素或只读查询无结果")
                return {"ok":True,mode:data}
            elif name == "browser_wait":
                start = stable = time.monotonic()
                timeout = min(15,max(.1,float(args.get("timeout_sec",10))))
                last = None
                while True:
                    if mode=="seconds":
                        await asyncio.sleep(min(timeout,max(0,float(value or 1))))
                        break
                    checks = {"selector":"all(v).length>0","text":"roots.some(o=>(o.root.body?.innerText||o.root.textContent||'').includes(v))",
                              "network_idle":"document.readyState==='complete'?[document.documentElement.outerHTML.length,performance.getEntriesByType('resource').length]:null"}
                    state = await self._js("(()=>{"+ROOTS+"const v="+json.dumps(value)+";return "+checks[mode]+"})()")
                    now = time.monotonic()
                    if state!=last:
                        last,stable = state,now
                    if state and (mode!="network_idle" or now-stable>=.5):
                        break
                    if now-start>=timeout:
                        return {"ok":False,"error":"等待页面条件超时"}
                    await asyncio.sleep(.12)
            else:
                sel = str(args.get("selector_or_id",""))
                if sel.isdecimal():
                    sel = await self._element(run_id,sel)
                preamble = "(()=>{"+ROOTS+"const s="+json.dumps(sel)+";"
                if name == "browser_upload_file":
                    if not cdp:
                        raise ValueError("跨层文件上传需要 CDP")
                    find_file = preamble+"""const files=all('input[type=file]');
                        const e=s?find(s):(files.length===1?files[0]:null);
                        return files.includes(e)?e:null})()"""
                    obj = (await cdp.send("Runtime.evaluate",{"expression":find_file}))["result"]
                    if obj.get("subtype")!="node":
                        raise ValueError("未找到唯一文件输入框")
                    try:
                        await cdp.send("DOM.setFileInputFiles",{"files":[args["workspace_path"]],"objectId":obj["objectId"]})
                    finally:
                        await cdp.send("Runtime.releaseObject",{"objectId":obj["objectId"]})
                elif name == "browser_select_option":
                    status = await self._js(preamble+"const v="+json.dumps(value)+""";
                        const e=find(s);
                        if(!e || e.disabled)return false;
                        if(e.localName!=='select'){e.click();return 'custom'}
                        const opt=Array.from(e.options).find(o=>!o.disabled && (o.value===v||text(o)===v));
                        if(!opt)return false;
                        e.value=opt.value;
                        for(const t of ['input','change'])e.dispatchEvent(new Event(t,{bubbles:true}));
                        return {selected:text(opt),value:e.value,title:document.title}})()""")
                    if isinstance(status,dict):
                        details = {"selection":status}
                    if status=="custom":
                        await asyncio.sleep(.25)
                        status = await self._js("(()=>{"+ROOTS+"const v="+json.dumps(value)+""";
                            const e=all('[role=option],[role=menuitem],li').find(i=>i.getClientRects().length && text(i)===v);
                            if(e)e.click();return !!e})()""")
                    if not status:
                        raise ValueError("未找到元素或可选项")
                else:
                    raise ValueError("未知浏览器操作")
            await self._sync_meta()
            return {"ok":True,"url":self._last_url,"title":self._last_title,**details}
