function evKind(e){switch(e.event){
  case"reading":case"adopt":return"read";case"correct":return HELD_RE.test(e.after||"")?"hold":"fix";case"key":return"fix";
  case"issue":case"decide":return"doubt";case"resolve":return e.outcome==="misprint kept"?"mis":"doubt";
  case"header":case"header_cell":case"role":case"span":return"struct";case"pinned":case"pinbox":return"pin";
  case"rename":case"drop":case"retire":case"unretire":case"retire_reading":case"unretire_reading":return"life";default:return"note"}}
const EV_ICON={adopt:"seal",resolve:"check",decide:"clock",key:"sup",role:"tag",span:"span",header_cell:"header",rename:"rename",drop:"minus",pinbox:"pin",suggestion:"note"};
function readerOf(r){const m=String(r.model||"").split("/").pop();
  switch(r.reader){case"vlm":return{i:"eye",t:m||"a vision model",c:"var(--k-read)",w:"Read by a vision model"};
   case"diga-suite":case"diga-suite:4bit":return{i:"eye",t:"dig-a suite",c:"var(--k-read)",w:"Read by dig-a suite"+(m?" ("+m+")":"")};
   case"diga-vlm":case"diga-vlm:4bit":return{i:"eye",t:"dig-a VLM",c:"var(--k-read)",w:"Read by dig-a VLM"+(m?" ("+m+")":"")};
   case"import":return{i:"keyboard",t:"Typed by hand",c:"var(--k-fix)",w:"Typed from the scan, by an agent or a person"};
   case"ocr":return{i:"scan",t:"OCR"+(m?" "+m.replace(/-onnxruntime$/,""):""),c:"var(--amber)",w:"Read by OCR"};
   case"paddle-vl":return{i:"scan",t:m||"PaddleOCR-VL",c:"var(--amber)",w:"Read by an OCR model"};
   case"textlayer":return{i:"doc",t:"The PDF's own text",c:"var(--k-struct)",w:"Taken from the text layer of the PDF"};
   default:return{i:"eye",t:(r.reader||"?")+(m?" "+m:""),c:"var(--dim)",w:"Reader: "+(r.reader||"?")}}}
/* "claude subagent (sonnet, book1 wave7 F) for alice" -> an agent, "sonnet, book1 wave7 F" */
function whoOf(by){by=String(by||"");const m=by.match(/^claude[^(]*\(([^)]*)\)/i);if(m)return{agent:true,t:m[1],full:by};
  return{agent:/claude|agent/i.test(by),t:by.replace(/\s+for\s+\S+$/,""),full:by}}
const whoHtml=by=>{const w=whoOf(by);return`<span data-tip="${esc(esc(w.full))}">${ic(w.agent?"robot":"person")}${esc(w.t)}</span>`};
function foundTxt(f){f=String(f||"");if(f.startsWith("disagreement:"))return"another reading";if(f.startsWith("check:"))return f.slice(6)+" check";
  return{reader:"the reader",person:"a person",textlayer:"the text layer","sample:agreement":"a sample"}[f]||f||"?"}
function foundIcon(f){f=String(f||"");return f.startsWith("disagreement")?"compare":/^check|^sum|^shape/.test(f)?"calc":f==="reader"?"eye":f==="person"?"person":f==="pin"||f==="check:pin"?"pin":f==="textlayer"?"doc":"flag"}
const foundPill=f=>f?`<span class="pill ${rvKindClass(f)}" data-tip="${esc("found by "+f)}">${ic(foundIcon(f))}${esc(foundTxt(f))}</span>`:"";
const atISO=t=>String(t||"").replace(" ","T");
function dayLabel(d){const t=new Date(d+"T12:00"),now=new Date(),y=new Date(Date.now()-864e5),same=(a,b)=>a.toDateString()===b.toDateString();
  return{t:t.toLocaleDateString("en-GB",{weekday:"short",day:"numeric",month:"long",year:t.getFullYear()===now.getFullYear()?undefined:"numeric"}),r:same(t,now)?"today":same(t,y)?"yesterday":""}}
