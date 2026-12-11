

let setupChanges=[];let trackReq=0;
const wf=(n,d=1)=>Number.isFinite(n)?Number(n).toFixed(d):'—';
let wolfTrackPoints=[],wolfReferencePoints=[],wolfZoom=1;
let replayState={playing:false,progress:0,lastTs:0,raf:0,duration:0};
function stopReplay(){replayState.playing=false;replayState.lastTs=0;if(replayState.raf){cancelAnimationFrame(replayState.raf);replayState.raf=0}}
function maxTrackDuration(points){let vals=(points||[]).map(p=>p.t).filter(Number.isFinite);return vals.length?Math.max(...vals):0}
function pointAtProgress(points,progress){if(!points||!points.length)return null; if(points.length===1)return {...points[0]};
 let dur=maxTrackDuration(points); if(!(dur>0)){let idx=Math.min(points.length-1,Math.round(progress*(points.length-1))); return {...points[idx]};}
 let target=progress*dur; let prev=points[0];
 for(let i=1;i<points.length;i++){
  let cur=points[i]; let t0=Number.isFinite(prev.t)?prev.t:0, t1=Number.isFinite(cur.t)?cur.t:t0;
  if(target<=t1 || i===points.length-1){let span=Math.max(t1-t0,1e-9), a=Math.max(0,Math.min(1,(target-t0)/span));
   let lerp=(k)=>Number.isFinite(prev[k])&&Number.isFinite(cur[k])?prev[k]+(cur[k]-prev[k])*a:(Number.isFinite(cur[k])?cur[k]:prev[k]);
   return {x:lerp('x'),z:lerp('z'),t:target,sector:cur.sector??prev.sector,speed:lerp('speed'),brake:lerp('brake'),throttle:lerp('throttle'),lap_distance_m:lerp('lap_distance_m')};
  }
  prev=cur;
 }
 return {...points[points.length-1]};
}
function replayReadout(){let p=pointAtProgress(wolfTrackPoints,replayState.progress),r=pointAtProgress(wolfReferencePoints,replayState.progress);
 let sel=maxTrackDuration(wolfTrackPoints), ref=maxTrackDuration(wolfReferencePoints), cur=p?.t??(replayState.progress*sel), curRef=r?.t??(replayState.progress*ref);
 $('trackReplayReadout').textContent=`Sel. ${fmtTime(cur)} / ${fmtTime(sel)} · Ref. ${fmtTime(curRef)} / ${fmtTime(ref)}`;
 $('trackReplayProgress').value=String(Math.round(replayState.progress*1000));
}
function tickReplay(ts){if(!replayState.playing)return; if(!replayState.lastTs)replayState.lastTs=ts; let dt=(ts-replayState.lastTs)/1000; replayState.lastTs=ts;
 let speed=parseFloat($('trackReplaySpeed').value||'1')||1; let dur=Math.max(replayState.duration||Math.max(maxTrackDuration(wolfTrackPoints),maxTrackDuration(wolfReferencePoints),1),1);
 replayState.progress=Math.min(1,replayState.progress+(dt*speed)/dur); updateReplayMarkers();
 if(replayState.progress>=1){stopReplay();} else {replayState.raf=requestAnimationFrame(tickReplay)}
}
function playReplay(){if(replayState.progress>=1)replayState.progress=0; replayState.duration=Math.max(maxTrackDuration(wolfTrackPoints),maxTrackDuration(wolfReferencePoints),1); replayState.playing=true; replayState.lastTs=0; if(replayState.raf)cancelAnimationFrame(replayState.raf); replayState.raf=requestAnimationFrame(tickReplay)}
function updateReplayMarkers(){
 const svg=$('wolfTraceSvg'); if(!svg){replayReadout();return}
 const selectedDot=$('trackReplaySelectedDot'), refDot=$('trackReplayRefDot'), selectedInfo=$('trackReplaySelectedInfo'), refInfo=$('trackReplayRefInfo');
 const sector=$('trackSector').value; let p=sector==='all'?wolfTrackPoints:wolfTrackPoints.filter(q=>Number(q.sector)===Number(sector));
 let refPts=sector==='all'?wolfReferencePoints:wolfReferencePoints.filter(q=>Number(q.sector)===Number(sector));
 const shown=$('_wolfShownData'); if(!shown){replayReadout();return}
 const {xy}=shown;
 let selPt=pointAtProgress(p,replayState.progress), refPt=pointAtProgress(refPts,replayState.progress);
 if(selPt && selectedDot){let [x,y]=xy(selPt); selectedDot.setAttribute('cx',x.toFixed(1)); selectedDot.setAttribute('cy',y.toFixed(1)); selectedDot.style.display=''; if(selectedInfo)selectedInfo.textContent=`Volta ${lapChoice} · ${fmtTime(selPt.t)} · ${wf(selPt.speed)} km/h · freio ${wf((selPt.brake||0)*100,0)}% · acelerador ${wf((selPt.throttle||0)*100,0)}%`;} else if(selectedDot){selectedDot.style.display='none'}
 let showRef=$('trackShowRef').checked;
 if(showRef && refPt && refDot){let [x,y]=xy(refPt); refDot.setAttribute('cx',x.toFixed(1)); refDot.setAttribute('cy',y.toFixed(1)); refDot.style.display=''; if(refInfo)refInfo.textContent=`Referência ${compareChoice==='ideal'?'ideal':'volta '+compareChoice} · ${fmtTime(refPt.t)} · ${wf(refPt.speed)} km/h · freio ${wf((refPt.brake||0)*100,0)}% · acelerador ${wf((refPt.throttle||0)*100,0)}%`;}
 else if(refDot){refDot.style.display='none'; if(refInfo)refInfo.textContent='Referência oculta.'}
 replayReadout();
}
function trackStats(points,sector){let arr=sector==='all'?points:points.filter(p=>Number(p.sector)===Number(sector));
 const first=arr[0],last=arr[arr.length-1];const avg=k=>{let nums=arr.map(v=>v[k]).filter(Number.isFinite);return nums.length?nums.reduce((a,b)=>a+b,0)/nums.length:null};
 let fuel=first&&last&&Number.isFinite(first.fuel_l)&&Number.isFinite(last.fuel_l)?Math.max(0,first.fuel_l-last.fuel_l):null;
 let en=first&&last&&Number.isFinite(first.virtual_energy)&&Number.isFinite(last.virtual_energy)?Math.max(0,(first.virtual_energy-last.virtual_energy)*100):null;
 return {arr,fuel,en,temp:avg('track_temp_c'),ambient:avg('ambient_temp_c'),rain:avg('rain_intensity'),wet:avg('track_wetness'),cloud:avg('cloud_coverage'),grip:avg('track_grip_level')};}
