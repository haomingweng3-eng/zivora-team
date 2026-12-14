(() => {
  const canvas = document.querySelector('canvas');
  const params = new URLSearchParams(location.search);
  let asset = ZivoraSpec.family.find(a=>a.id === params.get('pet')) || ZivoraSpec.mini;
  let action;
  window.pose = (state,target=null,pet=asset.id) => {
    if (pet!==asset.id) asset=ZivoraSpec.family.find(a=>a.id===pet)||ZivoraSpec.mini;
    action = Object.hasOwn(ZivoraSpec.clips,state) ? state : 'idle';
    canvas.setAttribute('aria-label',asset.name+' · '+ZivoraSpec.labels[action]);
    ZivoraMotion.bind(canvas,action,target,asset,ZivoraSpec.palette[asset.id]);
  };
  canvas.onpointermove = e => window.pose(action,{
    x:e.offsetX/canvas.clientWidth*2-1,y:e.offsetY/canvas.clientHeight*2-1
  });
  canvas.onpointerleave = () => window.pose(action);
  window.pose(params.get('state'));
})();
