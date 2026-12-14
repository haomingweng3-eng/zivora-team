(() => {
  const spec = window.ZivoraSpec;
  // Articulated appendages share the body plane. The eye plane follows the
  // engine's gaze independently, so a turn doesn't distort the pupils.
  function creature(ctx, asset, coat, phase) {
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
      case 'mini': {
        ctx.save();ctx.translate(20,61);ctx.rotate(.31*lag);
        fill('M4 5 C-7 8 -14 3 -14 -5 C-14 -10 -6 -9 -3 -6 C-5 -15 4 -21 7 -17 C11 -11 7 -3 4 5Z');
        ctx.restore();
        fill(body);
        ctx.save();ctx.clip(new Path2D(body));
        fill('M24 79 C42 53 66 74 94 55 L96 90 H24Z',cream);
        dot(35,43,7,'#b0eafa',3.7,-.74);
        ctx.restore();
        ctx.save();ctx.translate(43,61);ctx.rotate(.33*beat);
        fill('M-6 -3 C-8 1 -13 14 -9 16 C-4 19 8 8 6 1 Q4 -5 -6 -3Z','#537ccc');
        ctx.restore();
        break;
      }
      case 'ray': {
        const tip=8*beat;
        fill(`M45 70 Q50 94 ${62+7*lag} 88 Q${52+4*beat} 86 55 70Z`);
        fill(`M8 ${36+tip} C8 ${22+tip} 19 33 29 26 C41 16 59 16 71 26 C81 33 92 ${22-tip} 92 ${36-tip} C92 53 70 76 50 76 C30 76 8 53 8 ${36+tip}Z`);
        fill('M24 63 Q50 74 76 63 Q50 89 24 63Z','#c9f5ff');
        for(const x of [21,79])dot(x,41,2.3,'#ffffffaa');
        break;
      }
      case 'star':
        ctx.save();ctx.translate(50,52);ctx.rotate(.085*beat);ctx.translate(-50,-52);
        fill(body);
        for(const [x,y] of [[50,21],[21,41],[79,41],[32,76],[68,76]])dot(x,y,2.9,'#ffdf82');
        ctx.restore();break;
      case 'shell':
        ctx.save();ctx.translate(50,78);ctx.scale(1+.035*lag,1-.045*beat);ctx.translate(-50,-78);
        fill(body);
        for(const x of [17,35,65,83]){
          const y=x===17||x===83?35:20;
          fill(`M${x-2} ${y+2} Q${x} ${y-2} ${x+2} ${y+2} L${50+(x-50)*.72} ${y+16}Z`,'#d844774d');
        }
        ctx.restore();
        dot(50,77,7,'#ffe2ee');dot(48,75,2.8,'white');break;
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

  // Opt-in frame counter for the studio and standalone preview.
  const measure = new URLSearchParams(location.search).has('fps') && /\/(studio|pet)\.html$/.test(location.pathname);
  const title = document.title;
  let sample = 0, frames = 0;
  function player(canvas, asset = spec.mini, color = spec.palette[asset.id], style = {}) {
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
    const periods={working:.86,done:.64,listening:1.24,thinking:2.4,sleep:5};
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
      const step = driver.step({now, target, state, mood, reducedMotion});
      const frame = OpenBot.avatarFrame(asset, {time:now/1000, state, mood, ...step,
        depth:spec.depth, reducedMotion, ...inspect});
      const size = Math.max(1,Math.min(1024,Math.round(canvas.clientWidth * devicePixelRatio)));
      if (canvas.width !== size) canvas.width = canvas.height = size;
      ctx.setTransform(1,0,0,1,0,0);
      ctx.clearRect(0,0,size,size);
      ctx.scale(size/100,size/100);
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
      phase+=(now-(previousTime??0))*Math.PI*2/(period*1000);
      previousTime=now;
      creature(ctx,asset,color,reducedMotion?0:phase);
      ctx.restore();
      const dark = parseInt(color.slice(1,3),16)*.3+parseInt(color.slice(3,5),16)*.59+parseInt(color.slice(5),16)*.11 < 130;
      const ink=dark?'#fffdf8':spec.palette.eyes;
      const eyes=frame.shapes.filter(s=>s.kind==='eye');
      if (!eyes.length) return;
      ctx.save();
      ctx.transform(...eyes[0].matrix);
      const {x,y,spacing}=asset.eyes;
      const small=canvas.clientWidth<48;
      if(action!=='sleep'){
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
    if (!live.has(canvas) || live.get(canvas).asset !== asset || live.get(canvas).key!==JSON.stringify(style)) live.set(canvas,{asset,key:JSON.stringify(style),draw:player(canvas,asset,style.color||color,style)});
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
