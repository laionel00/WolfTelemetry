(() => {
 const W=window.Wolf, p=W.prefs, en=p.lang==='en', t=(pt,eng)=>en?eng:pt
 W.speed=x=>Number.isFinite(x)&&p.speed==='mph'?x/1.609344:x
 W.temp=x=>Number.isFinite(x)&&p.temp==='°F'?x*1.8+32:x
 W.display=(key,x)=>['v','min','entry','final','low'].includes(key)?W.speed(x):key==='temp'?W.temp(x):x
 W.summary=data=>{
   for(const row of [...(data.sessions||[]),...(data.laps||[]),...(data.points||[])]){
     for(const k of ['max_speed','avg_speed','speed'])if(k in row)row[k]=W.speed(row[k])
     for(const k of ['track_temp_avg','track_temp_max','ambient_temp_avg','track_temp_c','ambient_temp_c'])if(k in row)row[k]=W.temp(row[k])
     for(const group of [...Object.values(row.wheels||{}),row.extra||{}]){
       for(const [k,stats] of Object.entries(group))if(k.endsWith('_c')&&stats)
         for(const field of Object.keys(stats))stats[field]=W.temp(stats[field])
     }
   }
   return data
 }
 async function save(update){
   const res=await fetch('/api/preferences',{method:'POST',headers:{'Content-Type':'application/json','X-Wolf':'preferences'},body:JSON.stringify(update)})
   if(!res.ok)throw Error(t('Falha ao salvar','Could not save'))
   Object.assign(p,await res.json())
 }
 function menu(){
   const side=document.querySelector('.side')
   if(!side)return
   const about=document.createElement('button'), info=document.createElement('dialog')
   about.type='button'
   about.title=t('Sobre o Wolf Telemetry','About Wolf Telemetry')
   about.setAttribute('aria-label',about.title)
   about.textContent='ⓘ'
   about.style.cssText='float:right;background:transparent;border:0;color:#97b4ca;padding:0 5px;font-size:18px;cursor:pointer'
   side.querySelector('.sub').prepend(about)
   info.style.cssText='width:min(400px,80vw);padding:22px;border:1px solid #355168;border-radius:15px;background:#101f30;color:#edf6ff;line-height:1.6'
   info.innerHTML=`<form method="dialog" style="float:right"><button aria-label="${t('Fechar','Close')}">×</button></form>
    <strong>Wolf Telemetry v3.0</strong>
    <p><a style="color:#61e5cb" target="_blank" rel="noopener noreferrer" href="https://github.com/laionel00/WolfTelemetry/issues/1">${t('Sugestões e comentários no GitHub','Feedback and suggestions on GitHub')} ↗</a></p>
    <details><summary style="cursor:pointer;color:#aacbf8">♡ ${t('Doar','Donate')} · Solana</summary>
    <input readonly aria-label="Solana" style="width:100%;box-sizing:border-box;margin:12px 0;font:12px Consolas,monospace" value="J9zLg47LgEG4FgovA89zWSz2P3GgQpEh8inR3BtN2VFJ">
    <button type="button">${t('Copiar endereço','Copy address')}</button> <output aria-live="polite"></output></details>`
   document.body.append(info)
   about.onclick=()=>info.showModal()
   const wallet=info.querySelector('input')
   wallet.onclick=()=>wallet.select()
   info.querySelector('details button').onclick=async()=>{
     wallet.select()
     let copied=false
     try{await navigator.clipboard.writeText(wallet.value);copied=true}
     catch{try{copied=document.execCommand('copy')}catch{}}
     info.querySelector('output').textContent=copied?t('Copiado','Copied'):t('Use Ctrl+C','Press Ctrl+C')
   }
   const button=document.createElement('button'),page=document.createElement('section')
   button.className='nav'
   button.dataset.settings='1'
   button.textContent=t('⚙ Configurações','⚙ Settings')
   button.style.cssText='width:100%;margin:0 0 12px;text-align:left'
   Array.from(side.querySelectorAll('.nav')).at(-1)?.after(button)
   if(!button.isConnected)side.querySelector('.sub').after(button)
   page.id='displayPreferences'
   page.hidden=true
   document.querySelector('.main').append(page)
   page.innerHTML=`<style>
    #displayPreferences{max-width:1080px;margin:auto;padding:8px 0 40px}
    #displayPreferences [hidden],#displayPreferences[hidden]{display:none!important}
    #displayPreferences h1{margin:6px 0 18px}
    #displayPreferences h2{font-size:18px;margin:0 0 15px}
    #displayPreferences .settingsCard{border:1px solid #2b455b;background:#102133;border-radius:15px;padding:clamp(14px,2vw,24px);margin-bottom:16px}
    #displayPreferences .settingsGrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,195px),1fr));gap:14px}
    #displayPreferences label,#displayPreferences small{font-size:13px;color:#adc6d9;line-height:1.5}
    #displayPreferences select{margin-top:6px;width:100%;padding:10px}
    #displayPreferences .usage{display:grid;gap:5px;background:#162c40;padding:14px;border-radius:10px}
    #displayPreferences .usage b{font-size:22px;font-variant-numeric:tabular-nums}
    #displayPreferences .usage:last-child b{color:#4be1bc}
    #displayPreferences .choice{display:flex;align-items:flex-start;gap:12px;cursor:pointer;border:1px solid #34506a;padding:14px;border-radius:10px;background:#12283a}
    #displayPreferences .choice:has(:checked){border-color:#38d4b0;background:#123632}
    #displayPreferences .choice b{display:block;color:#edf6ff;margin-bottom:4px;font-size:14px}
    #displayPreferences .choice input{accent-color:#3be3bb;width:16px;height:16px;flex:none;margin:3px 0}
    #displayPreferences .choice:last-child b{color:#ff9ca8}
    #displayPreferences output{display:block;margin:12px 0;line-height:1.55}
    #displayPreferences .review{margin-top:16px;border-top:1px solid #354759}
    #displayPreferences .review input{width:128px;margin:8px 10px 8px 0}
    #displayPreferences .danger{color:#ffb6bc;border-color:#944c5a}
    #displayPreferences .danger:disabled{opacity:.5}
    .side button.nav[aria-current=page]{border-color:#37dcb3;background:#13403b}
   </style>
   <div class="eyebrow">WOLF TELEMETRY　/　3.0</div><h1></h1>
   <form class="settingsCard"><div class="settingsGrid">
    <label>Idioma / Language<select name="lang"><option value="pt">Português</option><option value="en">English</option></select></label>
    <label><span></span><select name="speed"><option>km/h</option><option>mph</option></select></label>
    <label><span></span><select name="temp"><option>°C</option><option>°F</option></select></label>
    <label>Overlays<select name="icons"><option value="both"></option><option value="only"></option></select></label>
    <label><b></b><select name="font"><option>Consolas</option><option>Segoe UI</option><option>Arial</option><option>Tahoma</option></select></label>
    <label><b></b><select name="outline"><option value="1">1 px</option><option value="2">2 px</option><option value="0">0 px</option></select></label>
   </div><output></output><button style="background:#2edbb5;color:#071928"></button></form>`
   const f=page.querySelector('form')
   for(const field of f.querySelectorAll('select'))if(p[field.name])field.value=p[field.name]
   function localize(){
     const tr=(a,b)=>f.elements.lang.value==='en'?b:a
     page.querySelector('h1').textContent=tr('Configurações','Settings')
     f.querySelectorAll('span').forEach((e,i)=>e.textContent=i?tr('Temperatura','Temperature'):tr('Velocidade','Speed'))
     f.elements.font.previousElementSibling.textContent=tr('Fonte dos overlays','Overlay font')
     f.elements.outline.previousElementSibling.textContent=tr('Contorno sem fundo','Outline without background')
     f.elements.icons.options[0].text=tr('Ícone e nome','Icon and name')
     f.elements.icons.options[1].text=tr('Só ícone','Icon only')
     f.querySelector('button').textContent=p.lang?tr('Salvar configurações','Save settings'):tr('Salvar e continuar','Save and continue')
   }
   f.elements.lang.onchange=localize
   localize()
   const refresh=p.lang?historySettings(page):()=>{}
   side.addEventListener('click',e=>{
     if(!e.target.closest('.nav')||button.contains(e.target))return
     page.hidden=true
     button.removeAttribute('aria-current')
   },true)
   button.onclick=()=>{
     for(const id of ['historyPage','guidePage','dynPage','overlayPage'])document.getElementById(id).hidden=true
     page.hidden=false
     button.setAttribute('aria-current','page')
     window.scrollTo(0,0)
     refresh()
   }
   f.onsubmit=async e=>{
     e.preventDefault()
     try{
       await save(Object.fromEntries(new FormData(f)))
       location.reload()
     }catch(err){f.querySelector('output').textContent=err.message}
   }
   if(!p.lang)button.click()
 }
 function historySettings(page){
   const block=document.createElement('div')
   const modes=[
     ['best_sessions',t('Manter as melhores corridas','Keep best sessions'),
      t('Guarda as sessões completas que contêm os recordes, com todas as voltas e setups.','Keep complete record sessions, including all laps and setups.')],
     ['best_laps',t('Manter só as melhores voltas','Keep best laps only'),
      t('Guarda apenas a volta recordista de cada pista e modelo, com a telemetria. Apaga os setups.','Keep each record lap and its telemetry. Remove setups.')],
     ['all',t('Limpar tudo','Delete everything'),
      t('Esvazia o banco, incluindo todas as sessões, voltas, telemetria e setups.','Empty the database, including sessions, laps, telemetry and setups.')]
   ]
   block.innerHTML=`<section class="settingsCard">
     <h2>${t('Espaço em disco','Disk usage')}</h2>
     <div class="settingsGrid">${[t('Aplicativo','Application'),t('Banco de dados','Database'),t('Total em uso','Total in use')].map(name=>'<div class="usage"><small>'+name+'</small><b>—</b></div>').join('')}</div>
     <p><small>${t('Executável atual e banco local, incluindo arquivos temporários do SQLite. Versões de reserva não entram na soma.','Current executable and local database including SQLite side files. Backup versions are excluded.')}</small></p>
   </section>
   <section class="settingsCard">
     <h2>${t('Limpar banco de dados','Clean database')}</h2>
     <p>${t('O recorde é a volta válida mais rápida de cada combinação de pista e modelo de carro, incluindo treinos e classificações.','Records are the fastest valid laps per track and car model, including practice and qualifying.')}</p>
     <div class="settingsGrid">${modes.map(([id,name,detail])=>'<label class="choice"><input type="radio" name="retention" value="'+id+'"><span><b>'+name+'</b>'+detail+'</span></label>').join('')}</div>
     <p><small>${t('Todas as opções apagam as marcações de favoritas, a biblioteca de referências e as preferências do Coach. Favoritar não protege uma sessão ou volta. Suas configurações de exibição e overlays ficam salvas.','All options remove favorite marks, the reference library and Coach preferences. Stars do not protect laps or sessions. Display and overlay settings stay intact.')}</small></p>
     <div class="review" hidden>
       <output aria-live="polite"></output>
       <div hidden><label>${t('Pare o gravador e digite LIMPAR para confirmar. A exclusão é definitiva.','Stop recording and type LIMPAR to confirm. Deletion is permanent.')}<br><input autocomplete="off" placeholder="LIMPAR"></label>
       <button class="danger" disabled></button><button class="cancel">${t('Cancelar','Cancel')}</button></div>
     </div>
   </section>`
   page.append(block)
   const review=block.querySelector('.review'),out=review.querySelector('output'),controls=review.querySelector('div')
   const input=review.querySelector('input'),apply=review.querySelector('.danger'),cancel=review.querySelector('.cancel')
   const radios=[...block.querySelectorAll('[name=retention]')]
   let pending=null,seq=0,busy=false
   function format(bytes){
     const units=['B','KB','MB','GB','TB']
     let i=0
     while(bytes>=1024&&i<4){bytes/=1024;i++}
     return bytes.toLocaleString(en?'en-US':'pt-BR',{maximumFractionDigits:2})+' '+units[i]
   }
   async function refresh(){
     try{
       const r=await fetch('/api/storage')
       if(!r.ok)throw Error()
       const data=await r.json()
       block.querySelectorAll('.usage b').forEach((el,i)=>el.textContent=format(data[['app','database','total'][i]]))
     }catch{block.querySelectorAll('.usage b').forEach(el=>el.textContent='—')}
   }
   async function request(mode,preview){
     const res=await fetch('/api/clear'+(preview?'':'/preview'),{method:'POST',headers:{'Content-Type':'application/json','X-Wolf':'history'},body:JSON.stringify(preview?{mode,preview,confirm:'LIMPAR'}:{mode})})
     const data=await res.json()
     if(!res.ok)throw Error(data.error||'HTTP '+res.status)
     return data
   }
   function reset(){
     seq++;pending=null;input.value='';apply.disabled=true
     controls.hidden=true;review.hidden=true
     radios.forEach(r=>r.checked=false)
   }
   cancel.onclick=reset
   for(const radio of radios)radio.onchange=async()=>{
     const id=++seq,mode=radio.value
     pending=null;review.hidden=false;controls.hidden=true;input.value='';apply.disabled=true
     out.textContent=t('Calculando a prévia…','Calculating preview…')
     try{
       const plan=await request(mode)
       if(id!==seq)return
       pending={mode,plan}
       const removed=plan.sessions-plan.kept
       out.textContent=t('Sessões mantidas: ','Sessions kept: ')+plan.kept+' / '+plan.sessions+
         t('   ·   Sessões excluídas: ','   ·   Sessions removed: ')+removed+
         t('   ·   Voltas registradas mantidas: ','   ·   Recorded laps kept: ')+plan.laps+' / '+plan.timed+
         t('   ·   Importações excluídas: ','   ·   Imports removed: ')+plan.imports
       apply.textContent=mode==='all'?t('Apagar tudo','Delete everything'):t('Excluir o restante','Delete the rest')
       controls.hidden=false
     }catch(err){if(id===seq)out.textContent=err.message}
   }
   input.oninput=()=>apply.disabled=input.value!=='LIMPAR'||!pending||busy
   apply.onclick=async()=>{
     if(busy||!pending||input.value!=='LIMPAR')return
     busy=true;apply.disabled=true;cancel.disabled=true;input.disabled=true
     radios.forEach(r=>r.disabled=true)
     out.textContent=t('Limpando e compactando o banco…','Cleaning and compacting the database…')
     try{
       const result=await request(pending.mode,pending.plan)
       sessionStorage.setItem('wolfCleanup',result.compacted?'done':'pending')
       location.reload()
     }catch(err){
       busy=false;cancel.disabled=false;input.disabled=false;input.value=''
       radios.forEach(r=>r.disabled=false)
       out.textContent=err.message
     }
   }
   const message=sessionStorage.getItem('wolfCleanup')
   if(message){
     sessionStorage.removeItem('wolfCleanup')
     review.hidden=false
     out.textContent=message==='done'?t('Limpeza concluída. O banco foi compactado.','Cleanup complete. Database compacted.'):t('Limpeza concluída. A compactação não terminou.','Cleanup complete. Compaction was deferred.')
     queueMicrotask(()=>page.parentElement&&document.querySelector('.side button[data-settings]').click())
   }
   return refresh
 }
 function capture(){
   const target=document.querySelector('#capture')
   if(!target||location.search.includes('live=1'))return
   const section=document.createElement('details')
   section.innerHTML='<summary>'+t('Captura dos overlays','Overlay recording')+'</summary><p style="color:#ffc674">'+t('Consome mais CPU e espaço em disco. Até 100 Hz com o gravador ativo, mesmo com os painéis ocultos. Desmarque todos para parar.','Uses more CPU and disk space. Up to 100 Hz while recording, including hidden panels. Clear all to stop.')+'</p><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:9px"></div><p><button>'+t('Exportar sessão selecionada · JSONL','Export selected session · JSONL')+'</button> <output></output></p>'
   target.after(section)
   const output=section.querySelector('output'),grid=section.querySelector('div')
   for(const [key,icon] of Object.entries(W.icons)){
     const label=document.createElement('label'),box=document.createElement('input')
     box.type='checkbox';box.value=key;box.checked=p.capture?.includes(key)||false
     label.append(box,' '+icon+' '+(en?W.english:W.titles)[key]);grid.append(label)
   }
   grid.onchange=async e=>{
     const boxes=[...grid.querySelectorAll('input')]
     boxes.forEach(b=>b.disabled=true)
     try{
       const capture=boxes.filter(b=>b.checked).map(b=>b.value)
       await save({capture})
       output.textContent=capture.length+' '+t('selecionados','selected')
     }catch(err){e.target.checked=!e.target.checked;output.textContent=err.message}
     finally{boxes.forEach(b=>b.disabled=false)}
   }
   section.querySelector('button').onclick=async function(){
     const id=document.querySelector('#sid')?.value
     if(!id){output.textContent=t('Selecione uma sessão','Choose a session');return}
     this.disabled=true
     try{
       let offset=0,count=0,parts=[]
       for(;;){
         const r=await fetch('/api/overlay-samples?id='+encodeURIComponent(id)+'&offset='+offset)
         if(!r.ok)throw Error('HTTP '+r.status)
         const rows=await r.json()
         if(!rows.length)break
         offset=rows.at(-1).offset;count+=rows.length
         parts.push(new Blob([rows.map(row=>JSON.stringify(row)+'\n').join('')]))
         output.textContent=String(count)
         if(rows.length<500)break
       }
       if(!count){output.textContent=t('Sem amostras','No samples');return}
       const a=document.createElement('a')
       a.href=URL.createObjectURL(new Blob(parts,{type:'application/x-ndjson'}))
       a.download='Wolf-HUD-'+id+'.jsonl';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000)
     }catch(err){output.textContent=err.message}
     finally{this.disabled=false}
   }
 }
 function cursor(){
   const bar=document.createElement('div')
   bar.style.cssText='position:fixed;pointer-events:none;z-index:99999;width:1px;background:#fff9cb;box-shadow:0 0 3px #000;display:none'
   document.body.append(bar)
   const hide=()=>bar.style.display='none'
   document.addEventListener('pointermove',e=>{
     const el=e.target.closest('canvas:not(#map),svg:not(#wolfTraceSvg)')
     if(!el||el.closest('#plots,#wolfSyncChart')||el.clientWidth<100)return hide()
     const r=el.getBoundingClientRect()
     Object.assign(bar.style,{display:'block',top:r.top+'px',left:e.clientX+'px',height:r.height+'px'})
   },{passive:true})
   document.addEventListener('pointerleave',hide)
   document.addEventListener('scroll',hide,true)
 }
 document.addEventListener('DOMContentLoaded',()=>{menu();capture();cursor();translate()})
 function translate(){
   const words={
    'Travar posições':'Lock positions','Ocultar ao pausar o jogo':'Hide when paused','Prévias simuladas':'Simulated previews','Restaurar cores':'Reset colors','Paleta':'Palette','Faixa':'Range','Faixa ideal':'Ideal range','Cor':'Color','Frio':'Cold','Aquecendo':'Warming up','Quente':'Hot','Acima do limite':'Over limit','Modo avançado':'Advanced mode','Visão dos pneus':'Tyre view','Tempo real':'Real time','Última volta completa':'Last complete lap','Excesso de entrada':'Entry speed excess','Avisar antes':'Advance warning','Tom base':'Base frequency','Intervalo mínimo':'Minimum interval','Mostrar no painel':'Show on panel','Mostrar média e pico da frenagem':'Show average and peak braking','Edite os limites em':'Edit thresholds in','As faixas vizinhas se ajustam juntas.':'Adjacent ranges update together.','Restaurar temperaturas de fábrica':'Reset default temperatures','Cores personalizadas':'Custom colors','Estável até':'Stable up to','por volta':'per lap','Ativar todos':'Enable all','Desligar todos':'Turn all off','Fixos · clique em Editar posições para mover.':'Locked · click Edit positions to move.','Edição · arraste pela área do painel e solte para salvar.':'Editing · drag a panel and release to save.','Posições travadas · desative a trava para editar.':'Positions locked · unlock to edit.','Sem amostras deste canal no trecho.':'No samples for this channel in this section.','Aguardando a primeira sessão':'Waiting for the first session','Início':'Start','Fim':'End','Consumo':'Usage','Configurar':'Configure','Classificação':'Standings','Pico':'Peak','Dianteiro esquerdo':'Front left','Dianteiro direito':'Front right','Traseiro esquerdo':'Rear left','Traseiro direito':'Rear right','Câmera':'Camera','livre':'free','Arraste para mover · roda do mouse para zoom':'Drag to pan · scroll to zoom','Bordas estimadas · sem dados laterais, largura ilustrativa de 12 m.':'Estimated edges · 12 m illustrative width when lateral data is missing.','Cor por':'Color by','Comparada':'Comparison','Ponto da volta selecionada':'Selected lap position','Comparar':'Compare','Ativar todos':'Enable all','Posições travadas':'Positions locked','Restaurar posições':'Reset positions','ativos':'active','Largura':'Width','Altura':'Height','Mostrar':'Show','Tamanho':'Size','Modelo':'Model','Aviso':'Alert','Troca':'Shift','Frenagem':'Braking','Chuva':'Rain','Umidade':'Humidity','Aderência':'Grip','Clima':'Weather','Aceleração':'Acceleration','Frenagens':'Braking events','Carregando':'Loading','Verificando':'Checking','Sem dados':'No data','Aguardando LMU':'Waiting for LMU','Volta rápida':'Fast lap','Distância relativa no circuito':'Relative distance on track','Métricas':'Metrics','Gráficos':'Charts','Gravação':'Recording','Referência ativa':'Active reference','Comparação':'Comparison','Clique em qualquer volta para fixar os valores.':'Click a lap to pin values.','Limpar seleção':'Clear selection','seleção fixa':'pinned','Maior':'Highest','Menor':'Lowest','Última':'Last','Tempo total de frenagem':'Total braking time','Entrada rápida':'Fast entry','Aproximação':'Approach','Ponto de freio':'Braking point','Freio antecipado':'Early braking','Freio atrasado':'Late braking','Aceleração atrasada':'Late throttle','Salvar alterações':'Save changes','Abrir':'Open','Ativo':'Active','Inativo':'Inactive','ÓLEO':'OIL','ÁGUA':'WATER','ROLANDO':'COASTING','Abastecer':'Refuel','Ajustes':'Settings','Carga':'Load','Suspensão':'Suspension','Direção':'Steering','Temperatura de carcaça dos pneus':'Tyre carcass temperature','Temperatura dos discos de freio':'Brake disc temperature','Temperatura do motor':'Engine temperature','Uso dos comandos':'Inputs','Força G':'G force','Setores':'Sectors','Volta de referência':'Reference lap','Mais rápida':'Fastest','Configuração':'Settings',
    'Pontos':'Markers','Frenagem':'Braking','Ápice estimado':'Estimated apex','Saída':'Exit','Bordas estimadas':'Estimated edges','Seguir azul':'Follow blue','Seguir laranja':'Follow orange','Reiniciar':'Reset','Entrada':'Entry','Mínima':'Minimum','Traçado':'Track','Diferença':'Difference','Dianteira':'Front','Traseira':'Rear','Altura por roda':'Ride height','Estabilidade':'Stability','Ângulo':'Angle','Média':'Average','Máxima':'Maximum','Amostras':'Samples','Distância':'Distance','Duração':'Duration','Desgaste':'Wear','Pressão':'Pressure','Temperatura':'Temperature','Água':'Water','Óleo':'Oil','Tempo de volta':'Lap time','Volta ideal':'Ideal lap','Melhor volta':'Best lap','Delta de volta':'Lap delta','Velocidade máxima':'Top speed',
    'Histórico de sessões':'Session history','Dicas de setup':'Setup tips','Dinâmica Veicular':'Vehicle dynamics','Voltas de Referência':'Reference laps',
    'Histórico de corridas':'Race history','Sessões no banco':'Recorded sessions','Voltas identificadas':'Recorded laps','Velocidade máxima / sessão':'Top speed / session','Suas sessões':'Your sessions','Filtrar por dia':'Filter by date','Todos':'All','Selecione uma sessão':'Select a session','Escolha uma corrida à esquerda':'Choose a race on the left','Atualizar':'Refresh','Análise de volta selecionada':'Selected lap analysis','Comparação com volta ideal':'Ideal lap comparison','Comparar com':'Compare with','Volta ideal (melhores setores)':'Ideal lap (best sectors)','Traçado e setup':'Track and setup','Métricas e gráficos':'Metrics and charts','Traçado da volta e setup do carro':'Lap trace and car setup','Traçado — volta selecionada':'Selected lap trace','Trecho':'Section','Pista inteira':'Full track','Setor':'Sector','Colorir':'Color by','Freio / acelerador':'Brake / throttle','Velocidade':'Speed','Câmera livre':'Free camera','Ampliar mapa':'Expand map','Centralizar':'Center','Sobrepor comparação':'Show comparison','Reproduzir':'Play','Pausar':'Pause','Volta selecionada':'Selected lap','Volta comparada':'Comparison lap',
    'Volta':'Lap','Voltas':'Laps','Sessão':'Session','Carro':'Car','Pista':'Track','Piloto':'Driver','Melhor':'Best','Tempo':'Time','Cancelar':'Cancel','Continuar':'Continue','Salvar':'Save','Excluir':'Delete','Fechar':'Close','Ativar':'Enable','Desativar':'Disable','Iniciar':'Start','Parar':'Stop','Gravação LMU':'LMU recording','Status do sistema':'System status','Iniciar gravação ao abrir o Wolf Telemetry':'Start recording when opening Wolf Telemetry','Memória RAM':'RAM','Configurar':'Configure','Escala':'Scale','Opacidade':'Opacity','Editar posições':'Edit positions','Fixar e jogar':'Lock and drive','Ativos':'Active','Inativos':'Inactive','ativar todos':'enable all','Desativar todos':'Disable all',
    'Captura dinâmica':'Dynamic capture','Até 100 Hz • A gravação normal continua com a captura dinâmica desligada.':'Up to 100 Hz • Normal recording continues when dynamic capture is off.','Plataforma experimental e overlay':'Experimental platform and overlay','Abrir overlay':'Open overlay','Volta inteira':'Full lap','Laboratório de setup':'Setup lab','Academia • Como ler uma frenagem':'Academy • Reading a braking event','Rampa de freio':'Brake ramp','Ligada':'On','Desligada':'Off','Medida':'Metric','Atual':'Current','Acelerador':'Throttle','Freio':'Brake','Freios':'Brakes','Marcha':'Gear','Volante':'Steering','Motor':'Engine','Pneus':'Tyres','Combustível':'Fuel','Conexão':'Connection','Integridade':'Damage','Alívio e rolagem':'Lift and coast','Pedais':'Pedals','Últimos 6 s':'Last 6 s','Biblioteca':'Library','Análise por curva':'Corner analysis','Treinador e áudio':'Coach and audio','Voltas com tempo válido':'Valid laps','Favoritas':'Favorites','Selecione uma volta':'Select a lap','Nome':'Name','Favorita':'Favorite','Salvar dados':'Save details','Usar esta volta':'Use this lap','Usar volta ideal da sessão':'Use session ideal lap','Excluir da biblioteca':'Remove from library','Exportar volta com metadados':'Export lap with metadata','Referência ativa':'Active reference','Melhor pessoal':'Personal best','Volta ideal da sessão selecionada':'Selected session ideal lap','Melhor da sessão atual':'Current session best','Última válida':'Last valid lap','Melhor histórica':'All-time best','Selecionada manualmente':'Manual selection','De outro piloto':'Another driver','Aplicar referência':'Apply reference','Importar':'Import','Comparar com a referência ativa':'Compare with active reference','Comparar':'Compare','Seguir última volta':'Follow last lap','Distância na pista':'Track distance','Referência':'Reference','Maiores perdas por trecho':'Biggest losses by section','Frenagens · atual e referência':'Braking · current and reference','Detecção e janela de comparação':'Detection and comparison window','Avisos do Corner Coach':'Corner Coach alerts','Salvar configurações':'Save settings'
   }
   document.documentElement.lang=en?'en':'pt-BR'
   const pattern=new RegExp('(?<![\\p{L}])('+Object.keys(words).sort((a,b)=>b.length-a.length).map(k=>k.replace(/[().]/g,'\\$&')).join('|')+')(?![\\p{L}])','gu')
   function change(node){
     if(!node.parentElement||node.parentElement.closest('script,style,textarea,code,pre,[contenteditable],option:not([value]),#displayPreferences'))return
     let v=node.data
     if(en)v=v.replace(pattern,k=>words[k])
     if(!node.parentElement.closest('.hint,.hudDemo,#options')&&!/80–1[01]0|^1[01]0 °C$/.test(v)){
       if(p.speed==='mph')v=v.replaceAll('km/h','mph')
       if(p.temp==='°F')v=v.replaceAll('°C','°F')
     }
     if(v!==node.data)node.data=v
   }
   function scan(root){
     if(root.nodeType===3)return change(root)
     const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT)
     while(walker.nextNode())change(walker.currentNode)
   }
   if(en){
     const search=document.querySelector('#hudSearch')
     if(search)search.placeholder='Search overlays'
   }
   scan(document.body)
   new MutationObserver(records=>{
     for(const r of records)if(r.type==='characterData')change(r.target);else r.addedNodes.forEach(scan)
   }).observe(document.body,{childList:true,subtree:true,characterData:true})
 }
})()
