const $=id=>document.getElementById(id),esc=s=>String(s).replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';');
const paths={code:'M7 7l-5 5 5 5M17 7l5 5-5 5M14 4l-4 16',folder:'M3 6Q3 4 5 4H10L13 7H20Q22 7 22 9V18Q22 20 20 20H5Q3 20 3 18Z',plus:'M5 12H19M12 5V19',exit:'M10 4H4V20H10M9 12H22L17 7M22 12L17 17',search:'M18 10A7.5 7.5 0 1 1 3 10A7.5 7.5 0 1 1 18 10M16 16L22 22',sort:'M4 5H16M4 10H13M4 15H10M18 9V21L14 17M18 21L22 17',reset:'M4 10A8 8 0 1 1 5 17M4 4V10H10',expand:'M4 9V4H9M15 4H20V9M4 15V20H9M15 20H20V15',download:'M4 16V21H20V16M12 3V16L7 11M12 16L17 11',close:'M5 5L19 19M5 19L19 5',one:'M3 4H21V20H3Z',two:'M3 4H10V20H3ZM14 4H21V20H14Z',three:'M3 4H7V20H3ZM10 4H14V20H10ZM17 4H21V20H17Z'};
function icon(k){return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="'+paths[k]+'"/></svg>'}
const adminPage=!!document.querySelector('header[data-admin]');
document.querySelector('header').innerHTML='<div class="brand"></div><a id="adminLink" class="headerLink" href="/admin" hidden><i data-i="settings"></i>관리</a><div class="sep"></div><a href="/" id="adminBack" class="headerLink" hidden><i data-i="folder"></i>프로젝트 목록</a><button id="back" hidden><i data-i="folder"></i><span>프로젝트 목록</span></button><button id="project" hidden></button><a hidden id="terminalLink" href="/terminal" class="headerLink" title="SSH 터미널"><i data-i="terminal"></i>SSH</a><div class="grow"></div><div class="live" id="live">연결됨</div><div class="sep"></div><button hidden id="connect" class="main"><i data-i="code"></i><span>학습 서버 연결</span></button><button id="fontSize" title="글자 크기">가<span>↕</span></button><button id="bell" aria-label="알림"></button><button id="theme"></button><button id="logout"><i data-i="exit"></i>로그아웃</button>';
$('adminBack').hidden=!adminPage;
paths.terminal='M3 4H21V20H3ZM7 9L10 12L7 15M13 15H17';
paths.settings='M19.53 9.98L21.85 10.26L21.85 13.74L19.53 14.02L18.75 15.90L20.19 17.74L17.74 20.19L15.90 18.75L14.02 19.53L13.74 21.85L10.26 21.85L9.98 19.53L8.10 18.75L6.26 20.19L3.81 17.74L5.25 15.90L4.47 14.02L2.15 13.74L2.15 10.26L4.47 9.98L5.25 8.10L3.81 6.26L6.26 3.81L8.10 5.25L9.98 4.47L10.26 2.15L13.74 2.15L14.02 4.47L15.90 5.25L17.74 3.81L20.19 6.26L18.75 8.10Z M15.5 12a3.5 3.5 0 1 1-7 0a3.5 3.5 0 1 1 7 0';
for(let el of document.querySelectorAll('.brand')){el.innerHTML='<a href="" class="logo"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 36 36"><rect x="0.5" y="0.5" width="35" height="35" rx="8" stroke="#dedee4" fill="white"/><g fill="none" stroke-linejoin="round" stroke-linecap="round" stroke-width="2.8"><path d="M4 18H32" stroke="#da3045"/><path d="M11 6L25 30" stroke="#2876dd"/><path d="M11 30L25 6" stroke="#15a16b"/></g></svg><span>CSP Lab View</span></a>';el.firstChild.onclick=e=>{if(!e.ctrlKey&&!e.metaKey&&!e.shiftKey&&!e.altKey){e.preventDefault();location.reload()}}}
function syncLogoLinks(){
 for(const link of document.querySelectorAll('.brand .logo'))link.href=location.href
}
function replaceRoute(url){
 history.replaceState(null,'',url);
 syncLogoLinks()
}
syncLogoLinks();
window.addEventListener('hashchange',syncLogoLinks);
window.addEventListener('pageshow',syncLogoLinks);
paths.pin='M8 3H16L15 11L19 15H5L9 11ZM12 15V22';paths.bell='M5 10a7 7 0 0 1 14 0v4l2 3H3l2-3ZM10 21H14';
Object.assign(paths,{moon:'M21 14A9 9 0 0 1 10 3A9 9 0 1 0 21 14Z',sun:'M17 12A5 5 0 1 1 7 12A5 5 0 1 1 17 12M12 2V4M12 20V22M2 12H4M20 12H22M5 5L6 6M18 18L19 19M5 19L6 18M18 6L19 5',eye:'M2 12Q12 -3 22 12Q12 27 2 12ZM15 12A3 3 0 1 1 9 12A3 3 0 1 1 15 12',filter:'M3 5H21L14 13V19L10 21V13Z',edit:'M4 16L17 3L21 7L8 20L3 21ZM14 6L18 10',sliders:'M3 6H9M13 6H21M3 12H14M18 12H21M3 18H6M10 18H21M10 4V8M17 10V14M8 16V20',grip:'M8 5H9M15 5H16M8 12H9M15 12H16M8 19H9M15 19H16',cube:'M12 2L22 7V17L12 22L2 17V7ZM2 7L12 12L22 7M12 12V22',activity:'M2 12H7L10 3L14 21L17 12H22',flask:'M8 3H16M10 3V9L3 20Q3 21 5 21H19Q21 21 21 20L14 9V3M7 14H17',chart:'M3 3V21H22M7 16L12 10L15 13L21 5',star:'M12 2L15 9L22 10L17 15L18 22L12 18L6 22L7 15L2 10L9 9Z',trash:'M4 6H20M9 6V3H15V6M6 6L7 21H17L18 6M10 10V17M14 10V17'});
for(let el of document.querySelectorAll('[data-i]'))el.innerHTML=icon(el.dataset.i);
const routeURL=(p,id)=>'#/projects'+(p?'?'+new URLSearchParams({project:p,...(id?{run:id}:{})}):'');
const menu=$('miniMenu');
function showMenu(anchor,content){
 hideMenu();(anchor.closest('dialog')||document.body).append(menu);menu.innerHTML=content;menu.showPopover();let b=anchor.getBoundingClientRect();
 menu.style.left=Math.max(6,Math.min(innerWidth-menu.offsetWidth-6,b.right-menu.offsetWidth))+'px';
 menu.style.top=(b.bottom+menu.offsetHeight+8<innerHeight?b.bottom+4:Math.max(4,b.top-menu.offsetHeight-4))+'px'
}
function hideMenu(){if(menu.matches(':popover-open'))menu.hidePopover()}
window.addEventListener('scroll',hideMenu);window.addEventListener('resize',hideMenu);
function theme(dark){
 document.body.classList.toggle('dark',dark);localStorage.theme=dark?'dark':'light';
 $('theme').innerHTML=icon(dark?'sun':'moon')+(dark?'화이트 모드':'다크 모드');$('theme').title=dark?'화이트 모드':'다크 모드';window.dispatchEvent(new Event('appearance'))
}
theme(localStorage.theme==='dark');$('theme').onclick=()=>theme(!document.body.classList.contains('dark'));
let notices=[],lastNotice=null,sound,pendingTone=false;
function playPendingTone(){
 if(!pendingTone||localStorage.sound==='off'||sound?.state!=='running')return;
 try{
  const tone=sound.createOscillator(),vol=sound.createGain();
  tone.connect(vol).connect(sound.destination);tone.frequency.value=820;
  vol.gain.value=.18;vol.gain.exponentialRampToValueAtTime(.001,sound.currentTime+.8);
  tone.start();tone.stop(sound.currentTime+.81);pendingTone=false
 }catch{ /* Keep the tone pending until the next interaction. */ }
}
function unlock(){
 if(localStorage.sound==='off'){pendingTone=false;return}
 if(!window.AudioContext)return;
 try{
  if(!sound||sound.state==='closed'){
   sound=new window.AudioContext();
   sound.onstatechange=playPendingTone
  }
  if(sound.state==='running')playPendingTone();
  else sound.resume().then(playPendingTone).catch(()=>{})
 }catch{ /* Audio permission must never prevent a badge update. */ }
}
function chime(){
 if(localStorage.sound==='off')return;
 pendingTone=true;unlock()
}
for(const event of ['click','keydown','pointerup'])document.addEventListener(event,unlock,true);
// Acknowledgements belong to individual notices, including across filters and tabs.
function noticeKey(n){return n.id+':'+n.time}
function readKeys(){return new Set(JSON.parse(localStorage.readNoticesV2||'[]'))}
let acknowledged=readKeys();
function unread(n){return !acknowledged.has(noticeKey(n))}
function bell(){
 const count=notices.filter(unread).length;
 $('bell').innerHTML=icon('bell')+(count?'<b>'+count+'</b>':'');
 $('bell').title='읽지 않은 알림 '+count+'개'
}
let noticeRequest=0,loadedScope=null;
const previousPoll=window.sessionStorage?.getItem('lastNoticePoll');
async function checkNotices(){
 const scope=localStorage.noticeScope||'',request=++noticeRequest;
 if(scope!==loadedScope){
  const prior=loadedScope===null&&previousPoll?JSON.parse(previousPoll):null;
  notices=[];lastNotice=prior?.scope===scope?prior.id:null;pendingTone=false;loadedScope=scope;bell()
 }
 const rows=await headerApi('notices'+(scope?'?scope='+encodeURIComponent(scope):''));
 if(request!==noticeRequest||scope!==(localStorage.noticeScope||''))return;
 const changed=JSON.stringify(rows)!==JSON.stringify(notices);
 notices=rows;
 const latest=notices.find(n=>n.update);
 if($('adminLink').dataset)$('adminLink').dataset.update=latest?'새 버전':'';
 const newest=notices.find(n=>!n.update)?.id||0;
 // Migrate only existing entries once. A stale ID from an older database
 // must never suppress future notifications.
 if(localStorage.readNoticesV2===undefined&&localStorage.readNotice){
  const old=Number(localStorage.readNotice);
  acknowledged=new Set(notices.filter(n=>old<=newest&&n.id<=old).map(noticeKey));
  localStorage.readNoticesV2=JSON.stringify([...acknowledged])
 }
 const arrived=lastNotice!==null&&notices.some(n=>!n.update&&n.id>lastNotice&&unread(n));
 if(lastNotice!==newest)window.sessionStorage?.setItem('lastNoticePoll',JSON.stringify({scope,id:newest}));
 lastNotice=newest;bell();
 if(arrived)chime();
 if($('noticeList')&&menu.matches(':popover-open')&&(changed||$('noticeList').dataset.scope!==scope))renderNoticeList()
}
function markNoticesRead(items){
 acknowledged=readKeys();
 for(const n of items)acknowledged.add(noticeKey(n));
 localStorage.readNoticesV2=JSON.stringify([...acknowledged].slice(-5000));
 if(!notices.some(unread))pendingTone=false;
 bell()
}
function renderNoticeList(){
 const list=$('noticeList');
 if(!list)return;
 list.dataset.scope=loadedScope;
 list.innerHTML=notices.map(noticeLink).join('')||'<p>새 알림이 없습니다.</p>';
 $('readAll').disabled=!notices.some(unread)
}
window.addEventListener('storage',e=>{
 if(e.key==='readNoticesV2'){
  acknowledged=readKeys();bell();
  if(!notices.some(unread))pendingTone=false;
  if($('noticeList')&&menu.matches(':popover-open'))renderNoticeList()
 }
 if(e.key==='sound'){
  if(localStorage.sound==='off')pendingTone=false;
  if($('sound'))$('sound').checked=localStorage.sound!=='off';
 }
 if(e.key==='noticeScope'){
  if($('noticeList'))hideMenu();
  checkNotices()
 }
});
bell();
 function noticeLink(n){
  const dot=unread(n)?'● ':'',time=new Date(n.time).toLocaleString();
  if(n.update)return '<a class="notice" data-notice="'+esc(n.id)+'" href="/admin#server"><div><strong>'+dot+'새 버전 v'+esc(n.update)+'</strong><br><small>변경 이력 확인 및 서버 업데이트</small></div></a>';
  if(n.security){
   const label={login_failures:'로그인 연속 실패',auto_block:'로그인 자동 차단',rate:'분당 요청 한도 초과'}[n.status];
   const url=n.status==='login_failures'?'/admin#audit':'/admin#security';
   return '<a class="notice" data-notice="'+n.id+'" href="'+url+'"><div><strong>'+dot+'보안 · '+label+'</strong><br><small>'+esc(n.ip)+' · '+n.count+'회 · '+time+'</small></div></a>'
  }
  const url=(adminPage?'/':'')+routeURL(n.project,JSON.stringify(n.run));
  return '<a class="notice" data-notice="'+n.id+'" href="'+esc(url)+'"><div>'+dot+esc(n.run[0])+' · '+({finished:'완료',failed:'실패',stopped:'중단'}[n.status])+'<br><small>'+esc([n.project,...n.run.slice(1)].join(' / '))+' · '+time+'</small></div></a>'
 }
$('bell').onclick=async()=>{
 const [users,projects]=await Promise.all([headerApi('notice-users'),headerApi('projects')]),scope=localStorage.noticeScope||'';
 const group=(label,type,items)=>'<optgroup label="'+label+'">'+items.map(x=>'<option value="'+esc(type+':'+x)+'">'+label+' · '+esc(x)+'</option>').join('')+'</optgroup>';
 const picker='<label>학습 알림 대상 <select style="max-width:220px" id="noticeScope"><option value="">모든 프로젝트</option>'+group('프로젝트','project',projects)+group('사용자','user',users)+'</select></label>';
 showMenu($('bell'),'<div class="row"><b class="grow">알림</b><button id="readAll" type="button" disabled>모두 읽음</button><label><input id="sound" type="checkbox" '+(localStorage.sound!=='off'?'checked':'')+'>소리</label></div>'+picker+'<div id="noticeList"></div>');
 $('readAll').onclick=()=>{markNoticesRead(notices);renderNoticeList()};
 $('noticeList').onclick=e=>{
  const link=e.target.closest('[data-notice]');
  if(link){markNoticesRead(notices.filter(n=>String(n.id)===link.dataset.notice));hideMenu()}
 };
 const select=$('noticeScope');
 if(scope&&![...select.options].some(o=>o.value===scope))select.add(new Option('대상 없음 · '+scope.slice(scope.indexOf(':')+1),scope));
 select.value=scope;
 select.onchange=()=>{
  localStorage.noticeScope=select.value;
  $('readAll').disabled=true;
  delete $('noticeList').dataset.scope;
  $('noticeList').textContent='불러오는 중…';
  return checkNotices()
 };
 $('sound').onchange=e=>{localStorage.sound=e.target.checked?'on':'off';unlock();chime()};
 if(scope!==loadedScope||lastNotice===null)await checkNotices();else renderNoticeList()
};
function font(n){localStorage.font=n;document.documentElement.style.setProperty('--font',n/100);window.dispatchEvent(new Event('appearance'))}
font(+localStorage.font||100);
$('fontSize').onclick=()=>{
 const sizes=[85,90,100,110,120,135,150];
 showMenu($('fontSize'),sizes.map(n=>'<button>'+(localStorage.font==n?'✓ ':'')+'글자 '+n+'%</button>').join(''));
 [...menu.children].forEach((button,i)=>button.onclick=()=>{font(sizes[i]);hideMenu()})
};

async function headerApi(path,post=false){
 const res=await fetch('/api/'+path,post?{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}:{});
 if(res.status===401){if(parent!==window){parent.location.reload();throw Error('로그인이 필요합니다.')}location.replace(location.pathname.startsWith('/terminal')?'/#terminal':adminPage?'/#admin':'/');throw Error('로그인이 필요합니다.')}
 if(!res.ok)throw Error('요청 실패 ('+res.status+')');
 return res.json()
}
$('logout').onclick=async()=>{await headerApi('logout',true);location.replace('/')};
