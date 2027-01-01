// Run with node test_chart_touch.js
const assert=require('node:assert/strict');
const vm=require('node:vm');
const html=require('node:fs').readFileSync('csp_lab_view/index.html','utf8');
new vm.Script(html.split('<script>')[1].split('</script>')[0]);
const media={matches:true}, storage=new Map(),handlers={};
let hold,result,resets=0;
const ctx={matchMedia:()=>media,project:'one',localStorage:{getItem:k=>storage.get(k)},
 setTimeout:fn=>{hold=fn},clearTimeout:()=>{hold=null},performance,
 draw(){},reset(){resets++},zoom(c,x,y){result=[...x,...y]},config:()=>({})};
vm.createContext(ctx);
vm.runInContext(html.slice(html.indexOf('const portraitCharts='),html.indexOf('const mainBoard=new'))+';this.Board=Board',ctx);
vm.runInContext(html.slice(html.indexOf('function wheelAxis('),html.indexOf('function panChart(')),ctx);
vm.runInContext(html.slice(html.indexOf('function chartTouch('),html.indexOf('let lastPageWheel=')),ctx);
ctx.raw=x=>x;
const c={ready:true,dx:[0,100],dy:[0,100],sx:2,sy:2,ix:x=>x/2,iy:y=>100-y/2,
 a:{addEventListener:(name,f)=>handlers[name]=f,getBoundingClientRect:()=>({left:0,top:0}),clientWidth:200,clientHeight:200}};
ctx.chartTouch(c);
function fire(name,...points){
 let blocked=false;
 handlers['touch'+name]({type:'touch'+name,targetTouches:points.map(([clientX,clientY])=>({clientX,clientY})),preventDefault(){blocked=true}});
 return blocked;
}
fire('start',[90,90]);
assert.equal(fire('move',[90,120]),false);
assert.equal(hold,null);
fire('end');
fire('start',[90,90]);hold();
assert.equal(fire('move',[100,120]),true);
assert.deepEqual([...c.touchFocus],[100,120]);
fire('end');assert.equal(c.touchFocus,null);
for(let i=0;i<2;i++){fire('start',[100,100]);fire('end')}
assert.equal(resets,1);
function pair(start,end,expected){
 fire('start',start[0]);assert.ok(fire('start',...start));assert.ok(fire('move',...end));
 for(let i=0;i<4;i++)assert.ok(Math.abs(result[i]-expected[i])<1e-8);
 fire('end',end[0]);fire('end');
}
pair([[50,100],[150,100]],[[0,100],[200,100]],[25,75,0,100]);
pair([[100,50],[100,150]],[[100,75],[100,125]],[0,100,-50,150]);
pair([[50,50],[150,150]],[[0,0],[200,200]],[25,75,25,75]);
pair([[50,50],[150,150]],[[70,60],[170,160]],[-10,90,5,105]);
pair([[25,100],[75,100]],[[20,100],[120,100]],[7.5,57.5,0,100]);
assert.equal(ctx.edgeScrollSpeed(350,100,600),0);
assert.ok(ctx.edgeScrollSpeed(110,100,600)<0);
assert.ok(ctx.edgeScrollSpeed(590,100,600)>0);
assert.equal(ctx.edgeScrollSpeed(110,100,600),-ctx.edgeScrollSpeed(590,100,600));
assert.ok(ctx.edgeScrollSpeed(599,100,600)>ctx.edgeScrollSpeed(550,100,600));
assert.equal(ctx.edgeScrollSpeed(200,100,100),0);
assert.ok(ctx.edgeScrollSpeed(744,0,844,true)>0);
assert.ok(ctx.edgeScrollSpeed(100,0,844,true)<0);
assert.equal(ctx.edgeScrollSpeed(744,0,844),0);
const board=Object.create(ctx.Board.prototype);
const items=[0,30].map(x=>({id:'g'+x,type:'graph',x,y:0,w:30,h:17}));
Object.assign(board,{kind:'dashboard',key:'main',state:{items}});
board.layout();
assert.equal(board.position(items[0]).w,60);
assert.equal(board.position(items[1]).y,17);
board.position(items[0]).w=30;
Object.assign(board.position(items[1]),{x:30,y:0,w:30});
storage.set(board.portraitKey,JSON.stringify(Object.fromEntries(board.mobile)));
media.matches=false;board.layout();assert.equal(board.position(items[1]),items[1]);
media.matches=true;board.layout();assert.equal(board.position(items[1]).x,30);
assert.equal(board.position(items[1]).y,0);
console.log('Touch gestures and portrait layout passed');