function trackColor(point){if($('trackColor').value==='speed'){let v=point.speed||0;return v>=220?'#43d6d4':v>=130?'#ffc064':'#ec6579'}
 if((point.brake||0)>.04)return '#f0505f';if((point.throttle||0)>.04)return '#38dd89';return '#8fa8be'}
function updateTrack(){const container=$('trackMap');let p=wolfTrackPoints,ref=wolfReferencePoints,sector=$('trackSector').value;let a=trackStats(p,sector);
 stopReplay();
 if(p.length<3){container.textContent='Sem coordenadas nesta volta. Grave uma nova sessão com o coletor atualizado.';$('trackConditions').textContent='Sem dados de posição para esta volta.';return}
 const shown=a.arr;if(shown.length<2){container.textContent='Setor sem coordenadas suficientes.';return}
 let showRef=$('trackShowRef').checked;let refShown=showRef?(sector==='all'?ref:ref.filter(q=>Number(q.sector)===Number(sector))):[];
 let all=[...shown,...refShown];let minx=Math.min(...all.map(q=>q.x)),maxx=Math.max(...all.map(q=>q.x)),minz=Math.min(...all.map(q=>q.z)),maxz=Math.max(...all.map(q=>q.z));
 let spanx=Math.max(maxx-minx,1),spanz=Math.max(maxz-minz,1),fit=Math.min(660/spanx,480/spanz),cx=(minx+maxx)/2,cz=(minz+maxz)/2;
 let xy=q=>[400+(q.x-cx)*fit,280-(q.z-cz)*fit],coords=q=>xy(q).map(v=>v.toFixed(1)).join(',');
 window._wolfShownData={xy};
 const segments=(pts,reference=false)=>pts.slice(1).map((q,i)=>{let prev=pts[i];if(q.sector!==prev.sector && sector==='all')return '';let [x1,y1]=xy(prev),[x2,y2]=xy(q);let description=`${reference?'Referência':'Volta '+lapChoice} | Setor ${q.sector} | Vel.: ${wf(q.speed)} km/h | Freio: ${wf((q.brake||0)*100,0)}% | Acelerador: ${wf((q.throttle||0)*100,0)}% | Tempo: ${wf(q.t,2)} s | Distância: ${wf(q.lap_distance_m,0)} m`;
 return `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${reference?'#ab8aff':trackColor(q)}" stroke-width="${reference?3:5}" ${reference?'stroke-dasharray="7 7"':''} stroke-linecap="round"><title>${esc(description)}</title></line>`}).join('');
 let start=xy(shown[0]); let svg=`<svg id="wolfTraceSvg" viewBox="0 0 800 560" xmlns="http://www.w3.org/2000/svg" aria-label="Traçado real e referência comparada"><g id="wolfTraceTransform">${segments(refShown,true)}${segments(shown)}<circle cx="${start[0]}" cy="${start[1]}" r="7" fill="#ffe58a"/><text x="${start[0]+10}" y="${start[1]-9}" fill="#ffe58a" font-size="14">Início</text><circle id="trackReplaySelectedDot" class="track-moving-point" cx="${start[0]}" cy="${start[1]}" r="8" fill="#ffe58a" stroke="#fff2be" stroke-width="2"/><circle id="trackReplayRefDot" class="track-moving-point" cx="${start[0]}" cy="${start[1]}" r="7" fill="#b08cff" stroke="#eadcff" stroke-width="2" ${showRef&&refShown.length?'':'style="display:none"'}/></g></svg>`;
 container.innerHTML=svg;
 const chip=(name,value)=>`<div class="track-chip"><span class="muted">${name}</span><br><b>${value}</b></div>`;
 const weather=a.rain===null?'—':a.rain>.25?'Chuva':a.rain>.01?'Garoa / chuva leve':'Sem chuva registrada';
 $('trackConditions').innerHTML=chip('Trecho',sector==='all'?'Volta inteira':'Setor '+sector)+chip('Clima',weather)+chip('Temp. pista',wf(a.temp)+' °C')+chip('Ambiente',wf(a.ambient)+' °C')+chip('Umidade asfalto',a.wet===null?'—':wf(a.wet*100,0)+'%')+chip('Combustível consumido',a.fuel===null?'—':wf(a.fuel,2)+' L')+chip('Energia virtual consumida',a.en===null?'—':wf(a.en,2)+' p.p.')+chip('Amostras',String(shown.length));
 const av=k=>{let v=shown.map(q=>q[k]).filter(Number.isFinite);return v.length?wf(v.reduce((x,y)=>x+y,0)/v.length,2):'—'};
 $('liveMeasurements').innerHTML=`<div><b>Dinâmica média</b>: cambagem ${av('camber_deg')}°; suspensão ${av('suspension_mm')} mm.</div><div id="trackReplaySelectedInfo" style="margin-top:8px">Volta ${lapChoice}: aguardando replay.</div><div id="trackReplayRefInfo" style="margin-top:4px">Referência: aguardando replay.</div><div class="muted" style="margin-top:8px">O replay compara os dois traçados pelo progresso relativo da volta. Setores sem telemetria suficiente não serão animados.</div>`;
 let svgEl=$('wolfTraceSvg');svgEl.addEventListener('wheel',e=>{e.preventDefault();wolfZoom=Math.max(1,Math.min(10,wolfZoom*(e.deltaY<0?1.2:1/1.2)));applyTrackZoom()},{passive:false});
 replayState.progress=0; replayState.duration=Math.max(maxTrackDuration(shown),maxTrackDuration(refShown),1); applyTrackZoom(); updateReplayMarkers();
}
function applyTrackZoom(){let el=$('wolfTraceTransform');if(!el)return;el.setAttribute('transform',`translate(${400*(1-wolfZoom)} ${280*(1-wolfZoom)}) scale(${wolfZoom})`)}
async function drawTrack(){let req=++trackReq;if(!selected||lapChoice===null)return;let sid=selected,lap=lapChoice;wolfTrackPoints=[];wolfReferencePoints=[];stopReplay();$('trackMap').textContent='Carregando traçados…';
 try{let endpoints=['/api/track?id='+sid+'&lap='+lap,compareChoice==='ideal'?'/api/track/ideal?id='+sid:'/api/track?id='+sid+'&lap='+Number(compareChoice)];let responses=await Promise.all(endpoints.map(u=>fetch(u)));let data=await Promise.all(responses.map(r=>r.json()));if(req!==trackReq||sid!==selected||lap!==lapChoice)return;wolfTrackPoints=data[0].points||[];wolfReferencePoints=data[1].points||[];updateTrack()}catch(e){if(req===trackReq)$('trackMap').textContent='Erro ao carregar: '+e.message}}
