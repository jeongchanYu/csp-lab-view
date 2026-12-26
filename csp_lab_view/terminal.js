'use strict';
const storeKey='cspTerminalV2';
const local=JSON.parse(localStorage.getItem(storeKey)||'{"pins":{},"secrets":{},"stars":{},"size":14,"palette":"night"}');
const prefs={...local,servers:[],commands:[]};
function save(){
 const {servers,commands,...settings}=prefs;
 localStorage.setItem(storeKey,JSON.stringify(settings))
}
const binding=p=>JSON.stringify([p.id,p.target,p.user,p.folder,p.conda,p.tmux]);
function applyShared(data){
 if(!data.enabled)return;
 prefs.servers=data.servers;
 prefs.commands=data.commands;
 for(const p of prefs.servers){
  p.star=!!prefs.stars[p.id];
  p.secret=prefs.secrets[binding(p)]
 }
 serverList();if(panel==='commands')showPanel(panel)
}
let revision=0;
async function publish(kind,id,value,action=value?'save':'delete'){
 try{
  const res=await fetch('/api/terminal',{method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({kind,id,action,value})});
  if(!res.ok)throw Error();
  const data=await res.json();revision++;applyShared(data);return true
 }catch{notice('공유 목록을 저장하지 못했습니다. 입력값과 서버 연결을 확인하세요.');return false}
}
async function refreshShared(){
 if(document.hidden||!parent.document.getElementById('app')?.classList.contains('sshView'))return;
 const before=revision;
 try{
  const data=await headerApi('terminal');
  if(before!==revision||!data.enabled||document.querySelector('.sorting'))return;
  const old=prefs.servers.map(({secret,star,...p})=>p);
  if(JSON.stringify(old)!==JSON.stringify(data.servers)||JSON.stringify(prefs.commands)!==JSON.stringify(data.commands))applyShared(data)
 }catch{notice('공유 목록을 새로고침하지 못했습니다.')}
}
let enabled=false,hosts=[],current=null,second=null,split='',panel='',panels=0,timer,toastTimer,master=null;
const sessions=[],mobile=matchMedia('(max-width:850px)');
function notice(message){
 $('toast').hidden=false;$('toast').textContent=message;clearTimeout(toastTimer);
 toastTimer=setTimeout(()=>$('toast').hidden=true,4800)
}
function make(tag,cls,text){
 const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e
}
function button(label,fn,title){
 const e=make('button','',label);e.type='button';e.onclick=fn;e.title=title||label;return e
}
function ask(title,body,ok='확인'){
 const d=$('dialog');
 if(d.open){notice('열려 있는 창을 먼저 닫아 주세요.');return Promise.resolve(null)}
 d.innerHTML='<form><div class="row"><h2>'+esc(title)+'</h2><button type="button" aria-label="닫기">×</button></div>'+body+'<button class="primary">'+esc(ok)+'</button></form>';
 const form=d.firstChild;
 return new Promise(resolve=>{
  let result=null;
  form.querySelector('button').onclick=()=>d.close();
  form.onsubmit=e=>{e.preventDefault();result=Object.fromEntries(new FormData(form));d.close()};
  d.onclose=()=>{d.replaceChildren();resolve(result)};
  d.showModal()
 })
}
$('dialog').onpointerdown=e=>{
 const b=e.currentTarget.getBoundingClientRect();
 if(e.clientX<b.left||e.clientX>b.right||e.clientY<b.top||e.clientY>b.bottom)e.currentTarget.close()
};
const field=(name,title,value='',attrs='')=>'<label>'+esc(title)+'<input name="'+name+'" value="'+esc(value)+'" '+attrs+'></label>';
const check=(name,label,on)=>'<label class="check"><input type="checkbox" name="'+name+'" '+(on?'checked':'')+'>'+label+'</label>';
const bytes=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
function b64(buf){
 let str='';const a=new Uint8Array(buf);
 for(let i=0;i<a.length;i+=8192)str+=String.fromCharCode(...a.subarray(i,i+8192));
 return btoa(str)
}
const utf=s=>new TextEncoder().encode(s),random=n=>crypto.getRandomValues(new Uint8Array(n));
async function encrypt(secret,id){
 const iv=random(12);
 const data=await crypto.subtle.encrypt({name:'AES-GCM',iv,additionalData:utf(id)},master,utf(secret));
 return {iv:b64(iv),data:b64(data)}
}
async function decrypt(box,id){
 const data=await crypto.subtle.decrypt({name:'AES-GCM',iv:bytes(box.iv),additionalData:utf(id)},master,bytes(box.data));
 return new TextDecoder().decode(data)
}
async function browserKey(){
 if(master)return master;
 const key=await crypto.subtle.generateKey({name:'AES-GCM',length:256},false,['encrypt','decrypt']);
 master=await new Promise((resolve,reject)=>{
  const open=indexedDB.open('csp-ssh',1);
  open.onupgradeneeded=()=>open.result.createObjectStore('keys');
  open.onerror=()=>reject(open.error);
  open.onsuccess=()=>{
   const db=open.result,tx=db.transaction('keys','readwrite'),store=tx.objectStore('keys');
   const read=store.get('local');
   read.onsuccess=()=>{if(!read.result)store.put(key,'local')};
   tx.oncomplete=()=>{db.close();resolve(read.result||key)};
   tx.onabort=()=>{db.close();reject(tx.error)}
  }
 });
 return master
}
function forget(p){
 delete prefs.secrets[binding(p)];delete p.secret;save()
}
async function credentials(p){
 if(p.secret){
  try{await browserKey();return {password:await decrypt(p.secret,binding(p)),key:''}}
  catch{notice('저장된 비밀번호를 열 수 없습니다. 다시 입력하세요.')}
 }
 const auth=await ask('SSH 연결 · '+p.name,'<p>'+esc(p.user+'@'+p.target)+'<br>메인 서버가 SSH 인증을 중계합니다. 비밀번호와 개인키는 메인 서버에 저장하지 않습니다.</p>'+
  field('password','SSH 비밀번호 또는 개인키 암호','','type="password" autocomplete="off"')+
  check('remember','이 브라우저에 비밀번호 저장 (같은 브라우저에서 재사용 가능)',false)+
  '<label>개인키 파일 (선택, 저장 안 함)<input type="file" name="key"></label>','연결');
 if(!auth)return;
 if(auth.key.size>65536)throw Error('개인키는 64 KiB까지 지원합니다.');
 const key=auth.key.size?await auth.key.text():'';
 if(!auth.password&&!key)throw Error('비밀번호나 개인키가 필요합니다.');
 if(auth.remember&&key)throw Error('개인키와 개인키 암호는 저장하지 않습니다.');
 if(auth.remember)await browserKey();
 return {key,password:auth.password,remember:!!auth.remember}
}
async function profile(p){
 if(!enabled)return notice('메인 서버에서 SSH를 활성화하세요.');
 const v=await ask(p?'접속 프로필 편집':'서버 추가',
  field('name','서버 이름',p?.name,'required maxlength="64" placeholder="server3"')+
  (hosts.length?'<label>허용된 IP 및 포트<select name="target">'+hosts.map(h=>'<option '+(h===p?.target?'selected':'')+'>'+esc(h)+'</option>').join('')+'</select></label>':
   field('host','IP 또는 호스트 이름',p?.target.split(':')[0],'required maxlength="253" placeholder="192.168.0.21" autocomplete="off"')+
   field('port','SSH 포트',p?.target.split(':')[1]||'22','required type="number" min="1" max="65535"'))+
  field('user','SSH 사용자',p?.user,'required maxlength="80" autocomplete="off"')+
  field('folder','작업 디렉터리',p?.folder,'placeholder="~/project"')+
  field('conda','Conda 환경',p?.conda,'placeholder="torch213"')+
  field('tmux','tmux 세션',p?.tmux,'placeholder="training"')+
  check('star','즐겨찾기',p?.star)+(p?.secret?check('forget','저장한 비밀번호 삭제',false):'')+
  '<p>서버와 시작 설정은 모든 사용자에게 공유됩니다. 비밀번호와 즐겨찾기는 이 브라우저에만 저장됩니다. 기존 tmux 세션은 자체 작업 환경을 유지합니다.</p>','저장');
 if(!v)return;
 if(!hosts.length){
  const host=v.host.trim().toLowerCase();
  if(host.split('.').some(part=>!/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(part))||
     (/^[0-9.]+$/.test(host)&&(host.split('.').length!==4||host.split('.').some(n=>+n>255||String(+n)!==n))))return notice('IP 또는 호스트 이름을 확인하세요.');
  v.target=host+':'+Number(v.port);delete v.host;delete v.port
 }
 if(!v.name.trim()||!v.user.trim()||[v.conda,v.tmux].some(n=>n&&!/^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,99}$/.test(n)))return notice('이름, 계정과 환경 이름을 확인하세요.');
 const id=p?.id||crypto.randomUUID(),{star,forget:clear,...value}=v;
 value.user=value.user.trim();
 if(!await publish('servers',id,value))return;
 if(p&&(clear||binding(p)!==binding({...value,id})))forget(p);
 prefs.stars[id]=!!star;save();
 const updated=prefs.servers.find(x=>x.id===id);
 if(updated){updated.star=!!star;updated.secret=prefs.secrets[binding(updated)]}
 serverList()
}
function actions(p,e){
 const items=[['새 탭으로 연결',()=>connect(p)],['프로필 편집',()=>profile(p)],['저장한 비밀번호 삭제',()=>{forget(p);serverList()}],
 ['호스트 키 지문 확인',()=>{const pin=prefs.pins[p.target];if(!pin)return notice('저장된 지문이 없습니다.');
 if(confirm(p.target+'\n'+pin+'\n서버 키가 바뀌었다면 관리자를 통해 확인하세요. 저장한 지문과 이 대상의 비밀번호를 삭제할까요?')){
  delete prefs.pins[p.target];for(const x of prefs.servers)if(x.target===p.target)forget(x);save();serverList()
 }}],['프로필 삭제',async()=>{if(confirm(p.name+' 프로필을 모든 사용자의 목록에서 삭제할까요?')&&await publish('servers',p.id))forget(p)}]];
 showMenu(e,items.map(([name])=>'<button>'+name+'</button>').join(''));
 [...menu.children].forEach((b,i)=>b.onclick=()=>{hideMenu();items[i][1]()})
}
function terminalParams(){
 return new URLSearchParams(parent.location.hash.split('?')[1]||'')
}
function serverURL(id){
 const params=new URLSearchParams(),project=terminalParams().get('project');
 if(project)params.set('project',project);
 params.set('ssh',id);
 return '/#terminal?'+params
}
parent.addEventListener('hashchange',()=>{
 if(parent.location.hash.startsWith('#terminal'))serverList()
});
function orderGrip(row,kind,item){
 const grip=button('⠿',()=>{},'드래그 또는 위아래 방향키로 공유 순서 변경');
 row.dataset.orderId=item.id;
 row.dataset.group=item.star?'star':'normal';
 grip.className='orderGrip';
 const move=(target,after)=>publish(kind,item.id,{target:target.dataset.orderId,after},'move');
 const peers=()=>[...row.parentElement.querySelectorAll('[data-group="'+row.dataset.group+'"]')];
 grip.onkeydown=e=>{
  if(e.key!=='ArrowUp'&&e.key!=='ArrowDown')return;
  e.preventDefault();
  const list=peers(),down=e.key==='ArrowDown',target=list[list.indexOf(row)+(down?1:-1)];
  if(target)move(target,down)
 };
 grip.onpointerdown=e=>{
  if(!e.isPrimary||e.button)return;
  e.preventDefault();grip.setPointerCapture(e.pointerId);
  const scroll=kind==='servers'?$('profiles'):$('contents');
  let target,after,y=e.clientY,frame;
  const clear=()=>target?.classList.remove('insertBefore','insertAfter');
  function draw(){
   const rect=scroll.getBoundingClientRect();
   if(y<rect.top+25)scroll.scrollTop-=8;
   else if(y>rect.bottom-25)scroll.scrollTop+=8;
   const list=peers(),i=list.indexOf(row);
   let j=list.findIndex(el=>{const r=el.getBoundingClientRect();return y<r.top+r.height/2});
   if(j<0)j=list.length;
   clear();after=j>i;
   target=j===i||j===i+1?null:list[after?j-1:j];
   target?.classList.add(after?'insertAfter':'insertBefore');
   frame=requestAnimationFrame(draw)
  }
  row.classList.add('sorting');
  grip.onpointermove=event=>{y=event.clientY;if(!frame)draw()};
  grip.onpointerup=event=>{
   if(frame){cancelAnimationFrame(frame);y=event.clientY;draw()}
   if(target)move(target,after)
  };
  grip.onlostpointercapture=()=>{
   cancelAnimationFrame(frame);clear();row.classList.remove('sorting');
   grip.onpointermove=grip.onpointerup=null
  }
 };
 return grip
}
function serverList(){
 const area=$('profiles');area.replaceChildren();
 const q=$('query').value.toLowerCase();
 for(const p of [...prefs.servers].sort((a,b)=>Number(b.star)-Number(a.star))){
  if(![p.name,p.target,p.user].join(' ').toLowerCase().includes(q))continue;
  const live=sessions.some(s=>s.id===p.id&&s.ready);
  const row=make('div','profile'+(live?' inUse':''));
  const star=button(p.star?'★':'☆',()=>{p.star=!p.star;prefs.stars[p.id]=p.star;save();serverList()},'즐겨찾기');
  const name=make('a','profileName');
  name.href=serverURL(p.id);name.target='_blank';name.rel='noopener';
  name.title=p.name+' 연결 · 휠 클릭으로 새 브라우저 탭에서 열기';
  name.onclick=e=>{
   if(e.button||e.ctrlKey||e.metaKey||e.shiftKey||e.altKey)return;
   e.preventDefault();connect(p)
  };
  name.innerHTML='<b>'+(live?'<span class="online">● </span>':'')+esc(p.name)+'</b><small>'+esc(p.user+'@'+p.target)+'</small>';
  const more=button('⋮',()=>actions(p,more),'프로필 메뉴');
  row.oncontextmenu=e=>{e.preventDefault();actions(p,more)};row.append(orderGrip(row,'servers',p),star,name,more);area.append(row)
 }
 if(!area.children.length)area.append(make('p','',q?'검색 결과가 없습니다.':'서버를 추가하고 이름을 눌러 연결하세요.'))
}
$('query').oninput=serverList;
$('add').onclick=$('begin').onclick=()=>profile();
$('collapse').onclick=()=>$('workspace').classList.toggle('fold');
function drag(bar,update){
 bar.onpointerdown=e=>{
  if(e.button)return;
  bar.setPointerCapture(e.pointerId);e.preventDefault();
  bar.onpointermove=update;bar.onlostpointercapture=()=>bar.onpointermove=null
 }
}
drag($('divider'),e=>document.body.style.setProperty('--side',Math.max(180,Math.min(innerWidth*.55,e.clientX))+'px'));
const palettes={night:{background:'#10131c',foreground:'#e4e8f2',cursor:'#e6779d'},light:{background:'#faf9f7',foreground:'#242632',cursor:'#852135'},black:{background:'#000000',foreground:'#c6efc8',cursor:'#86efac'}};
function fit(s){
 if(!s.pane.hidden&&s.screen.clientWidth>60&&s.screen.clientHeight>40)s.fit.fit()
}
const send=(s,op,extra={})=>{if(s.socket.readyState===WebSocket.OPEN)s.socket.send(JSON.stringify({op,...extra}))};
function rpc(s,op,data={}){
 return new Promise((resolve,reject)=>{
  if(!s?.ready)return reject(Error('SSH 연결이 필요합니다.'));
  const id=++s.seq;
  s.requests.set(id,{resolve,reject});send(s,op,{id,...data})
 })
}
function chooseTab(s){
 if(s===current)return s.term.focus();
 if(split)second=current;
 current=s;render();s.term.focus()
}
function cycleTerminalTab(e){
 if(!e.ctrlKey||e.altKey||e.metaKey||e.isComposing||sessions.length<2||!app?.classList.contains('sshView'))return;
 const step=e.key==='Tab'?(e.shiftKey?-1:1):
  e.shiftKey&&e.key==='ArrowRight'?1:e.shiftKey&&e.key==='ArrowLeft'?-1:0;
 if(!step||document.querySelector('dialog[open],:popover-open')||parent.document.querySelector('dialog[open],:popover-open'))return;
 if(e.target.closest?.('input,textarea,select,[contenteditable]')&&!e.target.closest('.xterm'))return;
 const index=sessions.indexOf(current);
 if(index<0)return;
 e.preventDefault();e.stopImmediatePropagation();
 chooseTab(sessions[(index+step+sessions.length)%sessions.length])
}
window.addEventListener('keydown',cycleTerminalTab,true);
if(parent!==window){
 parent.addEventListener('keydown',cycleTerminalTab,true);
 window.addEventListener('pagehide',()=>parent.removeEventListener('keydown',cycleTerminalTab,true))
}
function remove(s){
 s.endDrag?.();s.socket.close();s.observer.disconnect();s.term.dispose();s.pane.remove();
 sessions.splice(sessions.indexOf(s),1);
 if(current===s)current=second||sessions.at(-1);
 if(second===s||second===current)second=null;
 if(!second)split='';render()
}
const splitter=make('div','splitter');
let ratio=50;
drag(splitter,e=>{
 const b=$('panes').getBoundingClientRect();
 ratio=Math.min(80,Math.max(20,100*(split==='horizontal'?(e.clientY-b.top)/b.height:(e.clientX-b.left)/b.width)));
 layout()
});
function layout(){
 const show=sessions.filter(s=>s===current||s===second);
 $('panes').classList.toggle('stacked',split==='horizontal');
 splitter.hidden=!split;
 for(const s of sessions){
  const i=show.indexOf(s);
  s.pane.hidden=i<0;s.pane.classList.toggle('active',s===current);
  syncOutput(s);
  s.pane.style.order=String(i*2);s.pane.style.flex=String(i?100-ratio:ratio);
  s.reconnect.hidden=s.ready||s.state==='연결 중'
 }
 splitter.style.order='1';
 $('status').textContent=current?current.target+(current.ready?'':' · '+current.state):'대기 중';
 dimensions()
}
function dimensions(){$('dimensions').textContent=current?current.term.cols+' × '+current.term.rows:''}
function render(){
 serverList();
 $('tabs').replaceChildren();$('empty').hidden=!!current;$('panes').hidden=!current;
 for(const s of sessions){
  const tab=make('div','tab'+(s===current?' active':''));
  const name=button((s.ready?'● ':'○ ')+s.name,()=>chooseTab(s),'더블클릭으로 이름 변경 · Ctrl + Shift + ← / → 탭 전환');
  name.ondblclick=()=>{const n=prompt('탭 이름',s.name);if(n?.trim()){s.name=n.trim();render()}};
  tab.append(name,s.reconnect,button('×',()=>remove(s),'연결 닫기'));tab.draggable=true;
  tab.onmousedown=e=>{if(e.button===1)e.preventDefault()};
  tab.onauxclick=e=>{if(e.button===1){e.preventDefault();remove(s)}};
  tab.ondragstart=e=>e.dataTransfer.setData('application/x-csp-tab',String(sessions.indexOf(s)));
  tab.ondragover=e=>e.preventDefault();
  tab.ondrop=e=>{e.preventDefault();const k=e.dataTransfer.getData('application/x-csp-tab');if(!k)return;
   const idx=sessions.indexOf(s);sessions.splice(idx,0,...sessions.splice(+k,1));render()};
  $('tabs').append(tab)
 }
 layout();$('tabs').querySelector('.active')?.scrollIntoView({block:'nearest',inline:'nearest'});showPanel(panel)
}
$('panes').append(splitter);
for(const key of ['vertical','horizontal','single'])$(key).onclick=()=>{
 if(key==='single'){second=null;split=''}
 else{
  if(sessions.length<2)return notice('두 개 이상의 연결 탭을 열어 주세요.');
  second=second||sessions.find(s=>s!==current);split=key;ratio=50
 }
 layout()
};
$('newTab').onclick=()=>{
 if(current)return connect(prefs.servers.find(p=>p.id===current.id));
 $('workspace').classList.remove('fold');if(!prefs.servers.length)profile()
};
function connect(p){
 if(!enabled||!p||(hosts.length&&!hosts.includes(p.target)))return notice('허용된 서버 목록에서 프로필 주소를 확인하세요.');
 p={...p};
 if(!crypto.subtle)return notice('인증서를 신뢰 등록하고 HTTPS로 접속하세요.');
 if(mobile.matches)$('workspace').classList.add('fold');
 const pane=make('div','pane'),screen=make('div','screen');
 const term=new Terminal({fontSize:prefs.size,fontFamily:'Consolas, "Liberation Mono", monospace',cursorBlink:true,scrollback:5000,theme:palettes[prefs.palette]});
 const fitAddon=new FitAddon.FitAddon();term.loadAddon(fitAddon);
 const s={id:p.id,name:p.name,target:p.target,tmux:!!p.tmux,state:'연결 중',pane,screen,term,fit:fitAddon,seq:0,requests:new Map()};
 s.reconnect=button('재접속',()=>{remove(s);connect(prefs.servers.find(x=>x.id===s.id))});
 const copy=async()=>{
  const text=term.getSelection();
  if(!text)return notice('복사할 내용을 먼저 선택하세요.');
  try{await navigator.clipboard.writeText(text)}
  catch{notice('복사하려면 브라우저에서 클립보드 쓰기를 허용하세요.')}
 };
 const canPaste=()=>s.ready&&current===s&&sessions.includes(s)&&app.classList.contains('sshView');
 const paste=async()=>{
  if(!canPaste())return;
  term.focus();
  let text;
  try{ text=await navigator.clipboard.readText() }
  catch{
   if(!canPaste())return;
   const result=await ask('터미널에 붙여넣기',
    '<p>브라우저가 클립보드 읽기를 허용하지 않았습니다. 아래에 Ctrl + V로 붙여넣으세요. 터미널에서는 Ctrl + Shift + V를 바로 사용할 수 있습니다.</p>'+
    '<textarea name="text" rows="5" required autofocus autocomplete="off" spellcheck="false" aria-label="붙여넣을 내용"></textarea>','붙여넣기');
   if(!result)return;
   text=result.text
  }
  if(canPaste()){term.paste(text);term.focus()}
 };
 screen.addEventListener('mousedown',e=>{
  if(e.button!==0)return;
  const finish=up=>{
   if(up.button!==0)return;
   cleanup();
   if((up.clientX!==e.clientX||up.clientY!==e.clientY)&&term.hasSelection())copy()
  };
  function cleanup(){
   window.removeEventListener('mouseup',finish,true);
   window.removeEventListener('blur',cleanup);
   s.endDrag=null
  }
  s.endDrag?.();s.endDrag=cleanup;
  window.addEventListener('mouseup',finish,true);
  window.addEventListener('blur',cleanup)
 },true);
 screen.addEventListener('contextmenu',e=>{
  e.preventDefault();e.stopPropagation();paste()
 },true);
 pane.append(screen);$('panes').append(pane);screen.style.background=term.options.theme.background;
 screen.onpointerdown=()=>{if(current!==s)chooseTab(s)};
 sessions.push(s);if(split)second=current;current=s;
 term.open(screen);
 s.observer=new ResizeObserver(()=>fit(s));s.observer.observe(screen);
 const socket=s.socket=new WebSocket('wss://'+location.host+'/api/terminal/ws');
 socket.binaryType='arraybuffer';
 term.attachCustomKeyEventHandler(e=>{
  // Let the browser deliver a trusted paste event to xterm, even without clipboard-read.
  if(e.ctrlKey&&e.shiftKey&&e.code==='KeyV')return false;
  if(e.ctrlKey&&e.shiftKey&&e.code==='KeyC'){
   e.preventDefault();if(e.type==='keydown')copy();return false
  }
  return true
 });
 term.onResize(({cols,rows})=>{dimensions();if(s.ready)send(s,'resize',{cols,rows})});
 term.onData(data=>{
  if(!s.ready)return;
  for(let i=0;i<data.length;){
   let end=Math.min(data.length,i+24000);
   if(end<data.length&&/[\uD800-\uDBFF]/.test(data[end-1]))end--;
   send(s,'input',{data:data.slice(i,end)});i=end
  }
 });
 socket.onopen=()=>send(s,'open',{target:s.target});
 let secret=null;
 socket.onmessage=async e=>{
  if(typeof e.data!=='string'){term.write(new Uint8Array(e.data));return}
  const msg=JSON.parse(e.data);
  try{
   if(msg.type==='host'){
    const prior=prefs.pins[s.target];
    if(prior&&prior!==msg.pin)throw Error('호스트 키가 변경되어 연결을 중단했습니다. 서버 관리자와 지문을 대조하세요.');
    if(!prior){
     if(!confirm(s.target+' · '+msg.algorithm+'\n'+msg.pin+'\n서버 관리자에게 확인한 지문과 일치하면 승인하세요.'))return socket.close();
     prefs.pins[s.target]=msg.pin;save()
    }
    const auth=await credentials(p);
    if(!auth||socket.readyState!==1||prefs.pins[p.target]!==msg.pin)return socket.close();
    if(auth.remember)secret=await encrypt(auth.password,binding(p));
    s.visible=workspaceVisible()&&!s.pane.hidden;
    send(s,'login',{visible:s.visible,user:p.user,password:auth.password,key:auth.key,pin:msg.pin,folder:p.folder,conda:p.conda,tmux:p.tmux,cols:term.cols,rows:term.rows})
   }else if(msg.type==='ready'){
    const original=prefs.servers.find(x=>binding(x)===binding(p));
    if(secret&&master&&original){prefs.secrets[binding(p)]=original.secret=secret;secret=null;save()}
    s.ready=true;s.state='연결됨';render();fit(s);
    if(s===current)term.focus()
   }else if(msg.type==='truncated'){
    // Queue the clear between old output and the retained bytes. Keep the alternate
    // buffer and input modes intact, including tmux mouse and paste handling.
    term.clearSelection();
    term.write(new TextEncoder().encode('\x18\x1b[0m\x1b[?6l\x1b[r\x1b[H\x1b[2J'),()=>term.scrollToBottom());
    notice(s.name+' · 이전 출력 '+msg.count.toLocaleString()+'바이트 생략 · 화면 초기화');
   }else if(msg.type==='reply'){
    const request=s.requests.get(msg.id);s.requests.delete(msg.id);
    if(request){if(msg.error)request.reject(Error(msg.error));else request.resolve(msg)}
   }else if(msg.type==='expired'){s.ready=false;parent.location.reload()}
   else if(msg.type==='error')throw Error(msg.error)
  }catch(err){s.reason=err.message;socket.close()}
 };
 socket.onclose=()=>{
  secret=null;
  for(const r of s.requests.values())r.reject(Error('SSH 연결 종료'));
  s.requests.clear();
  if(!sessions.includes(s))return;
  s.state=s.reason||'연결 종료';s.ready=false;
  term.writeln('\r\n['+s.state+']');render()
 };
 render()
}
$('settings').onclick=async()=>{
 const data=await ask('터미널 설정',field('size','글자 크기 (px)',prefs.size,'type="number" min="10" max="32" required')+
 '<label>화면 색상<select name="palette">'+Object.entries({night:'미드나이트',light:'화이트',black:'그린'}).map(([key,name])=>'<option value="'+key+'" '+(prefs.palette===key?'selected':'')+'>'+name+'</option>').join('')+'</select></label>','적용');
 if(!data)return;
 prefs.size=Number(data.size);prefs.palette=data.palette;save();
 for(const s of sessions){
  s.term.options.fontSize=prefs.size;s.term.options.theme=palettes[prefs.palette];s.screen.style.background=palettes[prefs.palette].background;fit(s)
 }
};
const app=parent.document.getElementById('app');
paths.restore='M9 3V9H3M15 3V9H21M9 21V15H3M15 21V15H21';
function fullState(){
 const on=app?.classList.contains('sshMax');
 $('full').title=on?'원래 크기로':'전체 화면';
 $('full').innerHTML=icon(on?'restore':'expand')
}
$('full').onclick=()=>{app?.classList.toggle('sshMax');fullState()};
function workspaceVisible(){
 return !document.hidden&&!!app?.classList.contains('sshView')
}
function syncOutput(s){
 const visible=workspaceVisible()&&!s.pane.hidden;
 if(!s.ready||visible===s.visible)return;
 s.visible=visible;
 send(s,'visibility',{visible,redraw:visible&&(s.tmux||s.term.buffer.active.type==='alternate')})
}
let wasVisible=workspaceVisible();
function syncWorkspace(){
 const visible=workspaceVisible();
 if(visible===wasVisible)return;
 wasVisible=visible;
 for(const s of sessions)syncOutput(s);
 if(panel==='gpu'){
  if(visible)showPanel('gpu');
  else{clearTimeout(timer);panels++}
 }
}
document.addEventListener('visibilitychange',syncWorkspace);
if(app)new MutationObserver(()=>{fullState();syncWorkspace()}).observe(app,{attributes:true,attributeFilter:['class']});
fullState();
function commands(area){
 async function edit(c){
  const v=await ask('명령어 즐겨찾기',field('name','이름',c?.name,'required maxlength="80"')+
   '<label>명령어<textarea name="text" rows="4" required maxlength="16384">'+esc(c?.text||'')+'</textarea></label><p>명령어는 모든 사용자에게 공유됩니다. 비밀번호나 토큰을 넣지 마세요.</p>','저장');
  if(v)await publish('commands',c?.id||crypto.randomUUID(),v)
 }
 area.append(button('＋ 명령어 추가',()=>edit()));
 for(const c of prefs.commands){
  const item=make('div','item');
  item.append(orderGrip(item,'commands',c),make('b','',c.name),make('pre','',c.text),button('입력',()=>{
   if(!current?.ready)return notice('SSH에 연결하세요.');
   if(/[\r\n\x00-\x1f]/.test(c.text)&&!confirm('여러 줄이나 제어 문자가 있으면 바로 실행될 수 있습니다. 입력할까요?'))return;
   current.term.paste(c.text);current.term.focus()
  }),button('실행',()=>{
   if(!current?.ready)return notice('SSH에 연결하세요.');
   current.term.paste(c.text.replace(/[\r\n]+$/,''));
   send(current,'input',{data:'\r'});current.term.focus()
  }),button('수정',()=>edit(c)),button('삭제',()=>{if(confirm('모든 사용자의 목록에서 명령어를 삭제할까요?'))publish('commands',c.id)}));
  area.append(item)
 }
}
async function monitor(area,token){
 if(!workspaceVisible()||token!==panels)return;
 if(!sessions.some(s=>s.ready))return area.textContent='연결된 서버가 없습니다.';
 const unique=new Map(sessions.filter(s=>s.ready).map(s=>[s.target,s]));
 area.replaceChildren(make('small','','연결된 서버 · 10초마다 갱신'));
 await Promise.all([...unique.values()].map(async s=>{
  const box=make('div','item');box.append(make('b','',s.name));area.append(box);
  try{
   const result=await rpc(s,'gpu');
   for(const [i,name,load,used,total,heat] of result.gpus){
    const card=make('div','gpuStats');
    card.append(make('p','',i+' · '+name+(Number.isFinite(Number(heat))?' · '+heat+'°C':'')));
    const meter=(label,value,max,cls,caption)=>{
     const valid=value?.trim()&&max>0&&Number.isFinite(+max)&&+value>=0&&+value<=max;
     const row=make('small','row');
     row.append(make('span','grow',label),make('b','',valid?Math.round(value/max*100)+'%':'—'));
     card.append(row);
     if(!valid)return;
     const bar=make('progress',cls);
     bar.max=max;bar.value=value;bar.setAttribute('aria-label','GPU '+i+' '+label);
     card.append(bar);
     if(caption)card.append(make('small','capacity',caption))
    };
    meter('사용률',load,100,'compute');
    meter('메모리',used,+total,'memory',used+' / '+total+' MiB');
    box.append(card)
   }
  }catch(err){box.append(make('p','',err.message))}
 }));
 if(token===panels)timer=setTimeout(()=>monitor(area,token),10000)
}
async function editRemote(s,path){
 const d=$('fileEditor'),input=$('remoteText'),status=$('editStatus'),saveBtn=$('saveRemote');
 if(d.open||s.editLoading)return;
 s.editLoading=true;
 const file=(action,extra={})=>rpc(s,'file',{action,path,...extra});
 let snapshot;
 try{snapshot=await file('editRead')}
 catch(err){notice(err.message);return}
 finally{s.editLoading=false}
 if(!s.ready||s!==current||!workspaceVisible())return;
 const original=new TextDecoder().decode(bytes(snapshot.content));
 const newline=original.match(/\r\n|\r|\n/)?.[0]||'\n';
 const bom=snapshot.content.startsWith('77u/');
 $('editPath').textContent=s.name+' · '+path;
 input.value=original;
 let saved=input.value,writing=false;
 const dirty=()=>input.value!==saved;
 function update(){
  saveBtn.disabled=writing||!dirty();
  status.textContent=dirty()?'수정됨':'UTF-8 · '+(newline==='\r\n'?'CRLF':newline==='\r'?'CR':'LF')
 }
 function close(){
  if(!writing&&(!dirty()||confirm('저장하지 않은 변경 사항을 버릴까요?')))d.close()
 }
 $('closeRemote').onclick=close;
 d.oncancel=e=>{e.preventDefault();close()};
 d.onpointerdown=e=>{
  const b=d.getBoundingClientRect();
  if(e.target===d&&(e.clientX<b.left||e.clientX>b.right||e.clientY<b.top||e.clientY>b.bottom))close()
 };
 d.onclose=()=>{
  input.value='';input.oninput=input.onkeydown=d.oncancel=d.onpointerdown=saveBtn.onclick=$('closeRemote').onclick=null;
  if(panel==='files'&&current===s&&s.ready)showPanel('files')
 };
 input.oninput=update;
 input.onkeydown=e=>{
  if((e.ctrlKey||e.metaKey)&&e.code==='KeyS'){e.preventDefault();saveBtn.click()}
  if(e.key==='Tab'&&!e.shiftKey&&!e.ctrlKey&&!e.altKey){e.preventDefault();input.setRangeText('    ',input.selectionStart,input.selectionEnd,'end');update()}
 };
 saveBtn.onclick=async()=>{
  if(writing||!dirty())return;
  const text=input.value,data=utf((bom?'\uFEFF':'')+text.replace(/\n/g,newline));
  if(data.length>1048576){status.textContent='1 MiB를 초과해 저장할 수 없습니다.';return}
  writing=true;saveBtn.disabled=true;status.textContent='저장 중…';
  try{
   const result=await file('editSave',{content:b64(data),version:snapshot.version});
   snapshot.version=result.version;saved=text;
   status.textContent=dirty()?'수정됨':'저장 완료'
  }catch(err){status.textContent=err.message}
  finally{writing=false;saveBtn.disabled=!dirty()}
 };
 update();d.showModal();input.focus()
}
function pathBar(path,reload){
 const bar=make('div','sftpPath'),form=make('form'),field=make('input'),go=make('button','primary','이동');
 field.value=path;field.placeholder='/home 또는 ~/project';
 field.setAttribute('aria-label','SFTP 경로');field.autocomplete='off';field.spellcheck=false;
 field.setAttribute('autocapitalize','off');
 field.onkeydown=e=>{if(e.key==='Escape'){field.value=path;field.select()}};
 form.onsubmit=e=>{
  e.preventDefault();
  const p=field.value;
  if(!p)return;
  if(p==='~'||p.startsWith('~/'))reload('.'+p.slice(1));
  else if(p==='home'||p.startsWith('home/'))reload('/'+p);
  else reload(p.startsWith('/')?p:path.replace(/\/$/,'')+'/'+p)
 };
 form.append(field,go);
 const nav=make('nav');nav.setAttribute('aria-label','폴더별 이동');
 const crumb=(label,target)=>{
  const item=make('span','pathPart');
  if(nav.childElementCount>1){
   const separator=make('span','','/');
   separator.setAttribute('aria-hidden','true');
   item.append(separator)
  }
  item.append(button(label,()=>reload(target),target));
  nav.append(item)
 };
 crumb('/','/');
 let target='';
 for(const part of path.split('/').filter(Boolean)){
  target+='/'+part;
  crumb(part,target)
 }
 nav.lastElementChild.lastElementChild.setAttribute('aria-current','location');
 bar.append(form,nav);
 return bar
}
async function files(area,s,path){
 const file=(action,extra={})=>rpc(s,'file',{action,...extra});
 if(area.hasAttribute('aria-busy'))return;
 const reload=p=>{if(area.isConnected)files(area,s,p)};
 if(!area.firstChild)area.append(pathBar(s.path||'',reload));
 area.setAttribute('aria-busy','true');
 const status=make('small','','디렉터리 조회 중…');
 area.firstChild.after(status);
 try{
  const dir=await file('list',{path});
  if(!area.isConnected)return;
  s.path=dir.path;
  const join=n=>dir.path.replace(/\/$/,'')+'/'+n;
  const controls=make('div','row'),progress=make('small'),picker=make('input');
  picker.type='file';picker.hidden=true;
  const transfer=async (name,blob)=>{
   if(s.transferring)return notice('이 탭에서 파일을 전송하고 있습니다.');
   s.transferring=true;
   let opened=false;
   try{
    const limit=128*1024*1024;
    if(blob?.size>limit)throw Error('파일당 128 MiB까지 지원합니다.');
    const {size}=await file(blob?'upload':'download',{path:join(name)});opened=true;
    if(size>limit)throw Error('파일당 128 MiB까지 지원합니다.');
    let done=0,total=blob?.size??size,parts=[];
    while(done<total){
     if(blob){
      const buf=await blob.slice(done,done+65536).arrayBuffer();
      await file('write',{chunk:b64(buf)});done+=buf.byteLength
     }else{
      const data=bytes((await file('read')).chunk);
      if(!data.length)throw Error('원격 파일이 변경되었습니다.');
      parts.push(data);done+=data.length
     }
     progress.textContent=name+' · '+Math.round(100*done/total)+'%'
    }
    await file('end');opened=false;
    if(blob)reload(dir.path);
    else{
     const a=document.createElement('a');a.href=URL.createObjectURL(new Blob(parts));a.download=name;a.click();
     setTimeout(()=>URL.revokeObjectURL(a.href),30000)
    }
    notice('전송 완료 · '+name)
   }catch(err){notice(err.message)}
   finally{if(opened)await file('end').catch(()=>{});s.transferring=false}
  };
  picker.onchange=()=>{const f=picker.files[0];if(f)transfer(f.name,f)};
  controls.append(button('↑ 상위',()=>reload(join('..'))),button('새로고침',()=>reload(dir.path)),button('업로드',()=>picker.click()),button('폴더 추가',async()=>{
   const name=prompt('새 폴더 이름');
   if(!name||name.includes('/')||['.','..'].includes(name))return;
   try{await file('mkdir',{path:join(name)});reload(dir.path)}catch(err){notice(err.message)}
  }),picker);
  area.replaceChildren(pathBar(dir.path,reload),controls,progress);
  $('contents').scrollTop=0;
  for(const [name,folder,size] of dir.items.sort((a,b)=>Number(b[1])-Number(a[1])||a[0].localeCompare(b[0]))){
   const link=button((folder?'▸  ':'↓  ')+name,()=>folder?reload(join(name)):transfer(name),folder?name:name+' · '+size+' bytes');
   link.className='file';
   const row=make('div','sftpEntry');row.append(link);
   if(!folder&&size<=1048576)row.append(button('편집',()=>editRemote(s,join(name)),name+' 편집'));
   area.append(row)
  }
 }catch(err){
  notice(err.message);
  const input=area.querySelector('.sftpPath input');
  if(input&&area.isConnected){input.focus();input.select()}
 }finally{status.remove();area.removeAttribute('aria-busy')}
}
const drawer=$('drawer'),grip=$('drawerGrip');
const widthKey=()=> 'cspTerminalWidth:'+panel+(mobile.matches?':mobile':'');
function restoreWidth(){
 const saved=Number(localStorage.getItem(widthKey()));
 if(saved>0)drawer.style.setProperty('--drawer-width',saved+'px');
 else drawer.style.removeProperty('--drawer-width')
}
function resizeDrawer(width){
 drawer.style.setProperty('--drawer-width',Math.max(200,Math.round(width))+'px')
}
function rememberWidth(){
 if(panel&&drawer.offsetWidth)localStorage.setItem(widthKey(),drawer.offsetWidth)
}
grip.onpointerdown=e=>{
 if(e.button||!e.isPrimary)return;
 e.preventDefault();grip.setPointerCapture(e.pointerId);
 const start=drawer.offsetWidth;
 grip.onpointermove=move=>{
  if(move.pointerId===e.pointerId)resizeDrawer(start+e.clientX-move.clientX)
 };
 grip.onlostpointercapture=()=>{grip.onpointermove=null;rememberWidth()}
};
function resetWidth(){localStorage.removeItem(widthKey());restoreWidth()}
grip.ondblclick=resetWidth;
grip.onkeydown=e=>{
 if(e.key==='Enter'||e.key===' '){e.preventDefault();resetWidth();return}
 if(!['ArrowLeft','ArrowRight'].includes(e.key))return;
 e.preventDefault();resizeDrawer(drawer.offsetWidth+(e.key==='ArrowLeft'?16:-16));rememberWidth()
};
mobile.addEventListener('change',restoreWidth);
function showPanel(key){
 panel=key;clearTimeout(timer);panels++;
 drawer.hidden=!key;if(key)restoreWidth();
 document.querySelectorAll('[data-panel]').forEach(b=>b.classList.toggle('selected',b.dataset.panel===key));
 const area=make('div');$('contents').replaceChildren(area);
 if(!key)return;
 $('drawerTitle').textContent=({commands:'명령어 즐겨찾기',gpu:'GPU 모니터',files:'SFTP · '+(current?.name||'')})[key];
 if(key==='commands')commands(area);
 if(key==='gpu')monitor(area,panels);
 if(key==='files'){if(current?.ready)files(area,current,current.path);else area.textContent='서버에 연결한 뒤 사용할 수 있습니다.'}
}
$('dismiss').onclick=()=>showPanel('');
for(const b of document.querySelectorAll('[data-panel]'))b.onclick=()=>showPanel(panel===b.dataset.panel?'':b.dataset.panel);
$('closeSide').onclick=()=>$('workspace').classList.add('fold');
window.addEventListener('pagehide',()=>{
 master=null;
 if(current)sessionStorage.lastTerminal=current.id;
 else sessionStorage.removeItem('lastTerminal');
 for(const s of sessions)s.socket.close()
});
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload()});
window.addEventListener('beforeunload',e=>{if(sessions.some(s=>s.ready)){e.preventDefault();e.returnValue=true}});
$('adminLink').hidden=false;
$('workspace').classList.toggle('fold',mobile.matches);
window.addEventListener('storage',e=>{
 if(e.key!==storeKey||!e.newValue)return;
 Object.assign(prefs,JSON.parse(e.newValue));
 applyShared({...prefs,enabled:true})
});
async function init(){
 const config=await headerApi('terminal');
 hosts=config.hosts;enabled=config.enabled;
 $('add').disabled=$('newTab').disabled=!enabled;
 $('begin').hidden=!enabled;
 if(enabled){
  $('welcome').textContent='왼쪽에서 서버를 선택하세요. 새 탭을 열어 여러 세션을 함께 사용할 수 있습니다.';
  applyShared(config);setInterval(refreshShared,5000);
  const requested=terminalParams().get('ssh');
  if(requested){
   const selected=prefs.servers.find(p=>p.id===requested);
   if(selected)connect(selected);
   else notice('해당 SSH 서버를 찾을 수 없습니다.')
  }
  const last=prefs.servers.find(p=>p.id===sessionStorage.lastTerminal);
  if(last&&(!hosts.length||hosts.includes(last.target)))$('empty').append(button(last.name+' 재접속',()=>connect(last)))
 }else{
  $('welcome').textContent='SSH가 꺼져 있습니다. 메인 서버에서 HTTPS와 --terminal 옵션을 켜세요.';
  $('help').hidden=false;
  $('help').textContent='python -m pip install --upgrade "csp-lab-view[terminal] @ git+https://github.com/jeongchanYu/csp-lab-view.git"\n\n예시 · 실제 웹 서버 IP와 포트로 바꾸세요.\npython -m csp_lab_view --start --https 192.168.0.20 --port 5001 --terminal'
 }
 async function poll(){
  try{await checkNotices();$('live').textContent='실시간 연결'}catch{$('live').textContent='재연결 중'}
  setTimeout(poll,5000)
 }
 if(parent===window)poll()
}
init().catch(()=>{$('welcome').textContent='로그인 상태와 서버 연결을 확인하세요.'})
