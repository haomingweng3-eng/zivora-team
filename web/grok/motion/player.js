(() => {
  const spec = window.ZivoraSpec;
  // Articulated appendages share the body plane. The eye plane follows the
  // engine's gaze independently, so a turn doesn't distort the pupils.
  function creature(ctx, asset, coat, phase, ink, pale, shadow) {
    const fill = (path, color=coat) => {
      ctx.fillStyle=color;
      ctx.fill(typeof path==='string'?new Path2D(path):path);
    };
    const dot=(x,y,r,color,ry=r,angle=0)=>{
      ctx.beginPath();ctx.ellipse(x,y,r,ry,angle,0,Math.PI*2);ctx.fillStyle=color;ctx.fill();
    };
    const id=asset.id, cream=spec.palette.belly;
    const beat=Math.sin(phase), lag=Math.sin(phase-.84);
    const body=asset.body.path;
    switch(id){
      case 'dolphin':
        ctx.save();ctx.translate(18,72);ctx.rotate(.28*lag);
        fill('M2 -5 Q-13 -15 -12 -5 Q-12 4 -5 6 Q-2 20 9 15 Q12 13 2 -5Z');ctx.restore();
        fill(body);
        ctx.save();ctx.clip(new Path2D(body));
        fill('M17 81 Q31 53 65 57 Q87 57 94 50 V85H17Z',pale);ctx.restore();
        fill(`M38 51 Q${25+beat*3} 53 30 68 Q46 66 47 55Z`,shadow);break;
      case 'turtle':
        for(const x of [29,71])dot(x,77,8,coat,10,(x-50)*-.03+beat*.12);
        fill(body);
        fill('M20 65 C25 46 75 46 80 65 Q76 84 50 84 Q24 84 20 65Z',shadow);
        fill('M38 63 L50 57 L62 63 L60 75 L50 79 L40 75Z',coat);
        for(const x of [30,70])dot(x,68,5,coat,7);
        dot(50,37,26,coat,25);break;
      case 'puffer':
        for(let i=0;i<11;i++){
          if(i===6)continue;
          ctx.save();ctx.translate(52,51);ctx.rotate(i*2*Math.PI/11);
          fill(`M29 -7 Q${49+beat*2} 0 29 7Z`);ctx.restore();
        }
        fill(body);
        ctx.save();ctx.clip(new Path2D(body));
        fill('M14 60 Q52 76 90 60 V92 H14Z',pale);ctx.restore();
        for(const [x,y] of [[34,32],[45,26],[57,30],[70,33],[75,55],[28,55]])dot(x,y,2.4,shadow);break;
      case 'seahorse':
        fill('M30 25 Q15 9 35 16 Q38 4 47 14 Q59 2 59 20Z');
        fill(`M37 51 Q${11+beat*3} 55 23 71 Q28 75 39 64Z`,shadow);
        fill(body);dot(36,63,5,pale,12,.12);dot(57,21,3,pale);break;
      case 'seal':
        fill(body);dot(50,70,19,pale,13);
        for(const side of [-1,1]){
          ctx.save();ctx.translate(50,49);ctx.scale(side,1);
          for(const y of [0,5])fill(`M17 ${y} l17 ${y-3} q2 2 0 2 L17 ${y+1.5}Z`,shadow);
          ctx.restore();
        }
        dot(50,48,3.7,ink,2.4);break;
      case 'crab':
        for(const side of [-1,1]){
          ctx.save();ctx.translate(50,56);ctx.scale(side,1);ctx.lineWidth=6;ctx.strokeStyle=coat;ctx.lineCap='round';
          for(let i=0;i<3;i++){
            ctx.beginPath();ctx.moveTo(21,i*7);ctx.quadraticCurveTo(40-5*i,i*8-6,40-5*i,6+i*10+beat*2);ctx.stroke();
          }
          ctx.restore();
        }
        fill(body);dot(17,37,2.6,pale,4,-.6);dot(83,37,2.6,pale,4,.6);break;
      case 'whale-shark':
        fill('M32 31 Q26 3 48 14 L61 25Z');
        fill(body);
        ctx.save();ctx.clip(new Path2D(body));
        fill('M19 57 Q52 75 94 61 V87 H19Z',pale);
        for(const [x,y] of [[31,39],[42,33],[54,29],[65,31],[75,36],[31,49],[39,43],[81,47]])dot(x,y,2.2,pale);
        ctx.restore();fill(`M37 55 Q${22+beat*4} 79 30 81 Q46 81 50 60Z`,shadow);break;
      case 'clownfish':
        fill('M32 36 Q37 6 61 23 L61 33Z');fill(body);
        ctx.save();ctx.clip(new Path2D(body));
        fill('M35 19 Q21 48 35 80 L47 80 Q32 49 47 19Z M69 17 Q83 50 69 83 L80 83 Q94 50 80 17Z',cream);
        ctx.restore();dot(32,53,7,shadow,5,-.3+beat*.42);break;
      case 'squid':
        for(let i=0;i<5;i++){
          const x=28+i*11;
          ctx.lineWidth=8;ctx.lineCap='round';ctx.strokeStyle=coat;
          ctx.beginPath();ctx.moveTo(x,58);ctx.quadraticCurveTo(x,81,x+4*lag+(i-2)*3,86-Math.abs(i-2)*4+beat*2);ctx.stroke();
        }
        fill(body);dot(43,24,5,pale,2.5,-.74);break;
      case 'penguin':
        for(const x of [37,63])dot(x,82,10,'#ffb13d',5);
        fill(body);dot(50,69,20,cream,16);
        fill('M44 49 Q50 46 56 49 Q51 60 44 49Z','#ffb13d');break;
      default: fill(body);break;

      case 'mini': {
        ctx.save();ctx.translate(20,61);ctx.rotate(.31*lag);
        fill('M4 5 C-7 8 -14 3 -14 -5 C-14 -10 -6 -9 -3 -6 C-5 -15 4 -21 7 -17 C11 -11 7 -3 4 5Z');
        ctx.restore();
        fill(body);
        ctx.save();ctx.clip(new Path2D(body));
        fill('M24 79 C42 53 66 74 94 55 L96 90 H24Z',cream);
        dot(35,43,7,pale,3.7,-.74);
        ctx.restore();
        ctx.save();ctx.translate(43,61);ctx.rotate(.33*beat);
        fill('M-6 -3 C-8 1 -13 14 -9 16 C-4 19 8 8 6 1 Q4 -5 -6 -3Z',shadow);
        ctx.restore();
        break;
      }
      case 'ray': {
        const tip=8*beat;
        fill(`M45 70 Q50 94 ${62+7*lag} 88 Q${52+4*beat} 86 55 70Z`);
        fill(`M8 ${36+tip} C8 ${22+tip} 19 33 29 26 C41 16 59 16 71 26 C81 33 92 ${22-tip} 92 ${36-tip} C92 53 70 76 50 76 C30 76 8 53 8 ${36+tip}Z`);
        fill('M24 63 Q50 74 76 63 Q50 89 24 63Z',pale);
        for(const x of [21,79])dot(x,41,2.3,'#ffffffaa');
        break;
      }
      case 'star':
        ctx.save();ctx.translate(50,52);ctx.rotate(.085*beat);ctx.translate(-50,-52);
        fill(body);
        for(const [x,y] of [[50,21],[21,41],[79,41],[32,76],[68,76]])dot(x,y,2.9,pale);
        ctx.restore();break;
      case 'shell':
        ctx.save();ctx.translate(50,78);ctx.scale(1+.035*lag,1-.045*beat);ctx.translate(-50,-78);
        fill(body);
        for(const x of [17,35,65,83]){
          const y=x===17||x===83?35:20;
          fill(`M${x-2} ${y+2} Q${x} ${y-2} ${x+2} ${y+2} L${50+(x-50)*.72} ${y+16}Z`,shadow);
        }
        ctx.restore();
        dot(50,77,7,pale);dot(48,75,2.8,'white');break;
      case 'tako':
        for(let i=0;i<4;i++){
          const x=21+i*19,y=76+5*Math.sin(phase+i*1.7)+(i===1||i===2?3:-5);
          ctx.beginPath();ctx.moveTo(31+i*13,55);ctx.quadraticCurveTo(x,82,x+(i-1.5)*4,y);
          ctx.lineCap='round';ctx.lineWidth=17;ctx.strokeStyle=coat;ctx.stroke();
        }
        fill(body);dot(34,25,5,'#ffffff80',2.7,-.62);break;
      case 'jelly':
        for(let i=0;i<4;i++){
          const x=24+17*i, y=78+(i===1||i===2?8:0)+3*Math.cos(phase+i);
          const sway=6*Math.sin(phase-i*.75);
          ctx.beginPath();ctx.moveTo(x,56);ctx.bezierCurveTo(x+8,66,x-9,74,x+sway,y);
          ctx.lineWidth=9;ctx.strokeStyle=coat;ctx.globalAlpha=.74;ctx.lineCap='round';ctx.stroke();ctx.globalAlpha=1;
        }
        fill(body);dot(31,26,7,'#ffffff90',3.5,-.6);dot(42,21,2.3,'#ffffffa0');break;
    }
  }

  // Keep secondary gestures in screen space so they remain legible during turns.
  function gesture(ctx,action,t,color,small) {
    ctx.save();
    ctx.lineCap='round';ctx.lineJoin='round';ctx.lineWidth=small?4:2.6;
    ctx.strokeStyle=ctx.fillStyle=color;
    const line=(...points)=>{
      ctx.beginPath();ctx.moveTo(...points[0]);
      for(const pt of points.slice(1))ctx.lineTo(...pt);
      ctx.stroke();
    };
    const pulse=(speed,i=0)=>Math.sin(t*speed-i);
    if(action==='thinking'){
      for(let i=0;i<3;i++){
        ctx.beginPath();ctx.arc(10+i*9,22-i*5-2*pulse(5,i),2.8+.85*pulse(5,i),0,Math.PI*2);ctx.fill();
      }
    }else if(action==='listening'){
      for(let i=0;i<2;i++){
        ctx.globalAlpha=.7+.3*pulse(6,i*2);
        ctx.beginPath();ctx.arc(75,29,12+i*7+pulse(6)*2,-1.05,.15);ctx.stroke();
      }
    }else if(action==='working'){
      for(let i=0;i<3;i++){
        const x=4+4*(1+pulse(8,i));
        line([x,32+i*7],[x+(i===1?16:10),32+i*7]);
      }
    }else if(action==='waiting'){
      ctx.translate(84,15+2*pulse(3));ctx.rotate(.12*pulse(3));
      ctx.beginPath();ctx.moveTo(-5,-3);ctx.bezierCurveTo(-5,-11,7,-10,5,-4);
      ctx.bezierCurveTo(5,0,0,-1,0,3);ctx.stroke();line([0,8],[0,8.2]);
    }else if(action==='blocked'){
      ctx.strokeStyle='#f47a54';line([84,10],[84,20]);line([84,26],[84,26.3]);
    }else if(action==='sleep'){
      ctx.translate(80,18-3*pulse(2));line([-5,-5],[5,-5],[-5,5],[5,5]);
    }else if(action==='done'){
      ctx.strokeStyle='#ffa923';
      for(const [x,y] of [[14,24],[86,16]]){
        const r=5+2*pulse(7,x);
        line([x-r,y],[x+r,y]);line([x,y-r],[x,y+r]);
      }
    }
    ctx.restore();
  }

  // Opt-in frame counter for the studio and standalone preview.
  const measure = new URLSearchParams(location.search).has('fps') && /\/(studio|pet)\.html$/.test(location.pathname);
  const title = document.title;
  let sample = 0, frames = 0;
  function player(canvas, asset = spec.mini, color = spec.palette[asset.id], style = {}) {
    const rgb=OpenBot.parseHex(color);
    const ink=style.eye_color||OpenBot.toHex(OpenBot.autoEyeColor(rgb));
    const dark=OpenBot.autoEyeColor(rgb)[0]>128;
    const pale=OpenBot.toHex(OpenBot.tint(rgb,.64));
    const shadow=OpenBot.toHex(dark ? OpenBot.tint(rgb,.26) : OpenBot.shade(rgb,.34));
    const clips = {};
    for (const [id, animate] of Object.entries(spec.clips)) {
      // Keep the face visible through completion, even for a short-lived chat reaction.
      const source = OpenBot.stateDefinition(['sleep','done','listening'].includes(id) ? 'idle' : id);
      clips[id] = {id, pose(ctx) {
        const pose = {...ctx.base, ...source.pose(ctx), marks:[], ribbons:0};
        const age = ctx.reducedMotion ? 12 : ctx.stateAge ?? 0;
        animate(pose,ctx,asset.id,age);
        if (id==='idle' && style.expression==='smile') pose.eyes={arc:1,slit:0};
        if (id==='idle' && style.expression==='wink') pose.squintL=.85;
        const energy=style.energy || 1;
        pose.roll*=energy;
        pose.lift*=energy;
        pose.sy=1+(pose.sy-1)*energy;
        pose.sx=1+(pose.sx-1)*energy;
        const pulse = ctx.wave(asset.id === 'tako' ? 1.65 : 2.8);
        if (asset.id === 'tako') pose.roll += 3*pulse;
        if (asset.id === 'jelly') {
          pose.sy += .045*pulse;
          pose.sx -= .04*pulse;
        }
        pose.yaw += .23; pose.pitch -= .14;
        return pose;
      }};
    }
    const slices = new Map();
    const periods={working:.48,done:.59,listening:1.24,thinking:3.2,sleep:6,waiting:1.8,blocked:5};
    let phase=0, previousTime;
    const driver = OpenBot.createAnimator(), ctx = canvas.getContext('2d');

    return (now, action, target, reducedMotion, inspect = {}) => {
      if (measure) {
        const stamp = performance.now();
        if (!sample || stamp-sample > 3000) { sample=stamp; frames=0; }
        if (stamp-sample >= 1000) {
          document.title = title+' · '+Math.round(frames*1000/(stamp-sample))+' fps';
          sample=stamp;
          frames=0;
        }
        frames++;
      }
      now *= style.speed || 1;
      const state = clips[action] || clips.idle;
      const mood = action === 'done' ? 'happy' : 'neutral';
      const step = driver.step({now, target:style.follow===false||!['idle','listening','waiting'].includes(action)?null:target, state, mood, reducedMotion});
      const frame = OpenBot.avatarFrame(asset, {time:now/1000, state, mood, ...step,
        color,eyeColor:ink,depth:spec.depth, reducedMotion, ...inspect});
      const size = Math.max(1,Math.min(1024,Math.round(canvas.clientWidth * devicePixelRatio)));
      if (canvas.width !== size) canvas.width = canvas.height = size;
      ctx.setTransform(1,0,0,1,0,0);
      ctx.clearRect(0,0,size,size);
      ctx.scale(size/100,size/100);
      const age=reducedMotion?0:step.stateAge;
      const emphasis=action!=='idle';
      if(emphasis){
        gesture(ctx,action,age,color,canvas.clientWidth<48);
        const glide=action==='working'?4*Math.sin(age*7):action==='listening'?3:0;
        ctx.translate(50+glide,55);ctx.scale(.88,.88);ctx.translate(-50,-50);
      }
      ctx.transform(...frame.root);
      // Keep the projected side wall visible in profile and during turns.
      if (frame.surface.view.facing < .94) {
        ctx.fillStyle=color;
        for(const path of frame.paths) if(!slices.has(path.id)) slices.set(path.id,new Path2D(path.d));
        for(const layer of frame.shapes) if(layer.kind==='slice'){
          ctx.save();ctx.transform(...layer.matrix);ctx.fill(slices.get(layer.path));ctx.restore();
        }
      }
      ctx.save();
      ctx.transform(...OpenBot.planeMatrix(frame.surface.view,0,[50,50]));
      const period=periods[action]||3.1;
      phase+=(now-(previousTime??now))*Math.PI*2/(period*1000);
      previousTime=now;
      creature(ctx,asset,color,reducedMotion?0:phase,ink,pale,shadow);
      ctx.restore();
      const eyes=frame.shapes.filter(s=>s.kind==='eye');
      if (!eyes.length) return;
      ctx.save();
      ctx.transform(...eyes[0].matrix);
      const {x,y,spacing}=asset.eyes;
      const small=canvas.clientWidth<48;
      if(action!=='sleep' && asset.id!=='penguin' && !OpenBot.gallery.some(a=>a.id===asset.id)){
        ctx.lineWidth=2.5;ctx.strokeStyle=ink;ctx.lineCap='round';
        ctx.beginPath();
        if(action==='listening'||action==='waiting'||asset.id==='tako'&&action==='idle'){
          ctx.arc(x,y+9,2.4,0,Math.PI*2);
        } else if(action==='thinking'||action==='working'){
          ctx.moveTo(x-2,y+9);ctx.lineTo(x+2,y+9);
        } else {
          const span=action==='done'?5:3.2;
          ctx.moveTo(x-span,y+8);
          ctx.quadraticCurveTo(x,y+(action==='blocked'?3:action==='done'?16:12),x+span,y+8);
        }
        if(!small||action==='done') ctx.stroke();
        if(!small && ['mini','shell','tako','star'].includes(asset.id)){
          ctx.fillStyle=dark?'#ffaba6':'#e64b5570';
          for(const side of [-1,1]){
            ctx.beginPath();ctx.ellipse(x+side*(spacing/2+7),y+7,3.1,1.8,0,0,2*Math.PI);ctx.fill();
          }
        }
      }
      ctx.restore();
      ctx.fillStyle=ctx.strokeStyle=ink;
      ctx.lineCap='round';
      for(const shape of eyes){
        ctx.save();ctx.transform(...shape.matrix);
        const mark=shape.mark;
        if(mark.shape==='pill'){
          const mid=mark.y+mark.height/2, center=mark.x+mark.width/2;
          ctx.translate(center,mid);ctx.scale(small?1.24:1.08,small ? .9 : .72);ctx.translate(-center,-mid);
        }
        OpenBot.paintEye(ctx,mark);
        ctx.restore();
      }
    };
  }
  const live = new Map();
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  let raf = 0;
  function update(now) {
    raf = 0;
    for (const [canvas,actor] of live) {
      if (!canvas.isConnected) {live.delete(canvas);continue}
      if (!canvas.clientWidth || document.hidden) continue;
      if (actor.quiet && actor.drawn) continue;
      actor.draw(now,actor.state,actor.target,reduced.matches || actor.quiet);
      actor.drawn=true;
    }
    if ([...live.values()].some(a=>!a.quiet) && !document.hidden && !reduced.matches) raf = requestAnimationFrame(update);
  }
  function bind(canvas,state,target=null,asset,color,quiet=false,style={}) {
    const key=JSON.stringify(style);
    if (live.get(canvas)?.asset !== asset || live.get(canvas)?.key!==key) {
      live.set(canvas,{asset,key,draw:player(canvas,asset,style.body_color||color,style)});
    }
    const actor=live.get(canvas);
    if (actor.state!==state || quiet!==actor.quiet) actor.drawn=false;
    Object.assign(actor,{state,target,quiet});
    if (!raf) raf = requestAnimationFrame(update);
  }
  function wake() { if (live.size && !raf) raf=requestAnimationFrame(update); }
  reduced.addEventListener('change',wake);
  document.addEventListener('visibilitychange',wake);
  window.addEventListener('resize',wake);
  window.ZivoraMotion = {bind,player};
})();
