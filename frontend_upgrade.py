from pathlib import Path
from bs4 import BeautifulSoup
p=Path(__file__).parent/'dashboard.html'
soup=BeautifulSoup(p.read_text(encoding='utf-8'),'html.parser')
detail=soup.find(id='detail'); laps=soup.find(id='lapAnalysis'); panel=soup.find(id='trackMap').find_parent(class_='wolfnew')
# Put selectors and comparison at the top, followed by trace and all other components.
laps.extract();detail.insert(0,laps)
# Place track panel immediately under selector bar but before sector cards
panel.extract(); laps.find(class_='lapbar').insert_after(panel)
mapdiv=soup.find(id='trackMap')
mapdiv['style']='height:540px;touch-action:pan-y'
mapdiv.insert_before(BeautifulSoup('''<div class="track-toolbar">
<label for="trackSector">Trecho</label><select id="trackSector"><option value="all">Pista inteira</option><option value="1">Setor 1</option><option value="2">Setor 2</option><option value="3">Setor 3</option></select>
<label for="trackColor">Colorir</label><select id="trackColor"><option value="inputs">Freio / acelerador</option><option value="speed">Velocidade</option></select>
<button id="trackZoomIn" type="button">+ Zoom</button><button id="trackZoomOut" type="button">− Zoom</button><button id="trackZoomReset" type="button">Centralizar</button>
<label><input type="checkbox" id="trackShowRef" checked> Sobrepor comparação</label></div>
<div class="track-legend"><span style="color:#f0505f">■ Freio</span><span style="color:#38dd89">■ Acelerador</span><span style="color:#8fa8be">■ Neutro</span><span style="color:#9b8cff">┄ Referência</span> <small>Passe o mouse sobre o traçado para ver os comandos. Use a roda do mouse para zoom.</small></div>
<div id="trackConditions" class="track-conditions">Condições da pista: aguardando volta.</div>''','html.parser'))
# add styling
style=soup.new_tag('style');style.string='''
.track-toolbar{display:flex;align-items:center;gap:9px;flex-wrap:wrap;margin:12px 0}.track-toolbar button,.track-toolbar select{background:#122a3e;border:1px solid #45677d;color:#e8f7fc;border-radius:8px;padding:8px;cursor:pointer}.track-legend{display:flex;flex-wrap:wrap;gap:14px;align-items:center;color:#b6cee2;margin:10px 0}.track-conditions{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0}.track-chip{background:#132c40;border:1px solid #31536c;border-radius:9px;padding:9px 12px;line-height:1.4}.wolfmap{position:relative}.wolfmap svg{cursor:grab}.wolfmap svg:active{cursor:grabbing}@media(max-width:650px){.wolfmap{height:370px!important}}
''';soup.head.append(style)
# preserve javascript content by soup (script.string)
script=soup.new_tag('script');script.string=r'''
// Trace comparison and sector visualization: collected coordinates, actual controls.
let wolfZoom=1, wolfViewport=null, wolfTrackPoints=[], wolfReferencePoints=[],wolfSectorSelected='all';
const wf=(v,d=1)=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(d):'—';
function trackStats(points,sector){let arr=sector==='all'?points:points.filter(p=>Number(p.sector)===Number(sector));
 const first=arr[0],last=arr[arr.length-1];const avg=k=>{let nums=arr.map(v=>v[k]).filter(Number.isFinite);return nums.length?nums.reduce((a,b)=>a+b,0)/nums.length:null};
 // use end - start; negative fuel/energy recovery is not negative consumption
 let fuel=first&&last&&Number.isFinite(first.fuel_l)&&Number.isFinite(last.fuel_l)?Math.max(0,first.fuel_l-last.fuel_l):null;
 let en=first&&last&&Number.isFinite(first.virtual_energy)&&Number.isFinite(last.virtual_energy)?Math.max(0,(first.virtual_energy-last.virtual_energy)*100):null;
 return {arr,fuel,en,temp:avg('track_temp_c'),ambient:avg('ambient_temp_c'),rain:avg('rain_intensity'),wet:avg('track_wetness'),cloud:avg('cloud_coverage'),grip:avg('track_grip_level')};}
function trackColor(point){if($('trackColor').value==='speed'){let v=point.speed||0;return v>=220?'#43d6d4':v>=130?'#ffc064':'#ec6579'}
 if((point.brake||0)>.04)return '#f0505f';if((point.throttle||0)>.04)return '#38dd89';return '#8fa8be'}
function updateTrack(){const container=$('trackMap');let p=wolfTrackPoints,ref=wolfReferencePoints,sector=$('trackSector').value;let a=trackStats(p,sector);
 if(p.length<3){container.textContent='Sem coordenadas nesta volta. Grave uma nova sessão com o coletor atualizado.';$('trackConditions').textContent='Sem dados de posição para esta volta.';return}
 const shown=a.arr;if(shown.length<2){container.textContent='Setor sem coordenadas suficientes.';return}
 let showRef=$('trackShowRef').checked;let refShown=showRef?(sector==='all'?ref:ref.filter(q=>Number(q.sector)===Number(sector))):[];
 let all=[...shown,...refShown];let minx=Math.min(...all.map(q=>q.x)),maxx=Math.max(...all.map(q=>q.x)),minz=Math.min(...all.map(q=>q.z)),maxz=Math.max(...all.map(q=>q.z));
 let spanx=Math.max(maxx-minx,1),spanz=Math.max(maxz-minz,1),fit=Math.min(660/spanx,480/spanz),cx=(minx+maxx)/2,cz=(minz+maxz)/2;
 let xy=q=>[400+(q.x-cx)*fit,280-(q.z-cz)*fit],coords=q=>xy(q).map(v=>v.toFixed(1)).join(',');
 const segments=(pts,reference=false)=>pts.slice(1).map((q,i)=>{let prev=pts[i];if(q.sector!==prev.sector && sector==='all')return '';let [x1,y1]=xy(prev),[x2,y2]=xy(q);let description=`${reference?'Referência':'Volta '+lapChoice} | Setor ${q.sector} | Vel.: ${wf(q.speed)} km/h | Freio: ${wf((q.brake||0)*100,0)}% | Acelerador: ${wf((q.throttle||0)*100,0)}% | Tempo: ${wf(q.t,2)} s | Distância: ${wf(q.lap_distance_m,0)} m`;
 return `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${reference?'#ab8aff':trackColor(q)}" stroke-width="${reference?3:5}" ${reference?'stroke-dasharray="7 7"':''} stroke-linecap="round"><title>${esc(description)}</title></line>`}).join('');
 let svg=`<svg id="wolfTraceSvg" viewBox="0 0 800 560" xmlns="http://www.w3.org/2000/svg" aria-label="Traçado real e referência comparada"><g id="wolfTraceTransform">${segments(refShown,true)}${segments(shown)}<circle cx="${xy(shown[0])[0]}" cy="${xy(shown[0])[1]}" r="7" fill="#ffe58a"/><text x="${xy(shown[0])[0]+10}" y="${xy(shown[0])[1]-9}" fill="#ffe58a" font-size="14">Início</text></g></svg>`;
 container.innerHTML=svg;
 const chip=(name,value)=>`<div class="track-chip"><span class="muted">${name}</span><br><b>${value}</b></div>`;
 const weather=a.rain===null?'—':a.rain>.25?'Chuva':a.rain>.01?'Garoa / chuva leve':'Sem chuva registrada';
 $('trackConditions').innerHTML=chip('Trecho',sector==='all'?'Volta inteira':'Setor '+sector)+chip('Clima',weather)+chip('Temp. pista',wf(a.temp)+' °C')+chip('Ambiente',wf(a.ambient)+' °C')+chip('Umidade asfalto',a.wet===null?'—':wf(a.wet*100,0)+'%')+chip('Combustível consumido',a.fuel===null?'—':wf(a.fuel,2)+' L')+chip('Energia virtual consumida',a.en===null?'—':wf(a.en,2)+' p.p.')+chip('Amostras',String(shown.length));
 const av=k=>{let v=shown.map(q=>q[k]).filter(Number.isFinite);return v.length?wf(v.reduce((x,y)=>x+y,0)/v.length,2):'—'};
 $('liveMeasurements').textContent=`Cambagem dinâmica média: ${av('camber_deg')}°; suspensão dinâmica média: ${av('suspension_mm')} mm. Não representam valores estáticos de setup. Setores: telemetria oficial quando disponível; sem isso, estimados.`;
 let svgEl=$('wolfTraceSvg');svgEl.addEventListener('wheel',e=>{e.preventDefault();wolfZoom=Math.max(1,Math.min(10,wolfZoom*(e.deltaY<0?1.2:1/1.2)));applyTrackZoom()},{passive:false});applyTrackZoom();
}
function applyTrackZoom(){let el=$('wolfTraceTransform');if(!el)return;el.setAttribute('transform',`translate(${400*(1-wolfZoom)} ${280*(1-wolfZoom)}) scale(${wolfZoom})`)}
async function drawTrack(){let req=++trackReq;if(!selected||lapChoice===null)return;let sid=selected,lap=lapChoice;wolfTrackPoints=[];wolfReferencePoints=[];$('trackMap').textContent='Carregando traçados…';
 try{let endpoints=['/api/track?id='+sid+'&lap='+lap,compareChoice==='ideal'?'/api/track/ideal?id='+sid:'/api/track?id='+sid+'&lap='+Number(compareChoice)];let responses=await Promise.all(endpoints.map(u=>fetch(u)));let data=await Promise.all(responses.map(r=>r.json()));if(req!==trackReq||sid!==selected||lap!==lapChoice)return;wolfTrackPoints=data[0].points||[];wolfReferencePoints=data[1].points||[];updateTrack()}catch(e){if(req===trackReq)$('trackMap').textContent='Erro ao carregar: '+e.message}}
$('lapCompare').addEventListener('change',()=>{wolfZoom=1;drawTrack()});$('lapSelect').addEventListener('change',()=>{wolfZoom=1});
$('trackSector').addEventListener('change',()=>{wolfZoom=1;updateTrack()});$('trackColor').addEventListener('change',updateTrack);$('trackShowRef').addEventListener('change',updateTrack);
$('trackZoomIn').addEventListener('click',()=>{wolfZoom=Math.min(10,wolfZoom*1.3);applyTrackZoom()});$('trackZoomOut').addEventListener('click',()=>{wolfZoom=Math.max(1,wolfZoom/1.3);applyTrackZoom()});$('trackZoomReset').addEventListener('click',()=>{wolfZoom=1;applyTrackZoom()});
''';soup.body.append(script)
p.write_text(str(soup),encoding='utf-8')
print('frontend upgraded',p.stat().st_size)
