// Run with node test_admin_ui.js. No browser dependencies.
const fs = require('node:fs');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const nodes = new Map();
const document = {
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, {value:'',children:[]});
    return nodes.get(id);
  },
  body:{classList:{toggle(){}}}, documentElement:{style:{setProperty(){}}}, querySelectorAll:()=>[]
};
document.querySelector=()=>({hidden:false});
document.addEventListener=()=>{};
document.body.classList.contains=()=>false;
const context = vm.createContext({document,window:{addEventListener(){},dispatchEvent(){}},Event,localStorage:{},setInterval(){}});
vm.runInContext(fs.readFileSync('csp_lab_view/header.js','utf8'),context);
const logo={};
document.querySelectorAll=selector=>selector==='.brand .logo'?[logo]:[];
context.location={href:'http://localhost/#/projects?project=Lab'};
context.history={replaceState(a,b,url){context.location.href=new URL(url,context.location.href).href}};
vm.runInContext('syncLogoLinks()',context);
assert.equal(logo.href,context.location.href);
vm.runInContext("replaceRoute('#/projects?project=Lab&run=test&tab=code&file=train.py')",context);
assert.equal(logo.href,'http://localhost/#/projects?project=Lab&run=test&tab=code&file=train.py');
// Buttons use the same destination as Ctrl-click. Native links handle their own tabs.
const page=fs.readFileSync('csp_lab_view/index.html','utf8');
const listeners={},openedTabs=[];
const tabContext=vm.createContext({URL,URLSearchParams,location:context.location,
  routeURL:()=>'#/projects',document:{addEventListener:(event,fn)=>listeners[event]=fn},
  window:{open:(...args)=>openedTabs.push(args)}});
vm.runInContext(page.slice(page.indexOf('function panelKey('),page.indexOf('function restorePanel(')),tabContext);
function dispatchTab(type,button,id,ctrlKey=false){
  const target={closest:q=>q==='button'&&id?{id,title:'',closest:()=>null}:null};
  let prevented=false;
  listeners[type]({type,button,target,ctrlKey,preventDefault(){prevented=true},stopPropagation(){}});
  return prevented
}
for(const id of ['back','connect','project','columns','bell','help','newWidget','dnewWidget','maximize']){
  openedTabs.length=0;
  assert.ok(dispatchTab('mousedown',1,id));
  assert.equal(openedTabs.length,0);
  assert.ok(dispatchTab('auxclick',1,id));
  assert.ok(dispatchTab('click',0,id,true));
  assert.equal(openedTabs.length,2);
  assert.deepEqual(openedTabs[0],openedTabs[1]);
  const dest=new URL(openedTabs[0][0]);
  if(id==='back')assert.equal(dest.hash,'#/projects');
  else assert.equal(new URLSearchParams(dest.hash.split('?')[1]).get('panel'),id);
}
assert.ok(!dispatchTab('auxclick',1,null));
assert.ok(!dispatchTab('auxclick',1,'logout'));
assert.ok(!dispatchTab('auxclick',2,'back'));
assert.ok(!dispatchTab('click',0,'back'));
console.log('Middle-click and Ctrl-click destinations passed');
const script = fs.readFileSync('csp_lab_view/admin.html','utf8').split('<script>')[1].split('</script>')[0];
vm.runInContext(script,context);
const run = source=>vm.runInContext(source,context);
run(`
data={history:[],audit:[],traffic:[],devices:[],access:[],disk:[200,100,100],
  cpu:[0,0],size:1,now:1,started:1,projects:0,runs:0,rate:0,errors:[],config:{rules:[]}};
store=[];from=0;to=1e14;$('unit').value='10';
for(tab of Object.keys(tabs)){store=tab==="trash"?{entries:[],days:30}:[];render()}
const base=new Date(2026,0,1,22).getTime(),hour=3600000;
data.history=[1,2].map(id=>[id,'<project>','<user>','<host>',base,base+3*hour,
  'finished',0,base,base+3*hour]);
data.history.push([1,'<project>','<user>','<host>',base,base+6*hour,'finished',0,
  base+5*hour,base+6*hour]);
data.audit=[[1,'127.0.0.1','web','<agent>','success']];
data.access=[['127.0.0.1','',1,0,0]];
store=[['<project>',5,5]];
`);
for (const tab of run('Object.keys(tabs)')) {
  run('tab="'+tab+'";store=tab==="trash"?{entries:[{project:"<project>",run:["<user>"],size:4,label:"<host>"}],days:30}:[["<project>",5,5]];render()');
  assert.doesNotMatch(document.getElementById('view').innerHTML,/<(user|host|agent|project)>/);
}
assert.equal(run("group('hosts')[0].ms/hour"),7);
assert.equal(run("group('hosts')[0].busy/hour"),4);
assert.equal(run("group('pairs')[0].n"),2);
assert.equal(run("Math.max(...stats.concurrent)"),2);
assert.equal(run("stats.timeline.find(x=>x[0]==='2026-01-01')[1].ms/hour"),4);
run("stats=aggregate(data.history,base+hour,base+3*hour)");
assert.equal(run("group('users')[0].ms/hour"),4);
assert.equal(run("group('hosts')[0].busy/hour"),2);
assert.equal(run("aggregate(data.history,base,base+3*hour).groups.hosts.get('<host>').busy/hour"),3);
console.log('All admin views, overlap, gaps, midnight and date filters passed');

