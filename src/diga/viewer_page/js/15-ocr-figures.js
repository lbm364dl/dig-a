/* ---------------- R41: cells where the page's OCR reads another figure than the settled value. A list in table order, a bar
   with the count and a stepper (, and .), a filter (x) that shows only them, and a card with every reading of the picked one ---------------- */
const OCR_OFF=/^(near|wider|differs)$/;
const ENGINE={paddle:"PaddleOCR",rapid:"RapidOCR"};
function cropReads(o){const c=o.crop||{};return Object.entries(c).filter(([e,v])=>e!=="dpi"&&v!=null&&v!=="")}
function settledShort(o){const s=o.settled||{};return s.how==="corrected"?"corrected from the print":s.how==="reconciled"?"reconciled, not looked at":s.how==="reading"?(s.reader==="vlm"?"vision model":vlmLabel(s.reader)||(/^(import|agent|typed)$/.test(s.reader||"")?"typed by agent":"a reading")):"first reading"}
function settledSay(o){const s=o.settled||{},who=b=>b?whoOf(b).t:"someone";
  if(s.how==="corrected")return`corrected by ${who(s.by)}${s.before!=null&&s.before!==""?` from ‘${s.before}’`:""}${s.seen?`, typed from the print (‘${String(s.seen).slice(0,80)}’)`:""}`;
  if(s.how==="reconciled")return`reconciled by ${who(s.by)}${s.before!=null&&s.before!==""?` from ‘${s.before}’`:""}, not looked at: read so by ${(s.families||[]).join(", ")||"a reading"}, and the sum ${s.relation||""} closes only with it`;
  if(s.how==="reading"){if(isVlmReader(s.reader))return`read by ${vlmLabel(s.reader)}${s.model?" "+s.model.split("/").pop():""}`;
    if(/^(import|agent|typed)$/.test(s.reader||""))return`typed by an agent (${who(s.by)}) from the scan`;return`from ${s.says||s.reader||"a reading"}`}
  return"from the reading the table was built on"}
function checkSay(c){const k=c.checked;if(!k)return["Not yet checked against the print",""];
  const by=k.by?whoOf(k.by).t:"someone";
  if(k.how==="misprint kept")return["Misprint kept",`by ${by}: the book prints it so`];
  if(k.how==="typed from the print")return["Typed from the print",`by ${by}`];
  return["Confirmed against the print",`by ${by} (${k.how})`]}
function ocrBuild(){S.ocrList=[];S.ocrMap=new Map();const C=S.cells,el=S.el;if(!C||!C.pinned||!el||C.ref!==el.ref)return;
  const ri=new Map(el.rows.map((r,i)=>[r.id,i])),ci=new Map(el.columns.map((c,i)=>[c.id,i]));
  /* boxes made before the table last changed: still the list while its rows and columns are the same (a figure corrected here
     makes the pin out of date, and the reviewer is in the middle of the list) */
  if(C.stale&&!C.cells.every(c=>ri.has(c.row)&&ci.has(c.col)))return;
  /* confirmed in this session: done at once (the write follows a few seconds later, or has just landed) */
  const mine=k=>(S.pend&&S.pend.ref===el.ref&&S.pend.key===k)||(S.wrote&&S.wrote.has(el.ref+"#"+k));
  const l=C.cells.filter(c=>OCR_OFF.test(c.status)&&c.story).map(c=>({c,key:cellKey(c),ok:!!c.checked&&!C.doubts[cellKey(c)],mine:mine(cellKey(c))}));
  l.sort((a,b)=>(ri.get(a.c.row)??1e9)-(ri.get(b.c.row)??1e9)||(ci.get(a.c.col)??0)-(ci.get(b.c.col)??0));
  S.ocrList=l;for(const x of l)S.ocrMap.set(x.key,x)}
/* checked: on the record, or confirmed here a moment ago */
const xDone=x=>x.ok||x.mine;
/* a figure confirmed here loses its dot in the table at once; taken back, it gets it again */
function markTd(key,ok){const x=S.ocrMap&&S.ocrMap.get(key),td=tdOf(key);if(!x||!td||x.ok)return;td.classList.toggle("ocrx",!ok);td.classList.toggle("ocrok",ok)}
function ocrStep(d){const l=S.ocrList||[];if(!l.length){status("the OCR agrees with every figure of this table");return}
  const pool=l.some(x=>!xDone(x))&&!S.ocrAll?l.filter(x=>!xDone(x)):l;
  /* from the figure picked now, in table order, to the next one still to check */
  const at=l.findIndex(x=>x.key===S.selCell);let nx;
  if(at<0)nx=d>0?pool[0]:pool[pool.length-1];
  else{for(let s=1;s<=l.length&&!nx;s++){const y=l[(at+d*s+l.length*s)%l.length];if(pool.includes(y))nx=y}}
  nx=nx||pool[0];
  setTab("el");selectCell(nx.key,{scan:true});cellIntoView(nx.key)}