{
 const positions=[{x:0,y:17,w:30,h:12},{x:30,y:20,w:30,h:15},{x:0,y:50,w:60,h:20}];
 ctx.packWidgets(positions);
 assert.deepEqual(positions.map(p=>p.y),[0,0,15]);
 ctx.packWidgets(positions,30,13);
 assert.deepEqual(positions.map(p=>[p.x,p.y,p.w,p.h]),[[0,0,30,13],[30,0,30,13],[0,13,30,13]]);
 ctx.packWidgets(positions,60);
 assert.deepEqual(positions.map(p=>p.y),[0,13,26]);
 const first=board.position(items[1]);
 board.commitLayout=()=>{};
 board.moveTop({spec:items[1]});
 assert.equal(first.x,30);
 board.editing=true;
 board.moveTop({spec:items[1],el:{scrollIntoView(){}}});
 assert.equal(first.x,0);
 assert.equal(board.position(items[0]).y,17);
 assert.equal(items[1].x,30);
 console.log('Compact, resize, lock and move-to-top passed');
}

// Reference lines share the same canvas and touch gestures on both boards.
ctx.runs=new Map();
ctx.config=c=>c.spec.config;
ctx.transform=(v,log)=>log?Math.log10(v):v;
ctx.tooltip=()=>{};ctx.fmt=String;
vm.runInContext(html.slice(html.indexOf('function referenceValues('),html.indexOf('const portraitCharts=')),ctx);
const source=['baseline','me','gpu'],points=[1,3,2].map(loss=>({metrics:{loss}}));
ctx.runs.set(JSON.stringify(source),{points,active:false});
const y={kind:'y',value:.2},epoch={kind:'x',value:100};
c.spec={config:{references:[y,epoch,{kind:'y',value:1,hidden:true},
 ...['min','max'].map(kind=>({kind,source,metric:'loss'}))]}};
let saves=0;
c.board={editing:true,axis:{selectedIndex:0},save(){saves++}};
const values=()=>Array.from(ctx.referenceValues(c),item=>item.value);
assert.deepEqual(values(),[.2,100,1,3]);
c.board.axis.selectedIndex=1;
points.push({metrics:{loss:4}});
assert.deepEqual(values(),[.2,1,4]);
c.a.style={};
c.hits=[{ref:y,pos:100,vertical:false}];
c.board.editing=false;
fire('start',[90,100]);assert.equal(fire('move',[90,125]),false);fire('end');
assert.equal(y.value,.2);assert.equal(saves,0);
c.board.editing=true;
fire('start',[90,100]);fire('move',[90,120]);fire('end');
assert.equal(y.value,40);assert.equal(saves,1);
fire('start',[90,100]);fire('move',[90,125]);fire('cancel');
assert.equal(y.value,40);assert.equal(saves,1);
console.log('Reference lines and touch dragging passed');

// Automatic visibility is independent of pin changes and explicit eye overrides.
ctx.sampleVisible=new Set(['demo']);
vm.runInContext(html.slice(html.indexOf('function chartVisible('),html.indexOf('function hoverRun(')),ctx);
const model={id:'run',state:'실행 중'};
assert.equal(ctx.chartVisible(model),true);
for(const state of ['완료','실패','중단']){
 model.state=state;
 assert.equal(ctx.chartVisible(model,{pin:true}),false);
 assert.equal(ctx.chartVisible(model,{hidden:false}),true);
 assert.equal(ctx.chartVisible({id:'demo',state}),true);
 assert.equal(ctx.chartVisible({id:'demo',state},{hidden:true}),false);
}
assert.equal(ctx.chartVisible({id:'run',state:'실행 중'},{hidden:true}),false);
assert.deepEqual([...ctx.plotPoint(c,-100,400)],[48,162]);
assert.deepEqual([...ctx.plotPoint(c,500,-200)],[185,10]);
assert.deepEqual([...ctx.plotPoint(c,105,75)],[105,75]);
console.log('Automatic run visibility and chart drag limits passed');

