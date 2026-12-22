const lockBody='M6 10h12a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2ZM12 15v2';
paths.locked='M7 10V7a5 5 0 0 1 10 0v3'+lockBody;
paths.unlocked='M7 10V7a5 5 0 0 1 10 0'+lockBody;
function runMeta(r){return pref('metadata',r.id,{locked:false,note:'',tags:[]})}
async function runAction(r,action,extra={}){
 await saving;
 return api('library',{project,...identity(r),action,...extra})
}
async function reloadRun(r,tab,metric,grid=false){
 const p=project,full=$('modal').classList.contains('maximized');
 $('editor').close();closeDetail();await refresh();await choose(p);
 if(!runs.has(r.id))return;
 replaceRoute(routeURL(p,r.id)+'&tab='+tab);
 const fresh=runs.get(r.id);await loadPoints([fresh]);if(runs.get(r.id)!==fresh)return;details(fresh);
 if(full)$('maximize').click();
 if(grid)workbook(fresh);
 else if(metric&&$('metricName')){$('metricName').value=metric;$('metricName').onchange()}
}
async function downloadRun(r,paths){
 const whole=paths===undefined;
 const res=await fetch('/api/library',{method:'POST',headers:{'Content-Type':'application/json'},
 body:JSON.stringify({project,...identity(r),action:whole?'export':'zip',paths})});
 if(!res.ok)throw Error((await res.json()).error||'ZIP 생성 실패');
 const a=document.createElement('a');a.download=r.name+(whole?'':'_files')+'.zip';
 a.href=URL.createObjectURL(await res.blob());a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000)
}
function transferForm(r,copy){
 editor(copy?'런 복제':'런 이동','<form id="transferForm"><p>'+esc(project+' / '+r.name)+'</p><label>대상 프로젝트<select id="destination" required>'+projects.filter(p=>copy||p!==project).map(p=>'<option '+(p===project?'selected':'')+'>'+esc(p)+'</option>').join('')+'</select></label>'+
 (copy?'<label>새 런 이름<input id="copyName" required maxlength="160" value="'+esc(r.name.slice(0,155)+' 복사')+'"></label>'+[['metrics','지표와 차트'],['params','파라미터'],['files','코드 파일과 폴더']].map(([k,t])=>'<label><input type="checkbox" name="'+k+'" checked>'+t+'</label>').join('')+'<p>메모와 태그는 함께 복사합니다. 누적 학습 시간은 늘어나지 않습니다.</p>':'<p>학습 신호는 이동한 런으로 연결됩니다.</p>')+
 '<button class="main">'+(copy?'복제':'이동')+'</button></form>');
 $('transferForm').onsubmit=async e=>{
  e.preventDefault();
  const form=new FormData(e.target);
  const result=await runAction(r,copy?'duplicate':'move',{target:$('destination').value,newName:$('copyName')?.value.trim(),metrics:form.has('metrics'),params:form.has('params'),files:form.has('files')});
  $('editor').close();closeDetail();await refresh();await choose(result.project);navigate(result.project,JSON.stringify(result.id))
 }
}
function notesForm(r){
 const m=runMeta(r);
 editor('메모와 태그','<form id="notesForm"><label>태그<input id="editTags" class="grow" placeholder="baseline, best" value="'+esc(m.tags.join(', '))+'"></label><p>쉼표로 구분해 최대 50개까지 입력하세요.</p><textarea id="editNotes" maxlength="20000" rows="10" placeholder="실험 목적과 결과를 기록하세요.">'+esc(m.note)+'</textarea><button class="main">저장</button></form>');
 $('notesForm').onsubmit=async e=>{
  e.preventDefault();await runAction(r,'notes',{tags:$('editTags').value.split(',').map(t=>t.trim()).filter(Boolean),note:$('editNotes').value});
  if(activeDetail)await reloadRun(r,'info');else await refreshEditedList()
 }
}
function runTools(r){
 const info=runMeta(r),locked=info.locked;
 $('rename').disabled=locked;
 const note=document.createElement('div');note.className='runNote';
 note.innerHTML=info.tags.map(t=>'<span class="badge">'+esc(t)+'</span>').join('')+
 (info.note?'<p>'+esc(info.note)+'</p>':'')+'<button class="tiny" '+(locked?'disabled':'')+'>메모 · 태그 편집</button>';
 note.querySelector('button').onclick=()=>notesForm(r);$('runInfo').querySelector('h3').before(note);
 const lock=document.createElement('button');
 lock.id='lockRun';lock.className='icon runLock';
 lock.title=locked?'런 잠금 해제':'런 잠금';
 lock.setAttribute('aria-label',lock.title);
 lock.setAttribute('aria-pressed',String(locked));
 lock.innerHTML=icon(locked?'locked':'unlocked');
 $('rename').after(lock);
 $('lockRun').onclick=async()=>{
  if(!confirm(r.name+(locked?' 런의 잠금을 해제할까요?':' 런을 잠글까요? 수정·삭제와 새 학습의 덮어쓰기가 차단되며 현재 학습은 계속 기록됩니다.')))return;
  await runAction(r,'lock',{locked:!locked});await reloadRun(r,new URLSearchParams(location.hash.split('?')[1]).get('tab')||'info')
 };
 $('manageRun').onclick=()=>{
  const actions=[
   ['런 복제',()=>transferForm(r,true)],
   ['런 이동',()=>projects.length>1?transferForm(r,false):alert('먼저 다른 프로젝트를 생성하세요.'),locked],
   ['변경 이력',async()=>{
    let rows=await runAction(r,'changes');
    editor('변경 이력 · '+r.name,'<div class="changes">'+(rows.map(([t,ip,message])=>'<p><small>'+esc(new Date(t).toLocaleString()+' · '+ip)+'</small><br>'+esc(message)+'</p>').join('')||'<p>저장된 변경 이력이 없습니다.</p>')+'</div>')
   }],
   ['런 전체 다운로드 · ZIP',()=>downloadRun(r)],
   ['런 삭제',async()=>{
    if(!confirm(r.name+' 런 1개와 지표·파일을 휴지통으로 보낼까요?'))return;
    await api('delete',{project,...identity(r)});runs.delete(r.id);closeDetail();navigate(project);render()
   },locked]
  ];
  showMenu($('manageRun'),actions.map(([k,fn,disabled])=>'<button '+(disabled?'disabled':'')+'>'+k+'</button>').join(''));
  [...menu.children].forEach((b,i)=>b.onclick=()=>{hideMenu();return actions[i][1]()})
 }
}
function editMetricName(r,k,copy){
 editor(copy?'지표 복제':'지표 이름 변경','<form id="metricRename"><p>'+esc(k)+'</p><label>새 이름<input id="metricTarget" required class="grow" maxlength="160" value="'+esc(copy?k.slice(0,155)+' 복사':k)+'"></label><button class="main">'+(copy?'복제':'변경')+'</button></form>');
 $('metricTarget').select();
 $('metricRename').onsubmit=async e=>{
  e.preventDefault();let target=$('metricTarget').value.trim();
  await runAction(r,copy?'copyMetric':'renameMetric',{metric:k,target});await reloadRun(r,'data',target)
 }
}
async function deleteValues(r,k,steps=null,low=0,high=Number.MAX_SAFE_INTEGER){
 const selected=steps&&new Set(steps);
 const points=r.points.filter(p=>p.step>=low&&p.step<=high&&(!selected||selected.has(p.step))&&(k==null||Object.hasOwn(p.metrics,k)));
 const count=points.reduce((sum,p)=>sum+(k==null?Object.keys(p.metrics).length:1),0);
 if(!count)return alert('삭제할 값이 없습니다.');
 const start=points[0].step,end=points.at(-1).step;
 if(!confirm(r.name+' / '+(k??'전체 지표')+'\nEpoch '+start+(end!==start?' ~ '+end:'')+' 중 '+points.length+'개 행, '+count+'개 값을 휴지통으로 보낼까요?'))return;
 await runAction(r,'deleteMetrics',{metric:k,steps,low,high,count});
 await reloadRun(r,'data',points.length<r.points.filter(p=>Object.hasOwn(p.metrics,k)).length?k:null)
}
function rangeForm(r,k){
 editor('Epoch 범위 삭제','<form id="ranges"><p>'+esc(r.name+' / '+k)+'</p><label>적용 범위<select id="rangeKind"><option>선택한 지표</option><option>모든 지표</option></select></label><label>시작 Epoch<input type="number" min="0" step="1" value="0" required id="lowStep"></label><label>마지막 Epoch<input type="number" min="0" step="1" placeholder="비워두면 끝까지" id="highStep"></label><button class="danger">삭제 대상 확인</button></form>');
 $('ranges').onsubmit=e=>{
  e.preventDefault();const a=$('lowStep').valueAsNumber,b=$('highStep').valueAsNumber;
  return deleteValues(r,$('rangeKind').selectedIndex?null:k,null,a,Number.isNaN(b)?Number.MAX_SAFE_INTEGER:b)
 }
}
function metricTools(r,selected){
 const locked=runMeta(r).locked,area=$('metricView');
 area.querySelectorAll('#oneMetric,#importCSV').forEach(b=>b.disabled=locked);
 if(!$('metricName'))return;
 const actions=document.createElement('div');actions.className='row metricActions';
 actions.innerHTML='<button>여러 지표 편집</button><button>이름 변경</button><button>지표 복제</button><button class="danger">선택 삭제</button><button class="danger">범위 삭제</button><button class="danger">지표 삭제</button><button class="danger">전체 지표 삭제</button>';
 area.firstElementChild.after(actions);
 const commands=[()=>workbook(r),k=>editMetricName(r,k,false),k=>editMetricName(r,k,true),k=>deleteValues(r,k,[...selected]),k=>rangeForm(r,k),k=>deleteValues(r,k),()=>deleteValues(r,null)];
 [...actions.children].forEach((b,i)=>{b.disabled=locked&&i>0;b.onclick=()=>commands[i]($('metricName').value)});
 function selection(){
  const checks=[...area.querySelectorAll('.stepCheck')],n=checks.filter(c=>c.checked).length;
  $('allSteps').checked=n>0&&n===checks.length;
  $('allSteps').indeterminate=n>0&&n<checks.length;
  actions.children[3].textContent=selected.size?'선택 삭제 · '+selected.size:'선택 삭제';
  actions.children[3].disabled=locked||!selected.size
 }
 area.syncChecks=()=>{
  area.querySelectorAll('.stepCheck').forEach(c=>{
   c.checked=selected.has(+c.value);
   c.onchange=()=>{if(c.checked)selected.add(+c.value);else selected.delete(+c.value);selection()}
  });selection()
 };
 $('allSteps').onchange=e=>{
  const checked=e.target.checked;
  area.querySelectorAll('.stepCheck').forEach(c=>{if(checked)selected.add(+c.value);else selected.delete(+c.value)});
  area.syncChecks()
 }
}
function workbook(r){
 const area=$('metricView'),locked=runMeta(r).locked,changes=new Map();
 const keys=[...new Set(r.points.flatMap(p=>Object.keys(p.metrics)))].sort();
 let page=0,size=25;
 area.innerHTML='<div class="row metricActions"><button id="singleView">‹ 단일 지표</button><button id="saveCells" class="main" disabled>변경 저장</button><div class="grow"></div><button id="gridPrev">‹</button><span id="gridPage"></span><button id="gridNext">›</button></div><p>빈 칸에 숫자를 입력하면 해당 지표가 추가됩니다. 삭제는 단일 지표 화면에서 할 수 있습니다.</p><div class="metricScroll wideTable"><table><thead><tr><th>Epoch</th>'+keys.map(k=>'<th>'+esc(k)+'</th>').join('')+'</tr></thead><tbody id="sheet"></tbody></table></div>';
 function drawPage(){
  const start=page*size,points=r.points.slice(start,start+size);
  $('gridPage').textContent=(page+1)+' / '+Math.ceil(r.points.length/size);
  $('gridPrev').disabled=!page;$('gridNext').disabled=start+size>=r.points.length;
  $('sheet').innerHTML=points.map(p=>'<tr><td>'+p.step+'</td>'+keys.map((k,j)=>{
   const id=p.step+':'+j,previous=Object.hasOwn(p.metrics,k)?p.metrics[k]:'';
   return '<td><input type="number" step="any" aria-label="'+esc(k)+' Epoch '+p.step+'" value="'+(changes.get(id)?.value??previous)+'" '+(locked?'disabled':'')+'></td>'
  }).join('')+'</tr>').join('');
  [...$('sheet').rows].forEach((row,i)=>row.querySelectorAll('input').forEach((input,j)=>{
   const k=keys[j],p=points[i],id=p.step+':'+j,previous=Object.hasOwn(p.metrics,k)?p.metrics[k]:null;
   input.classList.toggle('dirty',changes.has(id));
   input.oninput=()=>{
    if(Number.isFinite(input.valueAsNumber)&&input.valueAsNumber!==previous)changes.set(id,{step:p.step,metric:k,previous,value:input.valueAsNumber});
    else changes.delete(id);
    input.classList.toggle('dirty',changes.has(id));
    $('saveCells').disabled=!changes.size;$('saveCells').textContent='변경 저장 · '+changes.size
   };
   input.onblur=()=>{if(!input.value)input.value=previous??''}
  }))
 }
 $('gridPrev').onclick=()=>{page--;drawPage()};$('gridNext').onclick=()=>{page++;drawPage()};
 $('singleView').onclick=()=>{if(!changes.size||confirm('저장하지 않은 변경을 취소할까요?'))metricTable(r)};
 $('saveCells').onclick=async()=>{await runAction(r,'cells',{edits:[...changes.values()]});await reloadRun(r,'data',null,true)};
 drawPage()
}