const cellLabel=rid=>{const r=S.el&&S.el.rows.find(x=>x.id===rid);const v=r&&Object.values(r.cells).find(x=>x&&isText(x));
  return v?String(v).replace(/(\s*[—–\-.·…_]\s*){3,}/g," ").trim().slice(0,48):lineWord(rid)};
const colHead=cid=>{const hs=(S.cells&&S.cells.header||[]).filter(h=>h.cols.includes(cid)).map(h=>headText(h.text)).filter(Boolean);
  return hs.length?hs.join(", "):headText(colName(S.el,cid))};
function ocrCardHtml(x){const c=x.c,o=c.story||{},v=String(c.value??""),[st]=checkSay(c);
  const rd=(o.readings||[]).filter(r=>r.value!=null&&r.value!=="");
  const who=r=>vlmLabel(r.reader)||(/^(import|agent|typed)$/.test(r.reader)?"an agent":String(r.says||r.reader||"a reader"));
  const agree=[...new Set(rd.filter(r=>String(r.value)===v).map(who))],other=rd.filter(r=>String(r.value)!==v);
  const g=new Map(),add=(val,w)=>{val=String(val);if(!g.has(val))g.set(val,[]);g.get(val).push(w)};
  for(const[e,w]of Object.entries(o.ocr||{}))add(w.text,ENGINE[e]||e);for(const[e,w]of cropReads(o))add(w,(ENGINE[e]||e)+" close-up");
  const tot=[...g.values()].reduce((a,l)=>a+l.length,0);
  const sel=S.selCell===cellKey(c);
  let L=`<span class="n tab">${esc(v)||"empty"}</span><span class="d">in the table${agree.length?`: ${esc(agree.join(" and "))} read${agree.length>1||agree[0]==="an agent"?"":"s"} it so`:""}</span>`;
  for(const r of other)L+=`<span class="n">${esc(r.value)}</span><span class="d">${esc(who(r))}</span>`;
  for(const[val,ws]of g)L+=`<span class="n ${val===v?"ok":"no"}" data-tip="${esc(ws.join(", "))}">${esc(val)}</span><span class="d">${ws.length} of ${tot} OCR readings${ws.every(w=>w.includes("close-up"))?", close-up":""}</span>`;
  return`<div class="ocrc"><p class="wh"><b>${esc(cellLabel(c.row))}</b> <span>${esc(colHead(c.col))}</span></p><div class="lg">${L}</div>
    <p class="ac"><span class="${x.ok?"okk":""}">${esc(x.ok?st:"Not checked against the print yet.")}</span><button class="lnk" data-oc="scan">Look on the scan</button><button class="lnk" data-oc="note">Comment</button></p></div>`}
/* why a figure is to be checked, in plain words, from what the page already knows about it */
function checkWhy(x){const c=x.c,v=String(c.value??""),rd=((c.story||{}).readings||[]).filter(r=>r.value!=null&&r.value!=="");
  const si=sumIssue(x.key);if(si&&si.open)return"the sum does not close";
  if(rd.some(r=>String(r.value)!==v))return"the readers disagree";
  if(/\?/.test(v))return"a digit is unclear in the print";
  return"the OCR read it otherwise"}
/* the bar over the table is gone: what is to check on a page is the carousel of the page's tray, which also steps (attStep) */
function renderOcr(){const w=$("#ocrWrap");if(w)w.innerHTML="";const tz=$("#tz");if(tz)tz.classList.toggle("ocronly",!!S.ocrOnly&&!!(S.ocrList||[]).length)}
document.addEventListener("click",e=>{const b=e.target.closest&&e.target.closest("#ocrWrap [data-oc]");if(!b)return;const a=b.dataset.oc;
  if(a==="next")ocrStep(1);else if(a==="prev")ocrStep(-1);
  else if(a==="only"){S.ocrOnly=!S.ocrOnly;renderCells();renderOcr()}
  else if(a==="all"){S.ocrAll=!S.ocrAll;renderOcr()}
  else if(a==="scan"&&S.selCell)selectCell(S.selCell,{scan:true,table:true});
  else if(a==="note"&&S.selCell){const [row,col]=S.selCell.split("|");openNote({ref:S.el.ref,row,col})}});
/* ---- the timeline: how this table came to be, step by step (timeline.py). A rail of dots, one per step; clicking one
   shows the table as it stood after it, with the cells that step touched marked. "Now" is the end of the rail. ---- */
const TL_KIND={diagnose:"doubt",reading:"read",adopt:"read",correct:"fix",drop:"fix",issue:"doubt",resolve:"settle",decide:"settle",note:"note",
  role:"struct",span:"struct",header:"struct",header_cell:"struct",key:"struct",rename:"struct",retire:"note",retire_reading:"note"};