// Coincident peaks spread horizontally before using an additional row.
vm.runInContext(html.slice(html.indexOf('function layoutExtrema('),html.indexOf('function draw(c,')),ctx);
const peaks=Array.from({length:4},(_,id)=>({id,x:190,width:62}));
assert.equal(ctx.layoutExtrema(peaks,4,200,2,null,null),2);
for(const peak of peaks){
 assert.ok(peak.left>=4&&peak.left+peak.width<=200);
 for(const other of peaks.filter(o=>o!==peak&&o.row===peak.row)){
  assert.ok(Math.abs(peak.left-other.left)>=66);
 }
}
const crowded=[{id:'a',x:20,width:60},{id:'b',x:30,width:60}];
ctx.layoutExtrema(crowded,4,100,1,'b',null);
assert.equal(crowded.find(p=>p.row===0).id,'b');
c.top=34;c.bottom=128;
assert.deepEqual([...ctx.plotPoint(c,80,0)],[80,34]);
assert.deepEqual([...ctx.plotPoint(c,80,200)],[80,128]);
console.log('Extrema label layout and inset plot bounds passed');

// Chorded right press is a pointermove. A late contextmenu must not undo twice.
const mouseEvents={};
const arm=ctx.cancelOnRightClick({addEventListener:(name,fn)=>mouseEvents[name]=fn});
let undos=0,menus=0,blockedMoves=0;
const right={pointerType:'mouse',buttons:3,button:2,preventDefault(){menus++},stopImmediatePropagation(){blockedMoves++}};
mouseEvents.pointerdown();
arm(right,()=>undos++);
mouseEvents.pointermove(right);
mouseEvents.pointermove({...right,buttons:1});
mouseEvents.lostpointercapture();
mouseEvents.contextmenu(right);
mouseEvents.pointermove({...right,buttons:0});
assert.deepEqual([undos,menus,blockedMoves],[1,1,2]);
mouseEvents.pointerdown();
mouseEvents.contextmenu(right);
assert.equal(menus,1);
arm(right,()=>undos++);
mouseEvents.contextmenu(right);
assert.deepEqual([undos,menus],[2,2]);
console.log('Right-click drag cancellation passed');

{
 const chart={a:{clientWidth:320,clientHeight:238},top:10,bottom:200,
  dx:[0,100],dy:[0,100],ix:x=>x-48,iy:y=>200-y};
 const {wheel,remember,wheelAxis,panChart}=vm.runInNewContext(html.slice(html.indexOf('let lastPageWheel='),html.indexOf("window.addEventListener('wheel',rememberPageWheel"))+';({wheel:chartWheel,remember:rememberPageWheel,wheelAxis,panChart})',
  {config:()=>({}),raw:v=>v,zoom:(_,x,y)=>{result=[x,y]}});
 function scroll(x,y,opts={}){
  let blocked=false;result=null;
  const event={offsetX:x,offsetY:y,clientX:x,clientY:y,timeStamp:1000,deltaY:100,preventDefault(){blocked=true},...opts};
  wheel(chart,event);
  remember({...event,defaultPrevented:blocked});
  assert.equal(blocked,!!result);
  return result
 }
 const drag={x:100,y:100,dx:chart.dx,dy:chart.dy,sx:2,sy:4};
 panChart(chart,{...drag,axis:'x'},120,140);
 assert.deepEqual(result,[[-10,90],null]);
 panChart(chart,{...drag,axis:'y'},120,140);
 assert.deepEqual(result,[null,[10,110]]);
 panChart(chart,drag,120,140);
 assert.deepEqual(result,[[-10,90],[10,110]]);
 assert.equal(wheelAxis(chart,98,184),null);
 assert.equal(wheelAxis(chart,64,150),null);
 assert.equal(wheelAxis(chart,50,190),'y');
 assert.equal(wheelAxis(chart,58,198),'x');
 assert.deepEqual(scroll(98,185),[[-10,110],null]);
 assert.deepEqual(scroll(63,150),[null,[-10,110]]);
 assert.equal(scroll(98,150),null);
 // An axis slides under the cursor. Pausing alone must not trigger zoom.
 assert.equal(scroll(98,220,{clientY:150,timeStamp:1500}),null);
 assert.equal(scroll(98,220,{clientY:164,timeStamp:1550}),null);
 assert.equal(scroll(24,150,{clientX:98,clientY:164,timeStamp:2000}),null);
 assert.deepEqual(scroll(98,220,{timeStamp:2500}),[[-10,110],null]);
 assert.deepEqual(scroll(24,150),[null,[-10,110]]);
 assert.deepEqual(scroll(98,150,{shiftKey:true,deltaX:100,deltaY:0}),[[10,110],null]);
 assert.deepEqual(scroll(98,150,{ctrlKey:true}),[null,[-10,90]]);
 assert.deepEqual(scroll(98,220,{ctrlKey:true,deltaY:-100}),[null,[10,110]]);
 chart.bottom=160;
 assert.equal(scroll(98,180),null);
 assert.ok(scroll(98,220,{deltaY:-100,timeStamp:2000})[0][0]>0);
 console.log('Chart wheel scrolling, axis zoom and modifier panning passed');
}

