// Add data to one run without changing the training client's ownership.
function addMetrics(r,csv){
 const target={project,...identity(r)};
 const inputs=csv?
  '<p>UTF-8 CSV의 첫 열은 epoch입니다. 다음 열에서 추가할 지표를 선택하세요. 빈 칸은 건너뜁니다.</p><pre>epoch,train/loss,test/loss\n0,0.85,0.91\n1,0.61,0.72</pre><input id="csvFile" type="file" accept=".csv,text/csv" required>':
  '<label>지표 이름<input id="metricKey" required maxlength="160" list="metricOptions" placeholder="예: test/accuracy"></label><datalist id="metricOptions">'+
  [...new Set(r.points.flatMap(p=>Object.keys(p.metrics)))].map(k=>'<option value="'+esc(k)+'">').join('')+'</datalist>'+
  '<label>Epoch<input type="number" id="newEpoch" min="0" max="9007199254740991" step="1" required value="'+((r.points.at(-1)?.step??-1)+1)+'"></label>'+
  '<label>값<input id="newValue" type="number" required step="any"></label>';
 editor(csv?'CSV 지표 추가':'지표 추가','<form id="metricAdd"><b>'+esc(r.name)+'</b>'+inputs+'<div id="metricPreview"></div><p role="status" id="metricError"></p><button id="applyMetrics" class="main">'+(csv?'미리보기':'저장')+'</button></form>');
 const form=$('metricAdd'),output=$('metricPreview'),error=$('metricError'),button=$('applyMetrics');
 let preview,body;
 function summary(){
  const cols=preview.columns.filter((c,i)=>$('col'+i).checked);
  const total=cols.reduce((n,c)=>n+c.cells,0),replace=cols.reduce((n,c)=>n+c.overwrites,0);
  button.textContent='적용 · '+total+'개 중 '+replace+'개 덮어쓰기';button.disabled=!total;
  return cols.map(c=>c.name)
 }
 form.oninput=e=>{
  if(e.target.type==='checkbox'){summary();return}
  preview=null;output.replaceChildren();error.textContent='';button.disabled=false;button.textContent=csv?'미리보기':'저장'
 };
 form.onsubmit=async e=>{
  e.preventDefault();error.textContent='';button.disabled=true;
  try{
   if(!preview){
    body={...target};
    if(csv){
     const file=$('csvFile').files[0];
     if(file.size>4*1024*1024)throw Error('CSV를 4 MB 이하로 나누어 주세요.');
     body.csv=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());
     if(new Blob([JSON.stringify(body)]).size>4193000)throw Error('전송 용량이 4 MB를 넘습니다. CSV를 나누어 주세요.')
    }else Object.assign(body,{metric:$('metricKey').value.trim(),value:$('newValue').valueAsNumber,step:$('newEpoch').valueAsNumber});
    preview=await api('manage',{...body,action:'previewMetrics'});
    if(!form.isConnected||!$('editor').open){preview=null;return}
    if(csv){
     output.innerHTML='<div class="metricColumns">'+preview.columns.map((c,i)=>{
      let valid=c.cells&&!c.invalid;
      return '<label><input type="checkbox" id="col'+i+'" '+(valid?'checked':'disabled')+'><span class="grow">'+esc(c.name)+'</span><small>'+(c.invalid?c.invalid+'행 숫자 오류':c.cells+'개 · 덮어쓰기 '+c.overwrites+'개')+'</small></label>'
     }).join('')+'</div>';
     summary();return
    }
   }
   const selected=csv?summary():[body.metric];
   if(!csv&&preview.columns[0].overwrites&&!confirm('이 Epoch에 저장된 값을 덮어쓸까요?'))return;
   button.disabled=true;
   const result=await api('manage',{...body,action:'importMetrics',preview:preview.preview,selected});
   if(activeDetail!==r.id||project!==target.project)return;
   const full=$('modal').classList.contains('maximized');
   $('editor').close();closeDetail();await refresh();await choose(target.project);
   if(!runs.has(r.id))return;
   const fresh=runs.get(r.id);await loadPoints([fresh]);if(runs.get(r.id)!==fresh)return;details(fresh);if(full)$('maximize').click();
   if($('metricName')){$('metricName').value=selected[0];$('metricName').dispatchEvent(new Event('change'));$('editResult').textContent=result.saved+'개 값을 저장했습니다.'}
  }catch(err){error.textContent=err.message;output.replaceChildren();preview=null;button.textContent=csv?'미리보기':'저장'}
  finally{if(!csv||!preview)button.disabled=false;else if(form.isConnected)summary()}
 }
}

function fileActions(area,files,version,target,refreshFiles){
 const bar=document.createElement('div');bar.className='row fileActions';
 bar.innerHTML='<button class="main">＋ 파일 업로드</button><button>폴더 업로드</button><small>런당 최대 2,048개 · 총 12 MB</small><input hidden type="file" multiple><input hidden type="file" multiple webkitdirectory>';
 area.prepend(bar);
 const buttons=bar.querySelectorAll('button');
 bar.querySelectorAll('input').forEach((input,i)=>{
  buttons[i].onclick=()=>input.click();
  input.onchange=async()=>{
   const chosen=[...input.files];input.value='';
   await upload(chosen,chosen.map(f=>f.webkitRelativePath||f.name),i)
  }
 });
 return upload;
 async function upload(chosen,paths,i){
   if(!chosen.length)return;
   buttons.forEach(b=>b.disabled=true);
   try{
    if(i&& !confirm('폴더의 파일 '+paths.length+'개를 이 런에 업로드합니다. 비밀번호나 개인 파일이 없는지 확인하셨나요?'))return;
    if(new Set(paths).size!==paths.length)throw Error('동일한 경로의 파일이 있습니다.');
    if(chosen.reduce((n,f)=>n+f.size,0)>12*1024*1024||new Set([...Object.keys(files),...paths]).size>2048)throw Error('런당 최대 2,048개, 총 12 MB까지 저장할 수 있습니다.');
    const same=paths.filter(p=>Object.hasOwn(files,p));
    if(same.length&&!confirm('기존 파일 '+same.length+'개를 덮어쓸까요?\n'+same.slice(0,8).join('\n')))return;
    const additions=Object.create(null);
    for(let j=0;j<chosen.length;j++){
     const bytes=new Uint8Array(await chosen[j].arrayBuffer());
     try{
      if(bytes.includes(0))throw Error();
      additions[paths[j]]=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(bytes)
     }catch{
      let raw='';for(let k=0;k<bytes.length;k+=32768)raw+=String.fromCharCode(...bytes.subarray(k,k+32768));
      additions[paths[j]]={base64:btoa(raw)}
     }
    }
    await api('upload-code',{...target,version,files:additions,overwrite:!!same.length});
    if(area.isConnected)await refreshFiles(paths[0])
   }catch(err){alert(err.message)}finally{buttons.forEach(b=>b.disabled=false)}
  }
}