const rowOf=(el,rid)=>el.rows.find(x=>x.id===rid);
const colName=(el,cid)=>{const c=el.columns.find(x=>x.id===cid);return c?c.name||cid:cid};
const lineWord=rid=>/^r\d+$/.test(rid||"")?"line "+(+rid.slice(1)):rid;
function cellLink(el,row,col){if(!row)return"";const r=rowOf(el,row),lab=r&&String(r.label||"").replace(/(\s*[—–\-.·…_]\s*){3,}/g," ").trim(),cn=col?colName(el,col):null;
  const t=`${esc((lab||lineWord(row)).slice(0,38))}${cn?` <span class="arr">·</span> ${esc(String(cn).slice(0,24))}`:""}`;
  if(!r)return`<span class="cl gone" data-tip="${esc(lineWord(row))} is no longer in the table (dropped or moved)">${ic(col?"cell":"row")}<span>${t}</span></span>`;
  return`<button class="cl" data-row="${esc(row)}" data-col="${esc(col||"")}" data-tip="Select this ${col?"cell":"line"} and show it on the scan">${ic(col?"cell":"row")}<span>${t}</span></button>`}
const vch=(v,cls)=>`<span class="vchip${cls?" "+cls:""}" data-tip="${esc(esc(String(v??"")))}">${esc(String(v??""))||"&empty;"}</span>`;
const oldNew=(a,b,cls)=>`${a!=null?vch(a,"old")+'<span class="arr">&rarr;</span>':""}${vch(b,cls||"new")}`;
/* one event in plain words: title (with cell links and value chips), and the why */
function evView(el,e,X){
  const cl=cellLink(el,e.row,e.col),rdName=id=>{const r=X.rd.get(id);return r?readerOf(r).t:id};
  switch(e.event){
  case"reading":{const r=X.rd.get(e.reading)||e,R=readerOf(r);return{t:`<b>${r.reader==="import"?"Typed by hand":"Read by "+esc(R.t)}</b>${r.rows!=null?`<span class="tag f">${r.rows} &times; ${r.cols}</span>`:""}`,x:r.how}}
  case"adopt":return{t:`<b>Adopted</b> <span class="tag ok">${ic(readerOf(X.rd.get(e.reading)||{}).i)}${esc(rdName(e.reading))}</span>${e.replaces?`<span class="dim">in place of ${esc(rdName(e.replaces))}</span>`:""}`,x:e.reason}
  case"correct":{const h=HELD_RE.test(e.after||"");return{t:`<b>${h?"Held":"Fixed"}</b> ${cl} ${oldNew(e.before,e.after,h?"hold":"new")}`,x:e.reason,seen:e.seen}}
  case"key":return{t:`<b>Footnote key set apart</b> ${cl} ${oldNew(e.before,e.key??"none")}`,seen:e.seen}
  case"drop":{const b=e.before&&typeof e.before==="object"?Object.values(e.before).filter(Boolean).join("  "):e.before;return{t:`<b>Dropped a line</b> ${vch(String(b||lineWord(e.row)).slice(0,60),"old")}`,x:e.reason,seen:e.seen}}
  case"rename":return{t:`<b>Renamed a column</b> ${oldNew(e.old,e.new)}`,x:e.reason}
  case"issue":{const f=X.fate.get(e.id);return{t:`<b>Doubt raised</b> ${cl} ${foundPill(e.found_by)} ${f?`<span class="tag ${f.outcome==="misprint kept"?"mis":"ok"}">${ic("check")}${esc(f.outcome)}</span>`:`<span class="tag open">${ic("flag")}open</span>`}`,x:e.reason}}
  case"decide":{const i=X.issues.get(e.issue);return{t:`<b>Decided meanwhile</b> ${i?cellLink(el,i.row,i.col):""}${e.use!=null?` use ${vch(e.use,"new")}`:""}`,x:e.decision}}
  case"resolve":{const i=X.issues.get(e.issue),mis=e.outcome==="misprint kept";
    return{t:`<b>${mis?"Misprint kept":"Doubt settled"}</b> ${i?cellLink(el,i.row,i.col):""} <span class="tag ${mis?"mis":"ok"}">${esc(e.outcome||"settled")}</span>${i&&i.found_by?` <span class="dim">found by</span> ${foundPill(i.found_by)}`:""}`,
      x:e.seen||e.note,lx:e.seen?"seen":"",x2:i&&i.reason,lx2:"the doubt"}}
  case"note":return{t:`<b>Note</b> ${cl}`,x:e.text}
  case"header":return{t:`<b>Printed header recorded</b> <span class="tag f">${(e.cells||[]).length} cells</span>`,x:(e.cells||[]).map(c=>c.text).filter(Boolean).join("  |  "),x2:e.reason,lx2:"why"}
  case"header_cell":return{t:`<b>Header cell ${e.op==="remove"?"removed":"added"}</b> ${vch(e.cell&&e.cell.text||"(blank)",e.op==="remove"?"old":"new")}`,x:e.reason}
  case"role":return{t:`${cl} <b>is ${/^[aeiou]/.test(ROLE_WORD[e.role]||e.role)?"an":"a"} ${esc(ROLE_WORD[e.role]||e.role)}</b>`,x:e.reason}
  case"span":return{t:`${cl} <b>printed across</b> ${(e.cols||[]).map(c=>vch(colName(el,c))).join('<span class="arr">+</span>')}${e.align?` <span class="tag f">${esc(e.align)}</span>`:""}`,x:e.seen}
  case"pinned":{const sh=e.share!=null?Math.round(e.share*100):null;
    return{t:`<b>Pinned to the scan</b>${sh!=null?` <span class="tag f">${sh}% of figures boxed</span>`:""}${e.figures!=null?` <span class="tag f">${e.traced??0} of ${e.figures} found by OCR</span>`:""}`}}
  case"pinbox":return{t:`<b>Box drawn by hand</b> ${cl}`}
  case"retire":return{t:"<b>Element retired</b>",x:e.reason}
  case"unretire":return{t:"<b>Element brought back</b>",x:e.reason}
  case"retire_reading":return{t:`<b>Reading retired</b> ${vch(rdName(e.reading),"old")}`,x:e.reason}
  case"unretire_reading":return{t:`<b>Reading brought back</b> ${vch(rdName(e.reading))}`,x:e.reason}
  case"suggestion":return{t:`<b>Suggestion ${esc(e.verdict||"")}</b> ${cl}`,x:e.text}
  default:return{t:`<b>${esc(e.event)}</b> ${cl}`,x:e.reason||e.text}}}
