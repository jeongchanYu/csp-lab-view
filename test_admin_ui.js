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