// Tabs share browser defaults but keep independent selections across reloads.
{
 const localStorage={'runs:p':JSON.stringify({a:{pin:true,hidden:false}})};
 const openTab=(sessionStorage={})=>{
  const tab={localStorage,sessionStorage,project:'p'};
  vm.runInNewContext(html.slice(html.indexOf('function localState()'),html.indexOf('function pinRun(')),tab);
  tab.read=()=>JSON.stringify(tab.tabVisibility(tab.localState()));
  return tab
 };
 const a=openTab(),b=openTab();
 assert.equal(a.read(),b.read());
 a.setVisibility([{id:'a'},{id:'b'}],false);
 assert.equal(b.read(),'{"a":{"hidden":false}}');
 assert.equal(openTab(a.sessionStorage).read(),a.read());
 b.setVisibility([{id:'b'}],true);
 assert.equal(openTab().read(),b.read());
 assert.notEqual(a.read(),b.read());
 assert.equal(a.localState().a.pin,true);
 console.log('Per-tab visibility, bulk changes and shared pin persistence passed');
}

// Hover shares data coordinates across independent axes, only within this board.
{
 const frames=new Map(),redrawn=[];
 const hoverCtx={innerWidth:1000,innerHeight:720,config:()=>({xlog:true}),
  raw:(x,log)=>log?10**x:x,draw:peer=>redrawn.push(peer),
  requestAnimationFrame:fn=>{frames.set(1,fn);return 1},cancelAnimationFrame:id=>frames.delete(id)};
 vm.runInNewContext(html.slice(html.indexOf('const portraitCharts='),html.indexOf('const mainBoard=new'))+';this.Board=Board',Object.assign(hoverCtx,{matchMedia:()=>media}));
 const source={ready:true,a:{clientWidth:350},top:10,bottom:200,ix:x=>x/100,el:{classList:{contains:()=>false}}};
 const peer={ready:true,a:{getBoundingClientRect:()=>({left:0,right:300,top:0,bottom:200})}};
 const panel=Object.assign(Object.create(hoverCtx.Board.prototype),{graphs:new Map([[1,source],[2,peer]]),hoverValues:{value:'all'}});
 panel.linkHover(source,[100,80]);
 panel.linkHover(source,[200,80]);
 assert.equal(panel.cursor.x,100);
 frames.get(1)();
 assert.deepEqual(redrawn,[peer]);
 panel.linkHover(source,null);
 assert.equal(panel.cursor,null);
 panel.hoverValues.value='off';
 panel.linkHover(source,[200,80]);
 assert.equal(panel.cursor.x,100);
 assert.equal(panel.cursor.ratio,70/190);
 panel.clearHover();
 console.log('Hover synchronization and log conversion passed');
}