/* a run of like events is shown as one line: "14 doubts settled as not an error" */
const runKey=e=>e.event+"|"+(e.event==="resolve"?e.outcome:e.event==="issue"?foundTxt(e.found_by):e.event==="correct"?evKind(e):"");
function runTitle(e,n){switch(e.event){
  case"resolve":return e.outcome==="misprint kept"?`${n} misprints kept`:`${n} doubts settled as <i>${esc(e.outcome||"settled")}</i>`;
  case"issue":return`${n} doubts raised by ${esc(foundTxt(e.found_by))}`;case"decide":return`${n} decisions meanwhile`;
  case"correct":return HELD_RE.test(e.after||"")?`${n} cells held`:`${n} cells fixed`;case"role":return`${n} row roles recorded`;
  case"span":return`${n} figures printed across columns`;case"pinned":return`${n} pinnings to the scan`;case"note":return`${n} notes`;
  case"drop":return`${n} lines dropped`;case"key":return`${n} footnote keys set apart`;case"header_cell":return`${n} header cells changed`;
  default:return`${n} &times; ${esc(e.event)}`}}
function readingCard(el,r,X){
  const R=readerOf(r),d=r.distance||{},F=Math.max(1,d.filled||1),per=d.rows?F/d.rows:1;
  const wc=d.cells!=null?Math.min(100,100*d.cells/F):0,wd=d.dropped?Math.min(100-wc,100*d.dropped*per/F):0,wa=d.added?Math.min(100-wc-wd,100*d.added*per/F):0;
  const same=d.cells===0&&!d.dropped&&!d.added,was=X.adopted.has(r.id)&&!r.is_base;
  const b=r.box,mini=b?`<span class="mini" style="--c:${R.c}" data-tip="where it was read: ${b.map(Math.round).join(" ")} (permille of the page)"><i style="left:${b[0]/10}%;top:${b[1]/10}%;width:${(b[2]-b[0])/10}%;height:${(b[3]-b[1])/10}%"></i></span>`
    :`<span class="mini" style="border-style:dashed" data-tip="no box recorded with this reading"></span>`;
  const dist=d.cells==null?`<span class="dim">could not be compared with the settled table</span>`
    :`<div class="dbar" data-tip="${esc(same?"Agrees with the settled table cell for cell":`${r.is_base?"Fixed since it was adopted":"Differs from the settled table"}: ${d.cells} cells, ${d.dropped} lines only in this reading, ${d.added} lines only in the settled table${d.aligned==="labels"?" (lines paired by their printed labels)":""}`)}">
      <div class="tr">${wc?`<i class="c" style="width:${wc}%"></i>`:""}${wd?`<i class="d" style="width:${wd}%"></i>`:""}${wa?`<i class="a" style="width:${wa}%"></i>`:""}</div>
      <div class="lg">${same?`<span style="color:var(--key)">${ic("check")} same as the settled table</span>`:
        `${d.cells?`<span><i class="sw" style="background:var(--dif-ink)"></i><b>${d.cells}</b> cell${d.cells===1?"":"s"} ${r.is_base?"fixed since":"differ"}</span>`:""}${d.dropped?`<span><i class="sw" style="background:var(--doubt)"></i><b>${d.dropped}</b> line${d.dropped===1?"":"s"} dropped</span>`:""}${d.added?`<span><i class="sw" style="background:var(--k-fix)"></i><b>${d.added}</b> line${d.added===1?"":"s"} added</span>`:""}`}</div></div>`;
  return`<div class="rdc${r.is_base?" base":""}${r.retired?" ret":""}" style="--c:${R.c}">
    <span class="av" data-tip="${esc(R.w)}">${ic(R.i)}</span>
    <span class="who">${esc(R.t)}${r.reader==="vlm"?' <span class="dim">vision model</span>':/^diga-(?:suite|vlm)(?::|$)/.test(r.reader||"")&&r.model?` <span class="dim">${esc(String(r.model).split("/").pop())}</span>`:""}</span>
    <span class="side">${r.is_base?`<span class="seal" data-tip="The settled table starts from this reading (plus the fixes since)">${ic("seal")}Adopted</span>`:was?`<span class="seal out" data-tip="Adopted once, replaced later">${ic("seal")}was adopted</span>`:""}
      ${d.cells!=null&&!same?`<button class="sm" data-cmp="${esc(r.id)}" data-tip="Open the Diff view: this reading against the settled table">${ic("compare")}Diff</button>`:""}</span>
    <span class="sub">${whoHtml(r.by)}<span data-tip="${esc(r.made)}">${ic("clock")}${esc(r.made.slice(5).replace(/^(\d\d)-(\d\d)/,"$2.$1"))}</span><span>${ic("table")}${r.rows} &times; ${r.cols}</span>${r.retired?`<span class="tag f" data-tip="${esc(esc(String(r.retired)))}">retired</span>`:""}</span>
    <div class="dist">${mini}${dist}</div></div>`}
