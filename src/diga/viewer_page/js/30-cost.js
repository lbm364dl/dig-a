/* ---------------- cost (R39): per book and per unit, from costs.jsonl (folio cost). Not in the online copy. ---------------- */
const CO={sort:"order",up:false,data:null};
const usd=v=>v==null?"\u2013":"$"+(v>=100?Math.round(v).toLocaleString("en"):v.toFixed(2));
const dur=s=>s==null?"\u2013":s<3600?Math.round(s/60)+" min":(s/3600).toFixed(1)+" h";
const ktok=v=>v>=1e6?(v/1e6).toFixed(1)+"M":v>=1e3?Math.round(v/1e3)+"k":String(v||0);
if(!window.FOLIO_STATIC)$("#costBtn").style.display="";
$("#costBtn").onclick=async()=>{$("#costDlg").showModal();$("#costT").textContent="Cost of "+S.slug;$("#costB").innerHTML='<div class="rvload"><i></i>loading ...</div>';
  try{CO.data=await api("/api/costs",{slug:S.slug});renderCost()}catch(e){$("#costB").innerHTML=`<div class="warn">${esc(e.message)}</div>`}};
const COLS=[["order","Unit","l"],["pages","Pages",""],["wall","Wall",""],["model","Model","l"],["tok","Tokens",""],["usd","Dollars",""],["week","Week",""],["vlm","VLM calls",""],["gpu","GPU s",""]];
function costKey(r,k){switch(k){case"order":return r._i;case"pages":return (r.pages||[]).length;case"wall":return r.wall_s;case"model":return Object.keys(r.models||{}).join();
  case"tok":return Object.values(r.tokens||{}).reduce((a,b)=>a+b,0);case"usd":return r.total_usd;case"week":return (r.subscription_pct||{}).pct??-1;case"vlm":return (r.vlm||{}).calls||0;case"gpu":return gpuS(r)}}
const gpuS=r=>Object.entries(r.local_sec||{}).filter(([k])=>/gpu|layout|pin/.test(k)).reduce((a,[,v])=>a+v,0);
function renderCost(){const d=CO.data,b=$("#costB");
  if(!d.units.length){b.innerHTML=`<div class="empty2">Nothing measured for this book yet. Run <code>dig-a cost units ${esc(S.slug)}</code> to work it out from the agents' transcripts.</div>`;return}
  const w=d.week,rows=d.units.map((r,i)=>({...r,_i:i}));
  rows.sort((a,b2)=>{const x=costKey(a,CO.sort),y=costKey(b2,CO.sort);return (x<y?-1:x>y?1:0)*(CO.up?1:-1)*(CO.sort==="order"||CO.sort==="model"?-1:1)});
  const mx=Math.max(...rows.map(r=>r.total_usd||0),0.01),mt=Math.max(...rows.map(r=>costKey(r,"tok")),1);
  b.innerHTML=`<div class="cst">
    <div><b>${d.done}</b><span>units done${d.units.length>d.done?`, ${d.units.length-d.done} released`:""}</span></div>
    <div><b>${usd(d.usd)}</b><span data-tip="${esc(`API list prices of ${esc(d.prices.date)}; units ${usd(d.unit_usd)}, their share of start-up and steps ${usd(d.overhead_usd)}`)}">API-equivalent, done units</span></div>
    <div><b>${usd(d.median_usd)}</b><span>median a unit</span></div>
    <div><b>${usd(d.per_page_usd)}</b><span>a page (${d.pages_done} pages)</span></div>
    <div><b>${w.pct.toFixed(1)}%</b><span class="rng" data-tip="${esc(`the range comes from the whole-percent readings of /usage${w.borrowed?"; some accounts have no readings of their own and borrow another account's rate":""}${w.unknown?`; ${w.unknown} units with no estimate`:""}`)}">${w.lo.toFixed(1)}\u2013${w.hi.toFixed(1)}% of a weekly limit${w.borrowed?" (partly borrowed)":""}</span></div>
    <div><b>${d.vlm_calls}</b><span>vision-model calls</span></div>
    <div><b>${dur(d.median_wall_s)}</b><span>median wall a unit</span></div></div>
  <div class="cwrap"><table class="ct"><thead><tr>${COLS.map(([k,l,c])=>`<th data-k="${k}" class="${c}${CO.sort===k?" on"+((CO.up!==(k==="order"||k==="model"))?" up":""):""}" data-tip="Sort by ${esc(l.toLowerCase())}">${l}</th>`).join("")}</tr></thead><tbody>
  ${rows.map(r=>{const t=r.tokens||{},tt=costKey(r,"tok"),ov=(r.total_usd||0)-(r.usd||0),sp=r.subscription_pct,g=gpuS(r),pg=r.pages||[];
    const md=Object.entries(r.models||{}).map(([m,n])=>m.replace(/^claude-/,"")).join(", ");
    return`<tr class="${r.status==="done"?"":"rel"}"><td class="l u" data-tip="${esc(r.attempts.map(a=>`${esc(a.by)}: ${esc(a.claimed.slice(5,16).replace("T"," "))} to ${esc((a.ended||"").slice(11,16))}, ${esc(a.end)}, ${usd(a.usd)}`).join("\n"))}">${esc(r.unit)}${r.status==="done"?"":` <span class="tag f">${esc(r.status)}</span>`}</td>
     <td>${pg.length?(pg.length>1?`${pg[0]}\u2013${pg[pg.length-1]}`:pg[0]):"\u2013"}</td><td>${dur(r.wall_s)}</td><td class="l mdl">${esc(md)}</td>
     <td data-tip="${esc(`cache read ${ktok(t.cache_read)}, cache write ${ktok((t.cache_write_5m||0)+(t.cache_write_1h||0))}, input ${ktok(t.input)}, output ${ktok(t.output)}; ${r.tool_calls} tool calls`)}"><span class="cbar tk" style="width:${Math.max(8,tt/mt*90)}px"><i class="r" style="width:${100*(t.cache_read||0)/tt}%"></i><i class="w" style="width:${100*((t.cache_write_5m||0)+(t.cache_write_1h||0))/tt}%"></i><i class="x" style="width:${100*((t.input||0)+(t.output||0))/tt}%"></i></span>${ktok(tt)}</td>
     <td data-tip="${esc(`the unit ${usd(r.usd)}, its share of the run's start-up and steps ${usd(ov)}`)}"><span class="cbar"><i class="a" style="width:${(r.usd||0)/mx*100}%"></i><i class="o" style="width:${ov/mx*100}%"></i></span>${usd(r.total_usd)}</td>
     <td data-tip="${esc(sp?`${sp.lo}\u2013${sp.hi}% (from ${sp.points} readings${sp.borrowed?", borrowed rate":""})`:"no estimate")}">${sp?sp.pct.toFixed(2)+"%":"\u2013"}</td>
     <td data-tip="${esc(`${ktok((r.vlm||{}).input_tokens)} in, ${ktok((r.vlm||{}).output_tokens)} out`)}">${(r.vlm||{}).calls||0}</td><td data-tip="${esc(Object.entries(r.local_sec||{}).map(([k,v])=>`${k} ${Math.round(v)} s`).join(", ")||"none recorded")}">${g?Math.round(g):"\u2013"}</td></tr>`}).join("")}</tbody></table></div>
  <div class="dim" style="font-size:11px;margin-top:6px">Bars: dollars (dark, the unit; light, its share of start-up and steps); tokens (grey cache reads, amber cache writes, dark input and output). Prices ${esc(d.prices.date)}. As of the last <code>dig-a cost</code> run; docs/cost.md says what is measured and what is not.</div>`;
  b.querySelectorAll("th[data-k]").forEach(th=>th.onclick=()=>{const k=th.dataset.k;if(CO.sort===k)CO.up=!CO.up;else{CO.sort=k;CO.up=false}renderCost()})}