{
 const resetChart=vm.runInNewContext(html.slice(html.indexOf('function reset(c,'),html.indexOf('function extreme('))+';reset',{draw(){}});
 const peer={x:1,y:2},chart={x:3,y:4,board:{sync:{checked:true},graphs:[peer]}};
 chart.board.graphs.push(chart);
 resetChart(chart,'y');
 assert.deepEqual([chart.x,chart.y,peer.x,peer.y],[3,null,1,2]);
 chart.y=4;
 resetChart(chart,'x');
 assert.deepEqual([chart.x,chart.y,peer.x,peer.y],[null,4,null,2]);
 chart.board.sync.checked=false;
 peer.x=1;chart.x=3;
 resetChart(chart,'x');
 assert.deepEqual([chart.x,chart.y,peer.x,peer.y],[null,4,1,2]);
 chart.x=3;
 resetChart(chart);
 assert.deepEqual([chart.x,chart.y,peer.x,peer.y],[null,null,1,2]);
 console.log('Per-axis and full reset passed');
}

{
 const sorted=vm.runInNewContext(html.slice(html.indexOf('function extreme('),html.indexOf('function extremaMenu('))+';sortedExtrema');
 const rows=[{r:{name:'run10'},line:[{raw:0,epoch:1},{raw:5,epoch:2}]},
             {r:{name:'run2'},line:[{raw:10,epoch:0},{raw:-2,epoch:3}]}];
 for(const [high,order,first] of [[true,'raw-desc','run2'],[false,'raw-desc','run10'],
   [false,'raw-asc','run2'],[true,'epoch-asc','run2'],[false,'epoch-desc','run2'],
   [true,'name-asc','run2'],[true,'name-desc','run10'],[true,undefined,'run10']]){
  assert.equal(sorted(rows,high,order)[0].r.name,first)
 }
 console.log('Independent extrema sorting passed');
}

{
 let rendered;
 const {hoverSample,hoverValues}=vm.runInNewContext(
  html.slice(html.indexOf('function hoverSample('),html.indexOf('function tooltip('))+';({hoverSample,hoverValues})',
  {esc:String,tooltip:(_,x,y,html)=>{rendered=html}});
 const pick=(epochs,epoch)=>epochs.reduce((near,e)=>{
  const p={x:e,epoch:e};
  return hoverSample(p,epoch,e,2.1,near,v=>v)?p:near
 },null);
 assert.equal(pick([1,3],2),null);
 assert.equal(pick([0,2,4],2).epoch,2);
 assert.equal(pick([1,3],null).epoch,3);
 const items=Array.from({length:30},(_,i)=>({value:i,html:'['+i+']'}));
 hoverValues({},items,'Epoch 2',50,50,.5,false);
 assert.ok(rendered.endsWith(Array.from({length:30},(_,i)=>'['+(29-i)+']').join('')));
 console.log('Exact epoch, elapsed-time lookup and full descending hover list passed');
}

// The visibility filter must not mutate the saved desktop or portrait layout.
{
 const items=['a','b','c','d'].map((id,i)=>({id,type:['graph','min','max','graph'][i],
  metrics:i===3?['a','b']:[id],x:0,y:20*i,w:60,h:12}));
 const groups=new Map([['b',[{line:[{raw:0}]}]]]);
 const shown=ctx.widgetsWithData(items,groups,true);
 assert.deepEqual(shown,[items[1],items[3]]);
 assert.equal(ctx.widgetsWithData(items,groups,false),items);
 assert.equal(ctx.widgetsWithData(items,new Map(),true).length,0);
 const original=JSON.stringify(items);
 for(const portrait of [false,true]){
  media.matches=portrait;
  const panel=Object.assign(Object.create(ctx.Board.prototype),{state:{items},kind:'dashboard',key:'hide'});
  panel.layout();
  const before=items.map(s=>panel.position(s).y);
  panel.layout(shown);
  assert.equal(panel.position(items[1]).y,0);
  assert.equal(panel.position(items[3]).y,panel.position(items[1]).h);
  assert.equal(panel.positions().length,2);
  panel.layout(items);
  assert.deepEqual(items.map(s=>panel.position(s).y),before);
  assert.equal(JSON.stringify(items),original);
 }
 console.log('Empty widget filtering and saved layout restoration passed');
}