function renderHist(){
  const el=S.el,box=$("#tabHist");if(!el){box.innerHTML='<div class="empty2">Select an element to see its history.</div>';return}
  const H=el.history,X={rd:new Map(el.readings.map(r=>[r.id,r])),issues:new Map(),fate:new Map(),adopted:new Set()};
  for(const e of H){if(e.event==="issue"&&e.id)X.issues.set(e.id,e);if(e.event==="resolve"&&e.issue)X.fate.set(e.issue,e);if(e.event==="adopt")X.adopted.add(e.reading)}
  const cnt={};for(const e of H){const k=evKind(e);cnt[k]=(cnt[k]||0)+1}
  const nOpen=Object.values(el.doubts).reduce((a,l)=>a+l.length,0)+Object.values(el.rowdoubts||{}).reduce((a,l)=>a+l.length,0)+el.elemdoubts.length;
  const nSet=H.filter(e=>e.event==="resolve").length,nFix=H.filter(e=>e.event==="correct"&&!HELD_RE.test(e.after||"")||e.event==="key").length,last=H[H.length-1];
  const tot=Math.max(1,nOpen+nSet);
  let h=`<div class="hsum">
    <span class="st" data-tip="Version: each fix, drop or adoption adds one">${ic("layers")}version <b>${el.version}</b></span>
    <span class="st" style="--c:var(--k-read)" data-tip="Readings kept for this element">${ic("eye")}<b>${el.readings.length}</b> reading${el.readings.length===1?"":"s"}</span>
    <span class="st" style="--c:var(--k-fix)" data-tip="Cells fixed by hand since the readings">${ic("pencil")}<b>${nFix}</b> fix${nFix===1?"":"es"}</span>
    <span class="st" style="--c:var(--k-doubt)" data-tip="${nOpen} open doubts, ${nSet} settled">${ic("flag")}<b>${nOpen}</b> open<span class="split2"><i style="width:${100*nOpen/tot}%;background:var(--doubt)"></i><i style="width:${100*nSet/tot}%;background:var(--key)"></i></span><b>${nSet}</b> settled</span>
    ${last?`<span class="st" data-tip="${esc(last.at)}">${ic("clock")}last change <b>${esc(ago(atISO(last.at)))}</b> ago</span>`:""}</div>`;
  /* readings: the adopted one first */
  const rds=el.readings.slice().sort((a,b)=>(b.is_base-a.is_base)||(!!a.retired-!!b.retired));
  h+=`<div class="hsec"><h3>Readings</h3><span class="dim">who read it, and how far each is from the settled table</span></div>`+rds.map(r=>readingCard(el,r,X)).join("");
  /* the timeline */
  const f=S.histF&&cnt[S.histF]?S.histF:"";
  h+=`<div class="hsec"><h3>What happened</h3><span class="dim">${H.length} event${H.length===1?"":"s"}, newest first</span></div>
   <div class="hflt" role="group" aria-label="show only one kind"><button data-hf="" class="${f?"":"on"}" aria-pressed="${!f}">All<span class="c">${H.length}</span></button>${Object.keys(HK).map(k=>`<button data-hf="${k}" class="${f===k?"on":""}" aria-pressed="${f===k}" style="--c:${HK[k][1]}"${cnt[k]?"":" disabled"}>${ic(HK[k][2])}${HK[k][0]}<span class="c">${cnt[k]||0}</span></button>`).join("")}</div><div class="tl">`;
  const list=H.slice().reverse().filter(e=>!f||evKind(e)===f);
  /* in a run, the reason all its events share and its one author are said once, on the run's own line */
  const node=(e,o={})=>{const k=evKind(e),v=evView(el,e,X),last=o.last||[];o.last=[v.x,v.seen,v.x2].filter(Boolean);
    const ex=(lab,t)=>!t||(o.shared&&o.shared.has(t))?"":last.includes(t)?`<div class="ex2 same">${lab?esc(lab)+": ":""}the same as above</div>`:`<div class="ex2">${lab?`<span class="lb2">${esc(lab)}: </span>`:""}${esc(t)}</div>`;
    const tm=String(e.at).slice(11,16),showTm=tm!==o.prevTm;o.prevTm=tm;
    return`<div class="ev2" style="--c:${HK[k][1]}"><span class="tm">${showTm?esc(tm):""}</span><span class="nd" data-tip="${esc(HK[k][0])}">${ic(EV_ICON[e.event]||HK[k][2])}</span>
      <div class="bd2"><div class="ti2">${v.t}</div>${ex(v.lx,v.x)}${ex(v.seen?"printed":"",v.seen)}${ex(v.lx2,v.x2)}${o.oneBy?"":`<div class="by2">${whoHtml(e.by)}</div>`}</div></div>`};
  const texts=e=>{const v=evView(el,e,X);return[v.x,v.seen,v.x2].filter(Boolean)};
  let day=null,po={};
  for(let i=0;i<list.length;){const e=list[i],d=String(e.at).slice(0,10);
    if(d!==day){day=d;po={};const L=dayLabel(d);h+=`<div class="day">${esc(L.t)}${L.r?`<span>${L.r}</span>`:""}</div>`}
    let j=i+1;while(j<list.length&&String(list[j].at).slice(0,10)===d&&runKey(list[j])===runKey(e))j++;
    if(j-i>=3){const k=evKind(e),run=list.slice(i,j),bys=[...new Set(run.map(x=>whoOf(x.by).t))];
      const ts=run.map(texts),shared=new Set(ts[0].filter(t=>ts.every(l=>l.includes(t)))),o={shared,oneBy:bys.length===1,prevTm:String(run[0].at).slice(11,16)};
      const sh=[...shared].map(t=>`<div class="ex2">${esc(t)}</div>`).join("");
      h+=`<details class="run"><summary><div class="ev2" style="--c:${HK[k][1]}"><span class="tm">${esc(String(run[0].at).slice(11,16))}</span><span class="nd">${ic(EV_ICON[e.event]||HK[k][2])}</span>
        <div class="bd2"><div class="ti2"><span class="cnt">${j-i}</span><b>${runTitle(e,j-i).replace(/^\d+ /,"")}</b><span class="more2">show each</span></div>${sh}<div class="by2">${whoHtml(run[0].by)}${bys.length>1?` <span>and ${bys.length-1} more</span>`:""}</div></div></div></summary><div class="inner">${run.map(x=>node(x,o)).join("")}</div></details>`}
    else for(const x of list.slice(i,j))h+=node(x,po);
    if(j-i>=3)po.prevTm=String(list[j-1].at).slice(11,16);
    i=j}
  if(!list.length)h+=`<div class="empty2">Nothing of this kind yet.</div>`;
  h+=`</div><details class="raw"><summary>${ic("doc")}Details: ${el.base.hint?"the hint the reader was given, and ":""}the raw events</summary>
    ${el.base.hint?`<h4>Hint given to the reader of the adopted reading</h4><pre>${esc(el.base.hint)}</pre>`:""}
    <h4>Events as recorded (${list.length}${f?", "+esc(HK[f][0].toLowerCase()):""})</h4><pre>${esc(list.map(e=>JSON.stringify(e)).join("\n"))}</pre></details>`;
  const top=box.scrollTop;box.innerHTML=h;box.scrollTop=top}