function fileTree(area,r,names,dirs,files,version,refreshFiles){
 const root=new Map(),locked=runMeta(r).locked,allPaths=[];
 for(const path of [...dirs.map(d=>d+'/'),...names]){
  let parts=path.split('/'),node=root;
  for(let k of parts.slice(0,-1)){if(!node.has(k))node.set(k,new Map());node=node.get(k)}
  if(parts.at(-1))node.set(parts.at(-1),path)
 }
 function tree(node,prefix=''){
  return [...node].sort(([a,x],[b,y])=>Number(typeof x==='string')-Number(typeof y==='string')||a.localeCompare(b)).map(([k,v])=>{
   const file=typeof v==='string',path=prefix+k+(file?'':'/'),i=allPaths.push(path)-1;
   const attrs=' data-path="'+i+'" draggable="'+!locked+'"';
   const check='<input type="checkbox" aria-label="'+esc(path)+' 선택" data-check="'+i+'">';
   return file?'<div class="fileEntry"'+attrs+'>'+check+'<a data-file="'+names.indexOf(v)+'" href="'+esc(routeURL(project,r.id)+'&tab=code&file='+encodeURIComponent(v))+'">'+esc(k)+'</a></div>':
    '<details open><summary'+attrs+'>'+check+esc(k)+'</summary>'+tree(v,path)+'</details>'
  }).join('')
 }
 area.innerHTML='<div class="fileLayout"><nav><div class="treeRoot" data-root>루트 폴더</div>'+tree(root)+'</nav><section id="viewer"><p>파일을 선택하거나 여기에 끌어 놓으세요.</p></section></div>';
 const upload=fileActions(area,files,version,{project,...identity(r)},refreshFiles);
 const toolbar=area.querySelector('.fileActions');
 if(locked)toolbar.querySelectorAll('button').forEach(b=>b.disabled=true);
 const chosen=()=>[...area.querySelectorAll('[data-check]:checked')].filter(c=>!allPaths[c.dataset.check].endsWith('/')||c.dataset.explicit).map(c=>allPaths[c.dataset.check]);
 function group(paths){
  if(!paths.length)throw Error('파일이나 폴더를 먼저 선택하세요.');
  return paths.filter(p=>!paths.some(parent=>parent!==p&&parent.endsWith('/')&&p.startsWith(parent)))
 }
 async function change(action,extra){
  if(!area.isConnected)return;
  await runAction(r,action,{version,...extra});
  if(area.isConnected)await refreshFiles(extra.target)
 }
 async function remove(paths){
  paths=group(paths);
  const affected=allPaths.filter(p=>paths.some(k=>k===p||k.endsWith('/')&&p.startsWith(k)));
  const count=affected.filter(p=>!p.endsWith('/')).length;
  if(confirm(r.name+' · 파일 '+count+'개, 폴더 '+(affected.length-count)+'개를 휴지통으로 보낼까요?\n'+paths.slice(0,8).join('\n')))await change('deleteFiles',{paths})
 }
 function pathInput(source='',folder=''){
  const title=source?'이름 변경 · 이동':'새 폴더';
  editor(title,'<form id="pathForm"><label>경로<input id="destPath" class="grow" required maxlength="1024" value="'+esc(source.replace(/\/$/,'')||folder)+'"></label><p>폴더와 이름은 / 로 구분하세요. 예시: src/model.py</p><button class="main">적용</button></form>');
  $('destPath').focus();
  $('pathForm').onsubmit=async e=>{
   e.preventDefault();const target=$('destPath').value.trim().replace(/\/$/,'');
   await change(source?'fileMove':'folder',{source,target});$('editor').close()
  }
 }
 const actions=[['새 폴더',()=>pathInput(),locked],['선택 ZIP',()=>downloadRun(r,group(chosen()))],['전체 ZIP',()=>downloadRun(r,null)],['선택 삭제',()=>remove(chosen()),locked,true],['전체 삭제',()=>remove(allPaths),locked,true]];
 for(const [label,fn,disable,danger] of actions){
  const b=document.createElement('button');b.textContent=label;b.classList.toggle('danger',!!danger);b.disabled=!!disable;b.onclick=async()=>fn();toolbar.append(b)
 }
 const checks=[...area.querySelectorAll('[data-check]')];
 checks.forEach(c=>c.onchange=()=>{
  const path=allPaths[c.dataset.check];
  if(path.endsWith('/')){
   c.dataset.explicit=c.checked?'yes':'';
   checks.forEach(box=>{if(box!==c&&allPaths[box.dataset.check].startsWith(path)){box.checked=c.checked;box.indeterminate=false;box.dataset.explicit=''}})
  }
  for(let i=checks.length-1;i>=0;i--){
   const dir=allPaths[i];
   if(dir.endsWith('/')&&path.startsWith(dir)&&dir!==path){
    const children=checks.filter(b=>allPaths[b.dataset.check]!==dir&&allPaths[b.dataset.check].startsWith(dir));
    checks[i].dataset.explicit='';checks[i].checked=children.every(b=>b.checked);
    checks[i].indeterminate=!checks[i].checked&&children.some(b=>b.checked)
   }
  }
 });
 let moving=null;
 for(const el of area.querySelectorAll('[data-path]')){
  const path=allPaths[el.dataset.path];
  el.oncontextmenu=e=>{
   e.preventDefault();
   const options=[['이름 변경 · 이동',()=>pathInput(path),locked],['ZIP 다운로드',()=>downloadRun(r,[path])],['삭제',()=>remove([path]),locked,true]];
   if(path.endsWith('/'))options.unshift(['새 폴더',()=>pathInput('',path),locked]);
   showMenu(el,options.map(([k,fn,disable,danger])=>'<button '+(danger?'class="danger" ':'')+(disable?'disabled':'')+'>'+k+'</button>').join(''));
   [...menu.children].forEach((b,i)=>b.onclick=()=>{hideMenu();return options[i][1]()})
  };
  el.ondragstart=e=>{if(locked){e.preventDefault();return}moving=path;e.dataTransfer.setData('text/plain',path);e.dataTransfer.effectAllowed='move'};
  el.ondragend=()=>{moving=null;clearDrop()}
 }
 function destination(el){return el.closest('summary[data-path], [data-root]')||area.querySelector('[data-root]')}
 function clearDrop(){area.querySelectorAll('.dropHere').forEach(el=>el.classList.remove('dropHere'))}
 area.ondragover=e=>{e.preventDefault();if(!locked){clearDrop();destination(e.target).classList.add('dropHere')}};
 area.ondragleave=e=>{if(!area.contains(e.relatedTarget))clearDrop()};
 area.ondrop=async e=>{
  e.preventDefault();clearDrop();if(locked)return;
  const prefix=allPaths[destination(e.target).dataset.path]||'';
  if(moving){
   const source=moving;moving=null;
   const target=prefix+source.replace(/\/$/,'').split('/').pop();
   if(target!==source.replace(/\/$/,''))await change('fileMove',{source,target});
   return
  }
  const items=[...e.dataTransfer.items].filter(i=>i.kind==='file'),entries=items.map(i=>i.webkitGetAsEntry?.());
  const chosen=[],paths=[];
  async function walk(entry,parent){
   if(entry.isFile){
    chosen.push(await new Promise((resolve,reject)=>entry.file(resolve,reject)));
    paths.push(parent+entry.name);
    if(chosen.length>2048)throw Error('파일은 최대 2,048개까지 추가할 수 있습니다.')
   }else{
    const reader=entry.createReader();
    while(true){
     const batch=await new Promise((resolve,reject)=>reader.readEntries(resolve,reject));if(!batch.length)break;
     for(const child of batch)await walk(child,parent+entry.name+'/')
    }
   }
  }
  if(entries.length&&entries.every(Boolean)){
   for(const item of entries)await walk(item,prefix);
   await upload(chosen,paths,entries.some(i=>i.isDirectory))
  }else{
   const files=[...e.dataTransfer.files];await upload(files,files.map(f=>prefix+f.name),false)
  }
 }
}
