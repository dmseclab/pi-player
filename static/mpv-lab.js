/* Optional local MPV renderer. The normal player owns all scheduling. */
const mpvLab = (() => {
  const origin = 'http://127.0.0.1:8000';
  let optedIn = false, active = null;
  const chromiumOnly = /(?:^|[?&])mpv=off(?:&|$)/.test(window.location.search||'');
  if (window.location.origin === origin) {
    try {
      optedIn = document.cookie.split(';').some(v=>v.trim()==='pi-player-mpv-enabled=1');
    } catch (_) {}
    // Previous laboratory launchers stored a reusable secret. Never use it;
    // remember only that verified cleanup may be needed during migration.
    try {
      if (sessionStorage.getItem('pi-player-mpv-lab')) optedIn = true;
      sessionStorage.removeItem('pi-player-mpv-lab');
      if (window.location.hash.startsWith('#mpv-lab=')) {
        optedIn = true;
        history.replaceState(null, '', '/player');
      }
    } catch (_) {}
  }
  function exchange(action, item, onState) {
    return new Promise(resolve => {
      let ws, heartbeat, deadline, settled = false;
      const finish = result => {
        if (settled) return;
        settled = true; clearInterval(heartbeat); clearTimeout(deadline);
        if (active?.ws === ws) active = null;
        try { ws?.close(); } catch (_) {}
        resolve(result);
      };
      try { ws = new WebSocket('ws://127.0.0.1:8000/api/player/mpv-lab'); }
      catch (_) { finish({state:'unknown',clean:false}); return; }
      if (action === 'start') active = {ws, finish};
      const arm = () => {
        clearTimeout(deadline);
        deadline = setTimeout(() => finish({state:'unknown',clean:false}), action==='check'?5000:35000);
      };
      arm();
      ws.onopen = () => {
        ws.send(JSON.stringify({action, ...(item ? {item_id:item.id} : {})}));
        if (action === 'start') heartbeat = setInterval(() => {
          if (ws.readyState === 1) ws.send(JSON.stringify({action:'ping'}));
        }, 3000);
      };
      ws.onmessage = event => {
        let data;
        try { data = JSON.parse(event.data); } catch (_) { finish({clean:false}); return; }
        if (data.state === 'playing' || data.state === 'starting') {
          arm(); onState?.(data.state);
        } else finish(data);
      };
      ws.onerror = () => finish({state:'unknown',clean:false,reason:'websocket-error'});
      ws.onclose = event => finish({state:'unknown',clean:false,reason:`websocket-close:${event.code}`});
    });
  }
  return {
    enabled: () => optedIn,
    supports: item => !chromiumOnly && optedIn && item.asset_type === 'video' &&
      item.asset_video_muted && !item.asset_video_loop &&
      item.asset_display_mode === 'fit' && item.asset_mime_type === 'video/mp4' &&
      Number(item.asset_size_bytes) <= 64*1024*1024 && item.asset_file_present !== false,
    play: (item, onState) => exchange('start', item, onState),
    stop: () => {
      if (active) {
        const prior = active;
        try {
          if (prior.ws.readyState === 1) prior.ws.send(JSON.stringify({action:'stop'}));
          else prior.ws.close();
        } catch (_) {}
        prior.finish({state:'unknown',clean:false});
      }
    },
    clean: async () => {
      if (!optedIn) return true;
      for (let i=0;i<10;i++) {
        const result = await exchange('check');
        if (result.clean === true && result.state === 'disabled') {
          optedIn = false;
          try { document.cookie = 'pi-player-mpv-enabled=; Max-Age=0; Path=/player; SameSite=Strict'; } catch (_) {}
          return true;
        }
        if (result.clean === true && result.state === 'clean') return true;
        await new Promise(resolve => setTimeout(resolve, 1000));
      }
      return false;
    }
  };
})();