/* start */
async function openFromHash(first){
  /* #slug, #slug/pNNN, #slug/pNNN/element, and from the review list also #slug/pNNN/element/row and #slug/pNNN/element/row/col (that cell picked) */
  const h=decodeURIComponent(location.hash.slice(1));const m=h.match(/^([\w.-]+)(?:\/p(\d+))?(?:\/([\w.-]+))?(?:\/([\w.-]+))?(?:\/([^\/]+))?/);
  if(!first&&(!m||h===hashNow()||h===S.ref)){if(RV.land)await land();return}   // our own setHash, or nothing to follow
  let slug=m&&S.books.find(b=>b.slug===m[1])?m[1]:(S.books.find(b=>b.slug.startsWith("tabgen"))||S.books.find(b=>b.elements_on_disk>0)||S.books[0]).slug;
  if(m&&m[2]&&m[1]===slug){S.wantRef=m[3]?`${slug}/p${m[2]}/${m[3]}`:null;if(first||slug!==S.slug)await openBook(slug,true);else loadNotes();await openPage(+m[2]);
    if(m[3]&&S.ref===`${slug}/p${m[2]}/${m[3]}`&&treeToRef(S.ref)){renderBoxes();renderCells();renderPageTab();docSync()}   /* an address that names a part: entered */
    if(m[4]||RV.land)await land(m[4],m[5])}
  else if(first||slug!==S.slug)await openBook(slug);
}
(async()=>{
  /* the server may be restarting (code changed, or busy): try again until it answers, saying so */
  for(let i=0;;i++){try{await loadBooks();break}catch(e){status(window.FOLIO_STATIC&&/401|sign in|login/i.test(String(e.message||e.status||""))?"sign in to see the books":window.FOLIO_STATIC?`connecting${i?` (try ${i+1})`:""} …`:`waiting for the viewer server${i?` (try ${i+1})`:""} …`,window.FOLIO_STATIC?"":"new");await new Promise(r=>setTimeout(r,Math.min(8000,1000*(i+1))))}}
  await openFromHash(true);
  addEventListener("hashchange",()=>openFromHash(false).catch(e=>status(e.message,"new")));   // a pasted link or the back button
  setTimeout(()=>reviewLoad().catch(()=>{}),800);   // the Review count in the top bar
})().catch(e=>status(e.message,"new"));
