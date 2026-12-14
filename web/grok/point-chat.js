// A single frozen frame. Only the confirmed crop enters the normal attachment flow.
(() => {
  const field = () => document.querySelector('.sand-prompt-field[contenteditable=true]');
  const button = document.createElement('button');
  button.type = 'button';
  button.title = '指向屏幕  ⌥⇧P';
  button.setAttribute('aria-label','指向屏幕');
  button.style.cssText = 'width:28px;height:28px;flex:none;display:grid;place-items:center;background:transparent;border:0;color:inherit;opacity:.72;cursor:pointer;padding:0';
  button.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><circle cx="12" cy="12" r="8"/><path d="M12 1v5m0 12v5M1 12h5m12 0h5"/><circle cx="12" cy="12" r="2" fill="currentColor"/></svg>';
  function mount() {
    const anchor = document.querySelector('button[aria-label="输入框操作"],button[aria-label="Composer actions"]');
    if (anchor && !button.isConnected) {
      button.style.cssText+=';position:absolute;left:32px;bottom:8px;z-index:5;pointer-events:auto';
      anchor.parentElement.append(button);
    }
    if (field() && button.isConnected) field().style.marginLeft='32px';
  }
  new MutationObserver(mount).observe(document.documentElement,{childList:true,subtree:true});
  const panel = document.createElement('dialog');
  panel.id = 'z-point';
  panel.innerHTML = `<style>
    #z-point{box-sizing:border-box;max-width:94vw;max-height:94vh;margin:auto;padding:20px;border:1px solid #ffffff20;background:#191b20;color:#f6f8fc;border-radius:22px;box-shadow:0 20px 90px #0008;font:14px/1.55 system-ui}
    #z-point::backdrop{background:#050810a8;backdrop-filter:blur(8px)}
    #z-point header,#z-point footer{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
    #z-point strong{font-size:17px;margin-right:auto}
    #z-point p{margin:8px 0 16px;color:#b4bfca;max-width:550px}
    #z-point button{cursor:pointer;color:inherit;background:#ffffff10;border:0;border-radius:18px;padding:8px 15px;font:inherit}
    #z-point button:hover{background:#ffffff20}
    #z-point button:disabled{opacity:.45;cursor:default}
    #z-point [data-add]{background:#9de2ed;color:#102432;margin-left:auto;font-weight:600}
    #z-point canvas{display:block;max-width:85vw;max-height:62vh;margin:0 auto 16px;cursor:crosshair;touch-action:none}
    #z-point [hidden]{display:none!important}
  </style><header><strong>指向屏幕</strong><button aria-label="取消">取消</button></header>
  <p role="status"></p><canvas hidden></canvas><footer>
  <button data-share>选择窗口或屏幕</button><button data-work>工作电脑</button>
  <button data-last>最近任务截图</button><button data-file>打开图片</button><input hidden type="file" accept="image/*">
  <button data-add hidden>加入对话</button></footer>`;
  const el = s => panel.querySelector(s);
  const out = el('canvas'), frame = document.createElement('canvas'), add = el('[data-add]');
  const note = message => el('p').textContent = message;
  const work = () => [...document.querySelectorAll('webview[data-orca-screen-mode] > canvas')]
    .find(c=>c.style.opacity==='1' && c.getBoundingClientRect().width);
  let session=0, source, start, area, pin, editor;
  const chip=document.createElement('button');
  chip.type='button';
  chip.style.cssText='position:relative;z-index:6;pointer-events:auto;margin:0 auto 6px;border-radius:13px;background:#24282e;color:white;padding:5px 11px 5px 5px;box-shadow:0 2px 12px #0003;display:flex;align-items:center;gap:10px;font:13px system-ui';
  chip.setAttribute('aria-label','移除屏幕选区');
  const thumb=document.createElement('canvas');
  thumb.style.cssText='width:68px;height:44px;object-fit:contain;border-radius:8px';
  chip.append(thumb,'屏幕选区  ×');
  let pending;
  function clear(){
    pending=null;
    chip.remove();
    thumb.width=0;
  }
  chip.onclick=clear;
  window.zivoraSelection={
    get:agent=>pending?.agent===agent && chip.isConnected ? pending.file : null,
    sent:file=>{if(file && pending?.file===file)clear()}
  };
  function open() {
    if (!field() || panel.open) return;
    editor=field();
    document.body.append(panel);
    el('[data-work]').hidden=!work();
    el('[data-share]').hidden=!navigator.mediaDevices?.getDisplayMedia;
    note('仅取一帧，或直接粘贴截图。确认后将选区加入草稿，发送前可移除。');
    panel.showModal();
  }
  button.onclick=e=>{e.stopPropagation();open()};
  addEventListener('keydown',e=>{
    if(e.altKey && e.shiftKey && e.code==='KeyP' && !e.repeat && field()) { e.preventDefault();open(); }
  });
  el('[aria-label="取消"]').onclick=()=>panel.close();
  document.addEventListener('orca-bot-selected',()=>{
    panel.close();
    if(pending) clear();
  });
  panel.onclose=()=>{
    ++session;
    frame.width=out.width=0;
    out.hidden=add.hidden=true;
    el('input').value='';
    editor=null;
  };
  function freeze(image,w,h,kind) {
    if(!panel.open||!w||!h) return;
    source=kind;
    const scale=Math.min(1,4096/Math.max(w,h));
    frame.width=out.width=Math.round(w*scale);
    frame.height=out.height=Math.round(h*scale);
    frame.getContext('2d').drawImage(image,0,0,frame.width,frame.height);
    start=pin=area=null;
    add.disabled=true;
    add.hidden=out.hidden=false;
    note('点击标记目标，或拖动只截取需要的区域。深色遮罩内的内容不会加入对话。');
    draw();
  }
  el('[data-work]').onclick=()=>{
    const c=work();
    if(c) freeze(c,c.width,c.height,'work');
    else note('工作电脑的实时画面已关闭。');
  };
  el('[data-share]').onclick=async()=>{
    const id=++session;
    let stream;
    try {
      stream=await navigator.mediaDevices.getDisplayMedia({video:true,audio:false});
      if(id!==session) return;
      const v=document.createElement('video');
      v.muted=true;
      v.srcObject=stream;
      await v.play();
      if (!v.videoWidth || v.readyState<2) await new Promise((resolve,reject)=>{
        v.onloadeddata=resolve;
        v.onerror=reject;
        setTimeout(reject,4000);
      });
      if(id===session) freeze(v,v.videoWidth,v.videoHeight,'screen');
    } catch(e) {
      if(e.name!=='NotAllowedError') note('无法读取画面，可以直接粘贴截图或打开图片。');
    } finally { stream?.getTracks().forEach(t=>t.stop()); }
  };
  async function load(file) {
    if(!file) return;
    const id=++session;
    try {
      const image=await createImageBitmap(file);
      if(id===session) freeze(image,image.width,image.height,'image');
      image.close();
    } catch {note('无法读取这张图片，请换一张。')}
  }
  el('[data-last]').onclick=async()=>{
    const id=++session;
    const agent=window.orcaRenderer.pointAgent();
    note('正在读取本对话最近的工作电脑截图…');
    try {
      const shot=await window.orcaRenderer.lastScreen(agent);
      if(id!==session || agent!==window.orcaRenderer.pointAgent())return;
      if(!shot) return note('本对话暂时没有可用的工作电脑截图。');
      const image=await createImageBitmap(shot.file);
      if(id===session) {
        freeze(image,image.width,image.height,'history');
        note('历史画面 · '+new Date(shot.time).toLocaleString('zh-CN')+'　点击标记或拖动框选，操作时会重新核对页面。');
      }
      image.close();
    } catch { if(id===session) note('暂时无法读取最近的任务截图。'); }
  };
  el('[data-file]').onclick=()=>el('input').click();
  el('input').onchange=e=>load(e.target.files[0]);
  panel.onpaste=e=>{
    e.stopPropagation();e.preventDefault();
    load(e.clipboardData.files[0]);
  };
  function draw(){
    const ctx=out.getContext('2d'), w=out.width,h=out.height;
    ctx.drawImage(frame,0,0);
    if(!area || !area[2] || !area[3]) return;
    const [x,y,a,b]=area;
    ctx.fillStyle='#040810b8';
    ctx.fillRect(0,0,w,h);
    ctx.clearRect(x,y,a,b);
    ctx.drawImage(frame,x,y,a,b,x,y,a,b);
    ctx.lineWidth=Math.max(2,w/550);
    ctx.strokeStyle='#4ce6ff';
    ctx.strokeRect(x,y,a,b);
    if(pin) {
      ctx.beginPath();ctx.arc(...pin,Math.max(8,w/80),0,Math.PI*2);
      ctx.strokeStyle='#071520';ctx.lineWidth*=2;ctx.stroke();
      ctx.strokeStyle='#4ce6ff';ctx.lineWidth/=2;ctx.stroke();
    }
  }
  function xy(e){
    const r=out.getBoundingClientRect();
    return [Math.round(out.width*Math.min(1,Math.max(0,(e.clientX-r.left)/r.width))),
            Math.round(out.height*Math.min(1,Math.max(0,(e.clientY-r.top)/r.height)))];
  }
  out.onpointerdown=e=>{out.setPointerCapture(e.pointerId);start=xy(e);pin=null;add.disabled=true};
  out.onpointermove=e=>{
    if(!start)return;
    const [x,y]=xy(e),[a,b]=start;
    area=[Math.min(a,x),Math.min(b,y),Math.abs(a-x),Math.abs(b-y)];
    draw();
  };
  out.onpointercancel=()=>{start=null;area=null;pin=null;draw()};
  out.onpointerup=e=>{
    if(!start)return;
    out.onpointermove(e);
    const [x,y]=start;
    start=null;
    if(Math.max(area[2],area[3])<8) {
      pin=[x,y];
      const w=Math.min(out.width,Math.max(600,out.width*.45)|0),h=Math.min(out.height,Math.max(360,out.height*.45)|0);
      area=[Math.min(out.width-w,Math.max(0,x-(w>>1))),Math.min(out.height-h,Math.max(0,y-(h>>1))),w,h];
    }
    add.disabled=Math.min(area[2],area[3])<8;
    draw();
  };
  add.onclick=()=>{
    const id=session;
    const [x,y,w,h]=area, crop=document.createElement('canvas');
    crop.width=w;crop.height=h;
    crop.getContext('2d').drawImage(frame,x,y,w,h,0,0,w,h);
    const focus=pin?pin.map((v,i)=>Math.round((v-area[i])*1000/area[i+2])).join('-'):'region';
    if(pin) {
      const ctx=crop.getContext('2d');
      ctx.beginPath();
      ctx.arc(pin[0]-x,pin[1]-y,Math.max(8,out.width/80),0,Math.PI*2);
      ctx.strokeStyle='#071520';ctx.lineWidth=Math.max(4,out.width/275);ctx.stroke();
      ctx.strokeStyle='#4ce6ff';ctx.lineWidth/=2;ctx.stroke();
    }
    const name='zivora-'+source+'-'+focus+'-'+Date.now()+'.png';
    add.disabled=true;
    crop.toBlob(blob=>{
      if(!blob||id!==session||!panel.open||editor!==field())return;
      const agent=window.orcaRenderer.pointAgent();
      if (!agent) {note('请先选择对话。');add.disabled=false;return}
      pending={agent,file:new File([blob],name,{type:'image/png'})};
      thumb.width=136;
      thumb.height=88;
      const ratio=Math.min(136/w,88/h);
      thumb.getContext('2d').drawImage(crop,(136-w*ratio)/2,(88-h*ratio)/2,w*ratio,h*ratio);
      const box=button.closest('form');
      box.before(chip);
      panel.close();
      editor.focus();
    });
  };
})();
