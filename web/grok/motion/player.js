(() => {
  const spec = window.ZivoraSpec;
  const belly = new Path2D(spec.belly);
  // Opt-in frame counter for the studio and standalone preview.
  const measure = new URLSearchParams(location.search).has('fps') && /\/(studio|pet)\.html$/.test(location.pathname);
  const title = document.title;
  let sample = 0, frames = 0;
  function player(canvas, asset = spec.mini, color = spec.palette.body) {
    const clips = {};
    for (const [id, animate] of Object.entries(spec.clips)) {
      // Keep the face visible through completion, even for a short-lived chat reaction.
      const source = OpenBot.stateDefinition(id === 'done' ? 'idle' : id);
      clips[id] = {id, pose(ctx) {
        const pose = {...ctx.base, ...source.pose(ctx), marks:[], ribbons:0};
        const age = ctx.reducedMotion ? 12 : ctx.stateAge ?? 0;
        animate(pose,ctx,asset.id,age);
        const pulse = ctx.wave(asset.id === 'tako' ? 1.65 : 2.8);
        if (asset.id === 'tako') pose.roll += 3*pulse;
        if (asset.id === 'jelly') {
          pose.sy += .045*pulse;
          pose.sx -= .04*pulse;
        }
        return pose;
      }};
    }
    const driver = OpenBot.createAnimator(), ctx = canvas.getContext('2d');
    const paths = new Map();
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
      for (const path of frame.paths) if (!paths.has(path.id)) paths.set(path.id,new Path2D(path.d));
      const coat = ctx.createLinearGradient(36,12,60,88);
      coat.addColorStop(0,asset.id === 'mini' ? '#75889a' : asset.id === 'tako' ? '#ffd1b5' : '#ded6ff');
      coat.addColorStop(.52,color);
      coat.addColorStop(1,asset.id === 'mini' ? '#303b47' : color);
      ctx.fillStyle = coat;
      for (const shape of frame.shapes) {
        if (shape.kind !== 'slice') continue;
        ctx.save();
        ctx.transform(...shape.matrix);
        ctx.fill(paths.get(shape.path));
        ctx.restore();
      }
      if (asset.id === 'mini') {
        // Project the two-tone coat into the actual silhouette, before the eyes.
        ctx.save();
        ctx.globalCompositeOperation = 'source-atop';
        ctx.transform(...OpenBot.planeMatrix(frame.surface.view, 4, [50,50]));
        ctx.fillStyle = spec.palette.belly;
        ctx.fill(belly, 'evenodd');
        ctx.restore();
      }
      ctx.fillStyle = ctx.strokeStyle = asset.id === 'mini' ? spec.palette.eyes : '#12212b';
      ctx.lineCap = 'round';
      for (const shape of frame.shapes) {
        if (shape.kind !== 'eye') continue;
        ctx.save();
        ctx.transform(...shape.matrix);
        OpenBot.paintEye(ctx,shape.mark);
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
      if (canvas.clientWidth && !document.hidden) actor.draw(now,actor.state,actor.target,reduced.matches);
    }
    if (live.size && !document.hidden && !reduced.matches) raf = requestAnimationFrame(update);
  }
  function bind(canvas,state,target=null,asset,color) {
    if (!live.has(canvas) || live.get(canvas).asset !== asset) live.set(canvas,{asset,draw:player(canvas,asset,color)});
    Object.assign(live.get(canvas),{state,target});
    if (!raf) raf = requestAnimationFrame(update);
  }
  function wake() { if (live.size && !raf) raf=requestAnimationFrame(update); }
  reduced.addEventListener('change',wake);
  document.addEventListener('visibilitychange',wake);
  window.addEventListener('resize',wake);
  window.ZivoraMotion = {bind,player};
})();
