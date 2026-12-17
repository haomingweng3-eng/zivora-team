// Chrome host for the renderer's native Electron screen surface.
(() => {
  const views = new Map();
  const key = { Enter: 'enter', Backspace: 'backspace', Delete: 'delete', Escape: 'escape',
    ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right', Tab: 'tab' };

  function dispatch(view, phase, clean = true) {
    const event = new Event('ipc-message');
    event.channel = 'sand:vnc-session';
    event.args = [JSON.stringify({ phase, clean })];
    view.node.dispatchEvent(event);
  }

  function stop(view, returned = false) {
    clearTimeout(view.retryTimer);
    view.retryTimer = null;
    view.resume.hidden = true;
    view.address.hidden = true;
    view.switcher.hidden = true;
    view.press = null;
    view.canvas.style.touchAction = '';
    view.connected = false;
    delete view.node.dataset.orcaScreenMode;
    const socket = view.socket;
    if (!socket) return;
    view.socket = null;
    clearInterval(view.ping);
    if (returned && !socket.handoffId && view.mode === 'control' && socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ type: 'done' }));
      setTimeout(() => socket.close(), 1500);
    } else {
      socket.close();
    }
  }

  function retryWatch(view, serial, allowed) {
    if (serial !== view.serial || !view.visible || !view.node.isConnected) return;
    const delay = [400, 1200, 3000, 6000][view.failures || 0];
    if (!allowed || view.mode !== 'watch' || delay == null) {
      dispatch(view, 'rfb_disconnect', false);
      return;
    }
    view.failures = (view.failures || 0) + 1;
    if (view.placeholder && !view.stamp) {
      view.placeholder.hidden = false;
      view.placeholder.lastElementChild.textContent = '正在恢复画面…';
    }
    view.retryTimer = setTimeout(() => {
      if (serial === view.serial && !view.socket && view.visible && view.node.isConnected) void connect(view, true);
    }, delay);
  }

  async function connect(view, force = false) {
    const mode = view.interactive && view.acceptsInput ? 'control' : 'watch';
    const target = view.agentId + '/' + mode;
    if (!force && view.target === target && (view.socket || view.retryTimer || view.connecting === target)) return;
    if (view.target !== target || !force) view.failures = 0;
    stop(view, mode === 'watch');
    if (!view.visible || !view.node.isConnected) return;
    view.mode = mode;

    view.target = target;
    view.connecting = target;
    const serial = ++view.serial;
    let socket;
    try { socket = await window.orcaRenderer.openComputer(view.agentId, mode); }
    catch { retryWatch(view, serial, true); return; }
    finally { if (serial === view.serial) view.connecting = null; }
    if (!socket) { retryWatch(view, serial, false); return; }
    if (serial !== view.serial || !view.node.isConnected || !view.visible) { socket.close(); return; }
    view.socket = socket;
    view.connected = false;
    view.meta = null;
    socket.binaryType = 'blob';
    // Keep quiet watch sockets alive too. Never replay input or re-acquire control.
    let terminal = false;
    let missed = 0;
    view.ping = setInterval(() => {
      if (view.socket !== socket) return;
      // Count foreground probes, not elapsed time while Android suspends timers.
      if (document.hidden) missed = 0;
      if (missed >= 3) {
        stop(view);
        retryWatch(view, serial, !terminal && mode === 'watch');
        return;
      }
      if (socket.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({type:'ping'}));
        missed++;
      } else if (socket.readyState === WebSocket.CONNECTING) missed++;
    }, 10000);
    socket.onmessage = async event => {
      if (view.socket !== socket) return;
      missed = 0;
      if (typeof event.data === 'string') {
        const packet = JSON.parse(event.data);
        if (packet.type === 'pong') return;
        if (packet.type === 'handed_back') {
          // Only a queued answer may end the handoff. Stop and dismissal leave it pending.
          const exit = document.querySelector('[aria-label="退出全屏"]');
          stop(view);
          dispatch(view, 'rfb_disconnect', true);
          if (exit?.isConnected) exit.click();
          return;
        }
        if (packet.type === 'phase') {
          if (view.placeholder && !view.connected) {
            view.placeholder.lastElementChild.textContent = packet.phase === 'opening_browser'
              ? '正在唤醒工作电脑浏览器…'
              : packet.phase === 'waiting_for_frame'
                ? '正在加载工作电脑画面…'
                : packet.phase === 'reconnecting_browser' ? '正在恢复画面…' : '待命';
            view.placeholder.hidden = false;
            view.canvas.style.opacity = '0';
          }
          return;
        }
        if (packet.type === 'closed' || packet.type === 'error') {
          if (packet.type === 'closed') {
            terminal = packet.retryable !== true;
            if (!terminal && mode === 'watch' && view.stamp) return;
          }
          if (packet.type === 'error' && mode === 'control') {
            const note = /private networks|could not be resolved/.test(packet.message)
              ? '无法解析此网址，或网络访问受限' : '操作未成功，请重试';
            if (view.blank) view.placeholder.lastElementChild.textContent = note;
            else {
              view.feedback.textContent = note;
              view.address.hidden = false;
            }
            return;
          }
          view.address.hidden = view.switcher.hidden = true;
          if (view.placeholder) {
            view.placeholder.lastElementChild.textContent = packet.reason || packet.message || '待命';
            view.placeholder.hidden = false;
          }
          view.canvas.style.opacity = '0';
          return;
        }
        if (packet.type === 'frame') {
          view.meta = packet;
          if(view.node.dataset.orcaFrameTitle!==(packet.title??''))view.node.dataset.orcaFrameTitle = packet.title ?? '';
          const blank = (!packet.title && (!packet.url || packet.url === 'about:blank'));
          view.blank = blank;
          view.feedback.textContent = '';
          view.switcher.hidden = mode !== 'control' || blank || !view.connected;
          view.address.hidden = !blank || mode !== 'control' || !view.connected;
          if (view.placeholder) {
            if (blank && mode === 'control') view.placeholder.lastElementChild.textContent = '打开网页';
            else if (blank) view.placeholder.lastElementChild.textContent = '待命';
            view.placeholder.hidden = !blank;
          }
          view.canvas.style.opacity = blank ? '0' : '1';
        }
        return;
      }
      const bitmap = await createImageBitmap(event.data).catch(() => null);
      if (!bitmap) return;
      if (view.socket === socket) {
        if (view.canvas.width !== bitmap.width || view.canvas.height !== bitmap.height) {
          view.canvas.width = bitmap.width;
          view.canvas.height = bitmap.height;
        }
        view.context.drawImage(bitmap, 0, 0);
        ++view.stamp;
        if (view.meta && (view.meta.title || (view.meta.url && view.meta.url !== 'about:blank'))) {
          if (view.placeholder) view.placeholder.hidden = true;
          view.canvas.style.opacity = '1';
        }
        if (!view.connected) {
          view.connected = true;
          if (mode === 'control') view.canvas.style.touchAction = 'pinch-zoom';
          view.failures = 0;
          view.resume.disabled = false;
          view.resume.hidden = !socket.handoffId;
          view.switcher.hidden = mode !== 'control' || view.blank;
          view.address.hidden = mode !== 'control' || !view.blank;
          view.node.dataset.orcaScreenMode = mode;
          dispatch(view, 'rfb_connect');
        }
      }
      bitmap.close();
    };
    socket.onclose = event => {
      if (view.socket !== socket) return;
      stop(view);
      retryWatch(view, serial, !terminal && event.code < 4000 && event.code !== 1008);
    };
  }

  function point(view, event, clamp = false) {
    if (!view.meta) return;
    const rect = view.canvas.getBoundingClientRect();
    const ratio = Math.min(rect.width / view.canvas.width, rect.height / view.canvas.height);
    const x = (event.clientX - rect.left - (rect.width - view.canvas.width * ratio) / 2) / (view.canvas.width * ratio);
    const y = (event.clientY - rect.top - (rect.height - view.canvas.height * ratio) / 2) / (view.canvas.height * ratio);
    if (!Number.isFinite(x + y) || (!clamp && (x < 0 || y < 0 || x >= 1 || y >= 1))) return;
    const pixel = (v, size) => Math.max(0, Math.min(size - 1, Math.floor(v * size)));
    return { x: pixel(x, view.meta.coord_width), y: pixel(y, view.meta.coord_height) };
  }

  function input(view, action, payload) {
    if (view.mode === 'control' && view.connected && view.socket?.readyState === WebSocket.OPEN) {
      view.socket.send(JSON.stringify({ type: 'input', action, ...payload }));
      return true;
    }
    return false;
  }

  function mount(node, agentId, interactive, src) {
    node.style.position ||= 'relative';
    node.style.background ||= '#141416';
    const canvas = document.createElement('canvas');
    canvas.style.cssText = 'display:block;width:100%;height:100%;object-fit:contain;opacity:0;transition:opacity .18s ease';
    canvas.setAttribute('aria-hidden', 'true');
    const placeholder = document.createElement('div');
    placeholder.style.cssText = 'position:absolute;inset:0;display:grid;place-items:center;padding:16px;text-align:center;color:#9a9aa4;font-size:13px;background:#141416;pointer-events:none';
    const companion = document.createElement('canvas');
    const status = document.createElement('span');
    status.setAttribute('role','status');
    status.textContent = '待命';
    placeholder.append(companion,status);
    const {asset,style} = window.orcaRenderer.seaSpecies(agentId);
    new IntersectionObserver(([entry],observer)=>{
      if (entry.isIntersecting) {
        ZivoraMotion.bind(companion,'waiting',null,asset,ZivoraSpec.palette[asset.id],false,style);
        observer.disconnect();
      }
    }).observe(companion);
    placeholder.className = 'zivora-screen-hint';
    const address = document.createElement('form');
    address.className = 'zivora-address';
    address.hidden = true;
    address.innerHTML = '<input aria-label="搜索或输入网址" placeholder="搜索或输入网址" autocomplete="off" spellcheck="false" maxlength="2000" required><button aria-label="打开网址">→</button>';
    const field = address.querySelector('input');
    const feedback = document.createElement('small');
    feedback.setAttribute('role','status');
    address.append(feedback);
    const switcher = document.createElement('button');
    switcher.className = 'zivora-switch';
    switcher.hidden = true;
    switcher.textContent = '搜索或打开网址';
    switcher.onclick = event => {
      event.stopPropagation();
      address.hidden = !address.hidden;
      feedback.textContent = '';
      if (!address.hidden) { field.value = ''; field.focus(); }
    };
    field.onkeydown = event => {
      if (event.key === 'Escape' && !view.blank) { address.hidden = true; node.focus(); }
    };
    for (const type of ['keydown','click','pointermove','contextmenu','wheel']) {
      address.addEventListener(type, e => e.stopPropagation());
    }
    address.addEventListener('submit', e => {
      e.preventDefault();
      const value = field.value.trim();
      if (!value) return;
      const explicit = /^https?:\/\//i.test(value);
      const unsupported = !explicit && (/^[a-z][a-z0-9+.-]*:(?![0-9]+(?:[/?#]|$))/i.test(value) || value.includes('://'));
      const addressLike = /^[^\s/?#]+[.。:＠@]/u.test(value) || value.includes('://');
      const search = !explicit && !addressLike;
      const url = URL.parse(search ? 'https://cn.bing.com/search?q=' + encodeURIComponent(value)
        : explicit ? value : 'https://' + value);
      if (unsupported || !url || !['https:', 'http:'].includes(url.protocol) || url.username || url.password) {
        (view.blank ? placeholder.lastElementChild : feedback).textContent = '请输入有效的网页地址';
        return;
      }
      if (input(view, 'navigate', {url:url.href})) {
        placeholder.lastElementChild.textContent = search ? '正在搜索…' : '正在打开 ' + url.hostname + '…';
        if (!view.blank) address.hidden = true;
        field.blur();
      }
    });
    const resume = document.createElement('button');
    resume.className = 'zivora-resume';
    resume.textContent = '交还并继续';
    resume.hidden = true;
    resume.onclick = event => {
      event.stopPropagation();
      if (!view.socket?.handoffId || view.socket.readyState !== WebSocket.OPEN) return;
      resume.disabled = true;
      view.socket.send(JSON.stringify({type:'done'}));
    };
    node.append(canvas, placeholder, address, switcher, resume);
    const view = { node, agentId, canvas, placeholder, address, switcher, resume, feedback, context: canvas.getContext('2d'), interactive, src,
      acceptsInput: false, visible: true, serial: 0, stamp: 0, lastMove: 0 };
    views.set(node, view);

    node.send = async (channel, value) => {
      if (channel === 'sand:vnc-interactive') view.interactive = value === true;
      if (channel === 'sand:vnc-accepts-input') view.acceptsInput = value === true;
      if (channel === 'sand:vnc-viewer-visible') view.visible = value === true;
      if (!view.visible) { ++view.serial; view.connecting = null; stop(view, true); return; }
      await connect(view);
    };
    node.reload = () => { view.failures = 0; return connect(view, true); };
    node.isCrashed = () => false;
    node.insertCSS = async () => '';
    node.executeJavaScript = async source => {
      if (source.includes('toDataURL')) return view.stamp ? { dataUrl: canvas.toDataURL(), stamp: view.stamp } : null;
      if (source.includes('rfb')) return view.connected === true;
      return true;
    };
    canvas.addEventListener('pointerdown', event => {
      if (!event.isPrimary || event.button !== 0 || view.mode !== 'control' || !view.connected) return;
      if (event.pointerType === 'touch' && canvas.closest('.z-frame-pan.zoomed')) return;
      const start = point(view, event);
      if (!start) return;
      canvas.setPointerCapture(event.pointerId);
      view.press = { id: event.pointerId, start, x: event.clientX, y: event.clientY };
    });
    canvas.addEventListener('lostpointercapture', event => {
      if (view.press?.id === event.pointerId) view.press = null;
    });
    canvas.addEventListener('pointerup', event => {
      const press = view.press;
      if (press?.id !== event.pointerId) return;
      view.press = null;
      const end = point(view, event, true);
      if (!end) return;
      const drag = Math.hypot(event.clientX - press.x, event.clientY - press.y) >= 4;
      if (drag) input(view, 'left_click_drag', { startX: press.start.x, startY: press.start.y, ...end });
      else input(view, 'left_click', press.start);
      if (!node.hasAttribute('tabindex')) node.tabIndex = 0;
      node.focus({ preventScroll: true });
    });
    node.addEventListener('click', event => {
      if (event.target === canvas) return;
      const coordinates = point(view, event);
      if (coordinates && input(view, 'left_click', coordinates)) {
        if (!node.hasAttribute('tabindex')) node.tabIndex = 0;
        node.focus({ preventScroll: true });
      }
    });
    node.addEventListener('contextmenu', event => {
      const coordinates = point(view, event);
      if (coordinates && input(view, 'right_click', coordinates)) event.preventDefault();
    });
    node.addEventListener('pointermove', event => {
      if (view.press || event.buttons || event.target === switcher || event.target === resume) return;
      const coordinates = point(view, event);
      if (coordinates && performance.now() - view.lastMove >= 80 && input(view, 'mouse_move', coordinates)) {
        view.lastMove = performance.now();
      }
    });
    node.addEventListener('wheel', event => {
      const coordinates = point(view, event);
      if (coordinates && event.deltaY && input(view, 'scroll', {
        ...coordinates, direction: event.deltaY > 0 ? 'down' : 'up', amount: 1,
      })) event.preventDefault();
    }, { passive: false });
    node.addEventListener('keydown', event => {
      if (event.isComposing || event.metaKey || event.ctrlKey || event.altKey) return;
      const sent = key[event.key] ? input(view, 'key', { text: key[event.key] }) :
        event.key.length === 1 && input(view, 'type', { text: event.key });
      if (sent) event.preventDefault();
    });
    if (node.closest('.z-room-computer')) {
      const pane = document.createElement('div');
      pane.className = 'z-frame-pan';
      canvas.replaceWith(pane);
      pane.append(canvas);
      pane.addEventListener('pointermove', event => {
        if (event.pointerType === 'touch' && pane.classList.contains('zoomed')) event.stopPropagation();
      });
    }
    node.dispatchEvent(new Event('dom-ready'));
    node.dispatchEvent(new Event('did-finish-load'));
    void connect(view);
  }

  const update = () => {
    for (const [node, view] of views) {
      if (!node.isConnected) { stop(view, true); views.delete(node); }
    }
    for (const node of document.querySelectorAll('webview[src]')) {
      const url = URL.parse(node.getAttribute('src'));
      if (url?.origin !== location.origin || url.pathname !== '/orca-screen') continue;
      const agentId = url.searchParams.get('agent');
      if (!agentId) continue;
      const interactive = url.searchParams.get('sandInteractive') === '1';
      const view = views.get(node);
      if (!view) mount(node, agentId, interactive, url.href);
      else if (view.src !== url.href) {
        view.src = url.href;
        view.agentId = agentId;
        view.interactive = interactive;
        void connect(view);
      }
    }
  };
  new MutationObserver(update).observe(document.documentElement, {
    subtree: true, childList: true, attributes: true, attributeFilter: ['src'],
  });
  addEventListener('pagehide', () => {
    for (const view of views.values()) { ++view.serial; view.connecting = null; stop(view); }
  });
  addEventListener('pageshow', event => {
    if (!event.persisted) return;
    for (const view of views.values()) if (view.visible && view.mode === 'watch') void connect(view);
  });
})();