/* a cell or line named in the history: select it and pan the scan to it, without leaving the tab */
async function histGo(row,col){
  const tw=$("#tw"),key=row&&col?row+"|"+col:null,r=rowOf(S.el,row),lineWord=()=>r&&r.label?`‘${String(r.label).replace(/(\s*[—–\-.·…_]\s*){3,}/g," ").trim().slice(0,40)}’`:"line "+row;
  const t=key?tdOf(key):row&&tw?tw.querySelector(`[data-row="${CSS.escape(row)}"]`):null;
  if(t)pick(t);
  try{await S.cellsP}catch(e){}
  if(key&&S.cells&&S.cells.pinned&&S.cells.cells.some(c=>cellKey(c)===key)){selectCell(key,{table:true,scan:true});status(`${lineWord(row)} · ${colName(S.el,col)} on the scan`);return}
  try{await S.rowsP}catch(e){}const p=S.rows&&S.rows.rows&&S.rows.rows[row];
  if(p){focusSet(key?cellFocus(key,{tag:false,rows:[row],boxes:[p.box]}):rowFocus(row,{tag:false,boxes:[p.box]}),{pan:true,scroll:false});status(`${lineWord(row)} on the scan${key?" (this cell has no box of its own)":""}`)}
  else status(`no place on the scan for ${lineWord(row)} yet`)}
$("#tabHist").onclick=async e=>{
  const cl=e.target.closest(".cl[data-row]");if(cl){e.preventDefault();histGo(cl.dataset.row,cl.dataset.col||null);return}
  const c=e.target.closest("button[data-cmp]");if(c){S.mode="diff";await reloadReading(c.dataset.cmp);setTab("el");return}
  const f=e.target.closest("button[data-hf]");if(f){S.histF=f.dataset.hf;renderHist();return}
  const x=e.target.closest(".ex2");if(x&&!getSelection().toString())x.classList.toggle("full")};

/* page tab: the page's elements as cards, what the page holds and does not, and what was left out on purpose */
const ROLE_ICON={table:"table",text:"text",head:"head",footnote:"footnote",contents:"list"};
