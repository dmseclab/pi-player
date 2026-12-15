const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const root=path.resolve(__dirname,'..');
class Element {
  constructor(tag){this.tag=tag;this.listeners={};this.style={};this.readyState=0;this.currentTime=0;this.duration=10;this.ended=false;}
  addEventListener(event,fn){(this.listeners[event]||=[]).push(fn);}
  emit(event){for(const fn of this.listeners[event]||[])fn();}
  pause(){}load(){}remove(){}removeAttribute(){}play(){return Promise.resolve();}
}
let timeouts=new Map(),serial=0,lastVideo,lastImage,domWrites=0,nextResponse;
const stage={innerHTML:'existing',replaceChildren(){domWrites++;},appendChild(e){domWrites++;if(e.tag==='video')lastVideo=e;if(e.tag==='img')lastImage=e;}};
const context={console,AbortSignal,document:{querySelector:()=>stage,createElement:tag=>new Element(tag)},window:{location:{hostname:'admin.example'},addEventListener(){},open(){return null;}},setInterval(){return ++serial;},clearInterval(){},setTimeout(fn,ms){const id=++serial;timeouts.set(id,{fn,ms});return id;},clearTimeout(id){timeouts.delete(id);},fetch:async url=>{
  if(url==='/api/player/info')return new Promise(()=>{});
  if(nextResponse instanceof Error)throw nextResponse;
  return {ok:true,json:async()=>nextResponse};
},startPdfPlayback(){return()=>{};}};
vm.createContext(context);vm.runInContext(fs.readFileSync(root+'/static/player.js','utf8'),context);
const run=code=>vm.runInContext(code,context);
(async()=>{
  run('bootSplashUntil=0');
  nextResponse={state:'playing',playlist:{id:'p'},items:[{id:'i',asset_id:'a',asset_type:'video',enabled:true,duration_seconds:5,media_url:'/media/a',asset_video_muted:true}]};
  await run('loadPlaylist()');
  assert.ok(lastVideo);const before=domWrites;
  nextResponse=new Error('API unavailable');await run('loadPlaylist()');
  assert.equal(domWrites,before,'Failed refresh must preserve current media');
  assert.equal(run('items.length'),1);
  const deadline=[...timeouts.values()].find(t=>t.ms===30000);
  assert.ok(deadline,'Video startup timeout must exist');deadline.fn();
  assert.ok([...timeouts.values()].some(t=>t.ms===2000),'Startup failure must schedule next item');
  run('playCurrent()');const previous=lastVideo;
  const lateError=()=>previous.emit('error');
  run("items=[{asset_type:'pdf',asset_id:'pdf',duration_seconds:10}];index=0;playCurrent()");
  const beforeLate=domWrites;lateError();assert.equal(domWrites,beforeLate,'Late video error must not replace newer PDF');
  run('items=[];advance()');assert.equal(run('index'),0,'Empty playlist must not produce NaN');
  // Exercise the real MPV frontend and playlist transition together, not
  // just the helper. Unknown cleanup must preserve the current display;
  // a trusted disabled acknowledgement must restore Chromium image playback.
  const sockets=[];
  context.window.location.origin='http://127.0.0.1:8000';
  context.window.location.hash='';
  context.document.cookie='pi-player-mpv-enabled=1';
  context.sessionStorage={getItem:()=>null,removeItem(){}};
  context.history={replaceState(){}};
  context.WebSocket=class {
    constructor(){this.readyState=1;sockets.push(this);}
    send(){}
    close(){this.readyState=3;}
    message(data){this.onmessage({data:JSON.stringify(data)});}
  };
  vm.runInContext(fs.readFileSync(root+'/static/mpv-lab.js','utf8'),context);
  const flush=()=>new Promise(setImmediate);
  const priorWrites=domWrites;
  run("items=[{id:'image',asset_id:'image',asset_type:'image',duration_seconds:5,media_url:'/media/image'}];index=0;playCurrent()");
  await flush();
  assert.equal(sockets.length,1);
  sockets[0].onopen();
  sockets[0].message({state:'unknown',clean:false});
  await flush();
  assert.equal(domWrites,priorWrites,'Unverified cleanup must preserve display');
  const retry=[...timeouts.entries()].find(([,t])=>t.ms===1000);
  assert.ok(retry,'Unknown cleanup must retry');
  timeouts.delete(retry[0]);retry[1].fn();
  await flush();
  assert.equal(sockets.length,2);
  sockets[1].onopen();sockets[1].message({state:'disabled',clean:true});
  await run('mpvTransition');
  assert.equal(lastImage.src,'/media/image','Verified disabled MPV must resume Chromium image');
  assert.equal(run('mpvLab.enabled()'),false);
  // A fresh player document acknowledges only a successfully read playlist.
  const attempt='b'.repeat(32), reports=[];
  let good=false;
  const boot={
    ...context,window:{...context.window,location:{hostname:'127.0.0.1',search:'?startup_attempt='+attempt}},
    fetch:async (url,opts)=>{
      if(url==='/api/player/info')return new Promise(()=>{});
      if(url==='/api/player/report'){reports.push(JSON.parse(opts.body));return {ok:true};}
      if(url==='/api/player/playlist'){
        if(!good)throw new Error('unavailable');
        return {ok:true,json:async()=>({state:'stopped',items:[],playlist:null})};
      }
      return {ok:true,json:async()=>({})};
    }
  };
  vm.createContext(boot);vm.runInContext(fs.readFileSync(root+'/static/player.js','utf8'),boot);
  await vm.runInContext('loadPlaylist()',boot);
  await vm.runInContext('reportQueue',boot);
  assert.ok(reports.some(r=>r.event==='playlist_error'));
  assert.ok(!reports.some(r=>r.startup_attempt));
  good=true;
  await vm.runInContext('loadPlaylist()',boot);
  await vm.runInContext('reportQueue',boot);
  assert.ok(reports.some(r=>r.event==='playlist_ok'&&r.startup_attempt===attempt));
  console.log('PASS: playlist continuity, video startup, late callbacks, stale opt-in recovery and startup acknowledgement');
})().catch(e=>{console.error(e);process.exitCode=1;});
