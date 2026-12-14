const canvas = document.querySelector('canvas'), select = document.querySelector('select');
const controls = Object.fromEntries([...document.querySelectorAll('input,button')].map(el=>[el.id,el]));
const {play,time,speed,yaw,depth} = controls;
let draw, state = 'idle', last = performance.now(), clock = 0, playing = !matchMedia('(prefers-reduced-motion: reduce)').matches, target = null;
for (const asset of [ZivoraSpec.mini,...ZivoraSpec.family]) select.add(new Option(asset.name,asset.id));
function reset() {
  const asset = [ZivoraSpec.mini,...ZivoraSpec.family].find(x=>x.id===select.value);
  draw = ZivoraMotion.player(canvas,asset,ZivoraSpec.palette[asset.id]);
}
select.onchange=()=>{reset();schedule()};
reset();
for (const id of Object.keys(ZivoraSpec.clips)) {
  const b = document.createElement('button');
  b.textContent = ZivoraSpec.labels[id];
  b.setAttribute('aria-pressed',id==='idle');
  b.onclick=()=>{
    document.querySelector('nav [aria-pressed=true]').setAttribute('aria-pressed',false);
    b.setAttribute('aria-pressed',true);
    state=id;
    clock=0;last=performance.now();
    reset();
    schedule();
  };
  document.querySelector('nav').append(b);
}
function pause() {playing=false;play.textContent='播放'}
if (!playing) pause();
let pending = 0;
function schedule() { if (!pending) pending=requestAnimationFrame(run); }
play.onclick=()=>{if(playing)pause();else{playing=true;last=performance.now();play.textContent='暂停';schedule()}};
for (const input of [speed,yaw,depth]) input.oninput=schedule;
window.addEventListener('resize',schedule);
time.oninput=()=>{pause();clock=Number(time.value)*1000;reset();schedule()};
canvas.onpointermove=e=>target={x:e.offsetX/canvas.clientWidth*2-1,y:e.offsetY/canvas.clientHeight*2-1};
canvas.onpointerleave=()=>target=null;
function run(now) {
  pending=0;
  if(playing) clock+=(now-last)*Number(speed.value);
  last=now;
  if (playing) time.value=(clock/1000)%12;
  for(const c of [time,speed,yaw,depth]) if (c.nextElementSibling.value!==c.value) c.nextElementSibling.value=c.value;
  draw(clock,state,target,false,{view:{yaw:+yaw.value,pitch:0},depth:+depth.value,...(!playing?{stateAge:clock/1000}:{})});
  if (playing) schedule();
}
schedule();

const input=document.querySelector('#definition'),feedback=document.querySelector('#feedback');
document.querySelector('#brief').onclick=async()=>{
  await navigator.clipboard.writeText(OpenBot.buildBrief(input.value).full);
  feedback.textContent='提示词已复制，包含形态规范和 JSON 示例。';
};
document.querySelector('#trial').onclick=()=>{
  const result=OpenBot.parseImport(input.value);
  if(!result.ok){feedback.textContent=result.errors.join(' · ');return}
  const asset={...result.values[0],id:'studio-preview'};
  draw=ZivoraMotion.player(canvas,asset,'#4fc4eb');
  select.selectedIndex=-1;
  feedback.textContent='正在试演 '+asset.name+' · 仅本次预览';
  schedule();
};
