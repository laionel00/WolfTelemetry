
// Extra read-only LMU REST snapshots: baseline and exact formatted values.
async function refreshAutoSetup(){
 if(!selected)return;
 const status=$('setupAutoStatus'),target=$('setupAutoValues');
 try{
  const r=await fetch('/api/setup/snapshots?id='+selected);
  if(!r.ok)throw new Error('HTTP '+r.status);
  const data=await r.json(), all=data.snapshots||[];
  const snap=all.find(x=>lapChoice===null||x.lap<=lapChoice);
  if(!snap){status.textContent='Ainda não há leituras REST nesta sessão. Verifique LMU aberto, Enable Plugins e porta REST 6397.';target.innerHTML='<tr><td colspan="3">Sem valores de garagem gravados.</td></tr>';return;}
  const entries=Object.entries(snap.settings||{});
  status.textContent=`Setup automático: ${entries.length} parâmetros na volta ${snap.lap} | ${snap.captured_at} | origem: ${snap.endpoint} | ${all.length} revisões guardadas (últimas 40).`;
  target.innerHTML=entries.slice(0,250).map(([name,x])=>`<tr><td>${esc(name)}</td><td>${esc(String(x.value??'—'))}</td><td>${esc(String(x.display??'—'))}</td></tr>`).join('')||'<tr><td colspan="3">Snapshot vazio.</td></tr>';
 }catch(e){status.textContent='Não foi possível consultar o histórico REST: '+e.message}
}
const _wolfSelectSessionAuto=selectSession;
selectSession=async function(id){await _wolfSelectSessionAuto(id);if(selected===id)refreshAutoSetup()};
$('lapSelect').addEventListener('change',refreshAutoSetup);