async function testNoticeScope(){
  const training={id:10,run:['test','kim','pc'],project:'Lab',status:'finished',time:0};
  const list=document.getElementById('noticeList');
  list.dataset={};
  const menu=document.getElementById('miniMenu');
  let opened=false,tones=0;
  menu.matches=()=>opened;
  context.localStorage.noticeScope='user:kim';
  const originalChime=context.chime;
  context.chime=()=>tones++;
  context.headerApi=async path=>{
    assert.equal(path,'notices?scope=user%3Akim');
    return [training]
  };
  await run('checkNotices()');
  assert.equal(tones,0);
  assert.match(nodes.get('bell').title,/1개/);
  context.headerApi=async()=>[{...training,id:11},training];
  await run('checkNotices()');
  assert.equal(tones,1);
  assert.match(nodes.get('bell').title,/2개/);
  opened=true;
  context.localStorage.noticeScope='project:Other';
  context.headerApi=async path=>{
    assert.equal(path,'notices?scope=project%3AOther');
    return []
  };
  await run('checkNotices()');
  assert.doesNotMatch(list.innerHTML,/test/);
  assert.match(nodes.get('bell').title,/0개/);
  assert.equal(tones,1);
  // Leave the menu open in a second tab. Its polling must not read new arrivals.
  context.URLSearchParams=URLSearchParams;
  context.chime=originalChime;
  const stopped={...training,status:'stopped',project:'Other',id:12};
  context.headerApi=async()=>[stopped];
  await run('checkNotices()');
  assert.match(list.innerHTML,/중단/);
  assert.match(nodes.get('bell').innerHTML,/<b>1<\/b>/);
  assert.equal(context.localStorage.readNotice,undefined);
  assert.equal(run('pendingTone'),true);
  assert.equal(nodes.get('readAll').disabled,false);
  context.window.AudioContext=class {
    state='suspended';
    async resume(){this.state='running'}
    createOscillator(){return {frequency:{},connect:()=>({connect(){}}),start(){tones++},stop(){}}}
    createGain(){return {gain:{exponentialRampToValueAtTime(){}}}}
  };
  run('unlock()');
  await Promise.resolve();
  assert.equal(tones,2);
  await run('checkNotices()');
  assert.equal(tones,2);
  run('markNoticesRead(notices);renderNoticeList()');
  assert.deepEqual(JSON.parse(context.localStorage.readNoticesV2),['12:0']);
  assert.equal(nodes.get('readAll').disabled,true);
  assert.match(nodes.get('bell').title,/0개/);
  context.headerApi=async()=>[{...stopped,id:13},stopped];
  await run('checkNotices()');
  assert.equal(tones,3);
  assert.deepEqual(JSON.parse(context.localStorage.readNoticesV2),['12:0']);
  assert.match(nodes.get('bell').title,/1개/);
  context.localStorage.sound='off';
  context.headerApi=async()=>[{...stopped,id:14},{...stopped,id:13},stopped];
  await run('checkNotices()');
  assert.equal(tones,3);
  assert.match(nodes.get('bell').title,/2개/);
  // Opening and reopening the actual bell must not clear a pre-existing badge.
  context.showMenu=()=>{opened=true};
  context.hideMenu=()=>{opened=false};
  context.headerApi=async()=>[];
  document.getElementById('noticeScope').options=[{value:'project:Other'}];
  await nodes.get('bell').onclick();
  assert.equal(nodes.get('readAll').disabled,false);
  assert.match(nodes.get('bell').title,/2개/);
  list.onclick({target:{closest:()=>({dataset:{notice:'14'}})}});
  assert.match(nodes.get('bell').title,/1개/);
  await nodes.get('bell').onclick();
  assert.match(nodes.get('bell').title,/1개/);
  nodes.get('readAll').onclick();
  assert.equal(nodes.get('readAll').disabled,true);
  assert.match(nodes.get('bell').title,/0개/);
  console.log('Notification filter, audio, opening bell, individual read and read all passed')
}
testNoticeScope().catch(error=>{console.error(error);process.exitCode=1});