$('lapCompare').addEventListener('change',()=>{wolfZoom=1;drawTrack()});$('lapSelect').addEventListener('change',()=>{wolfZoom=1;stopReplay();$('trackReplayProgress').value='0';});
$('trackSector').addEventListener('change',()=>{wolfZoom=1;replayState.progress=0;updateTrack()});$('trackColor').addEventListener('change',updateTrack);$('trackShowRef').addEventListener('change',()=>{replayState.progress=0;updateTrack()});
$('trackZoomIn').addEventListener('click',()=>{wolfZoom=Math.min(10,wolfZoom*1.3);applyTrackZoom()});$('trackZoomOut').addEventListener('click',()=>{wolfZoom=Math.max(1,wolfZoom/1.3);applyTrackZoom()});$('trackZoomReset').addEventListener('click',()=>{wolfZoom=1;applyTrackZoom()});
$('trackReplayPlay').addEventListener('click',playReplay);$('trackReplayPause').addEventListener('click',stopReplay);$('trackReplayReset').addEventListener('click',()=>{stopReplay();replayState.progress=0;updateReplayMarkers()});$('trackReplayProgress').addEventListener('input',e=>{stopReplay();replayState.progress=(Number(e.target.value)||0)/1000;updateReplayMarkers()});$('trackReplaySpeed').addEventListener('change',()=>{if(replayState.playing){stopReplay();playReplay()}else updateReplayMarkers()});

