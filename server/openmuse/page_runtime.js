// Runs inside a new opaque-origin iframe, never in the desktop or Page shell.
(() => {
  const send = message => parent.postMessage({type:'zivora-view', ...message}, '*');
  const data = {state:__INITIAL__, save(next) {
    const state = JSON.parse(JSON.stringify(next));
    if (!state || typeof state !== 'object' || Array.isArray(state))
      throw TypeError('Zivora.save expects a JSON object.');
    data.state = state;
    send({op:'save',state});
  }};
  Object.defineProperty(window,'Zivora',{value:data});
  window.addEventListener('click', e => {
    const a = e.target.closest?.('a[href]');
    if (!a || a.getAttribute('href').startsWith('#')) return;
    e.preventDefault();
    if (e.isTrusted && a.protocol === 'https:') send({op:'source',url:a.href});
  }, true);
  window.addEventListener('error', () => send({op:'error'}));
  window.addEventListener('load', () => {
    const measure = () => send({op:'resize',height:document.body.scrollHeight});
    new ResizeObserver(measure).observe(document.body);
    measure();
  });
})();
