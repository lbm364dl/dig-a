/* History: how this part was made. Above the table, its life as chapters (one run of one hand: a unit agent, a book step, a check,
   a reviewer), each with what it did in icons and counts, and its steps as dots; the step open below them in a sentence. The table
   shows the part as it stood after that step, its cells painted by who gave each figure (the vision model, an agent typing from the
   scan — with whether the vision model read the same —, a fix made on sight, a held digit), and the cells the step touched ringed.
   Keys: ← → a step, Shift+← → a chapter, p the paint, Esc back to the table as it is now. */
/* History on the page itself (no window of its own): the steps above the table, and each step shown where the page already shows
   things. The scan on the left goes to what the step touched (the same focus as a doubt or a comment), and the table shows what helps
   with that step: the lines it touched (the whole table one click away), the reading a reader gave, or the table beside the other
   reading a doubt compares it with. The words are History's own (hxTitle, hxExplain, from 31-history-modal.js). */
async function tlOpen(){
  if(!S.ref&&S.pv){const m=(S.pv.elements||[]).filter(x=>x.group!=="scratch").sort((a,b)=>((a.box||[0,0])[1]-(b.box||[0,0])[1])||((a.box||[0])[0]-(b.box||[0])[0])),f=m.find(x=>(x.kind||x.role)==="table")||m[0];if(f)await selectEl(f.ref,{pan:true})}
  const ref=S.ref;if(!ref||!S.el)return status("open a table first","new");
  if(S.tab!=="el"&&S.tab!=="pg")setTab("el");
  const t=await api("/api/timeline",{slug:S.slug,ref});if(S.ref!==ref)return;
  S.elNow=S.el;S.tlMode0=S.mode;S.tl={ref,steps:t.steps,i:t.steps.length-1,whole:false};
  Object.assign(HX,{ref,slug:S.slug,page:S.page,steps:t.steps,reports:t.reports||{},now:S.el,cache:new Map()});
  if(S.tlPaint==null)S.tlPaint=false;await tlGo(t.steps.length-1)}
/* the reading a step is about, besides the table: the reading a reader gave (a reading step), or the one a doubt or a diagnosis
   compares the table with */
function tlOther(st){if(st.kind==="reading"&&st.reading)return{id:st.reading,show:"reading"};
  const w=(st.what||[]).find(x=>x.other_reading);if(w)return{id:w.other_reading,show:"side"};
  const m=String(st.text||"").match(/reading ((?:vlm|diga-(?:suite|vlm)|ocr|import|paddle|textlayer)[\w-]*-[0-9a-f]{6,})/);if(m&&(st.kind==="issue"||st.kind==="diagnose"))return{id:m[1],show:"side"};
  return null}
async function tlGo(i){const T=S.tl;if(!T)return;i=Math.max(0,Math.min(T.steps.length-1,i));T.i=i;const st=T.steps[i],last=i===T.steps.length-1;
  T.cache=T.cache||new Map();const on=window.DIGA_STATIC;
  const get=(j,rid)=>{const x=T.steps[j];if(!x)return Promise.resolve(null);if(on||(!rid&&j===T.steps.length-1))return Promise.resolve(S.elNow);const k=x.n+"|"+(rid||"");
    if(!T.cache.has(k))T.cache.set(k,api("/api/element",{slug:S.slug,ref:T.ref,...(j===T.steps.length-1?{}:{upto:x.n}),...(rid?{reading:rid}:{})}).catch(()=>null));return T.cache.get(k)};
  const o=on?null:tlOther(st);
  const [el,prev,orl]=await Promise.all([get(i),i?get(i-1):null,o?get(i,o.id):null]);if(S.tl!==T||T.i!==i)return;
  T.other=orl&&orl.first?o:null;S.el=T.other?orl:el;S.mode=T.other?T.other.show:"settled";
  HX.el=S.el;HX.T=el;HX.prev=prev;T.did=el?hxDid(st,el,prev):new Map();T.whole=!!HX.whole||!!st.whole||(st.kind==="adopt"&&!T.did.size);
  const rx=$("#tlch")?$("#tlch").scrollLeft:0;renderEl();if($("#tlch"))$("#tlch").scrollLeft=rx;get(i+1);get(i-1);
  tlFocus(st,el);
  const rl=$("#tlch"),r=$("#tlch .tst.on");if(rl&&r&&(r.offsetLeft<rl.scrollLeft||r.offsetLeft+r.offsetWidth>rl.scrollLeft+rl.clientWidth))rl.scrollLeft=r.offsetLeft-24}
/* the scan goes to what the step touched: its cells, or the region a reading was read from; the table's cells are the same focus's */
function tlFocus(st,el){const T=S.tl;if(!T||!el)return;HX.noBox="";
  const R=hxRegions(st,el,T.did||new Map()),boxes=R.map(r=>r.box);
  for(const x of st.sources||[]){const rs=(T.steps||[]).find(y=>y.kind==="reading"&&y.reading===x.reading);if(rs&&rs.read&&rs.read.box)boxes.push(rs.read.box)}
  if(T.other&&T.other.id!==st.reading){const r=[...(S.el.readings||[]),...(el.readings||[])].find(x=>x.id===T.other.id);if(r&&r.box)boxes.push(r.box)}
  const cells=[...(T.did||new Map()).keys()].filter(k=>!k.endsWith("|"));
  if(!boxes.length&&el.box)boxes.push(el.box);
  focusSet({id:"tl:"+T.ref+":"+st.n,ref:T.ref,boxes,cells,rows:[],label:hxTitle(st),icon:TL_ICON(st),tag:false},{pan:true,scroll:false});
  /* the table scrolls within itself to the step's first cell; the page around it stays where it is */
  const doc=$("#doc");if(doc&&T.docTop!=null)doc.scrollTop=T.docTop;
  const tw=$("#tw"),td=tw&&tw.querySelector("td.tlchg");if(tw&&td){const a=tw.getBoundingClientRect(),b=td.getBoundingClientRect();
    tw.scrollTop+=b.top-a.top-Math.max(60,(a.height-b.height)/2);if(b.left<a.left||b.right>a.right)tw.scrollLeft+=b.left-a.left-40}}
async function tlRefresh(now){const T=S.tl;if(!T||T.ref!==S.ref)return;
  let t,el;try{[t,el]=await Promise.all([api("/api/timeline",{slug:S.slug,ref:T.ref}),now||api("/api/element",{slug:S.slug,ref:T.ref})])}catch(e){return}
  if(S.tl!==T||S.ref!==T.ref)return;
  const wasLast=T.i===T.steps.length-1,n=(T.steps[T.i]||{}).n,same=t.steps.length===T.steps.length&&(t.steps[t.steps.length-1]||{}).n===(T.steps[T.steps.length-1]||{}).n;
  S.elNow=el;HX.now=el;HX.steps=t.steps;HX.reports=t.reports||HX.reports;if(same&&wasLast&&!T.other){S.el=el;renderEl();return}
  T.steps=t.steps;T.cache=new Map();const at=wasLast?-1:t.steps.findIndex(x=>x.n===n);
  await tlGo(at<0?t.steps.length-1:at)}
/* the step's words: when they do not fit, a line at the box's foot says how to read on (PgDn, or e to give them their room) */
function tlMore(){const w=$("#tlw");if(!w)return;const more=w.scrollHeight>w.clientHeight+4;let h=w.querySelector(".tlmore");
  if(!more){if(h)h.remove();return}
  if(!h){h=document.createElement("div");h.className="tlmore";w.appendChild(h)}
  h.innerHTML=`<kbd>PgDn</kbd> <kbd>PgUp</kbd> read on · <kbd>e</kbd> ${S.tlExpand?"back to its size":"show it all"}`}
/* e: the words' box as tall as its words (up to 70% of the window), the table takes what is left; e again: back to the reader's size */
function tlExpand(){const w=$("#tlw"),tw=$("#tw"),T=S.tl;if(!w||!T)return;S.tlExpand=!S.tlExpand;const h0=w.offsetHeight;
  const h=S.tlExpand?Math.min(window.innerHeight*.7,w.scrollHeight+2):tlwH();w.style.height=h+"px";
  if(tw){T.h=Math.max(120,(T.h||tw.offsetHeight)-(h-h0));tw.style.height=T.h+"px"}tlMore()}
function tlClose(){if(!S.tl)return;$("#tabEl").classList.remove("tlon");S.el=S.elNow||S.el;S.mode=S.tlMode0||"settled";S.tl=null;S.elNow=null;focusClear();renderEl()}

/* who worked: "claude subagent (sonnet, book step, run …) for alice" -> a book step on sonnet */
function tlHand(by){by=String(by||"");const m=by.match(/^claude[^(]*\(([^)]*)\)/i);
  if(!m){if(/^dig-a|check/i.test(by))return{icon:"calc",word:"checks",sub:"dig-a",agent:false};
    if(/^viewer$|online|reviewer/i.test(by))return{icon:"person",word:"a reviewer",sub:"",agent:false};
    return{icon:"person",word:by.replace(/\s+for\s+\S+$/,"")||"someone",sub:"",agent:false}}
  const parts=m[1].split(",").map(x=>x.trim()),model=/^(opus|sonnet|haiku|fable)/i.test(parts[0])?parts[0]:"",what=parts.slice(model?1:0).join(" ");
  const word=/\bcomments?\b|\bc\d{3}\b/.test(what)?"answering comments":/\bstep\b/.test(what)?"a book step":/\brefresh\b|ratio|-\d+-\d+/.test(what)&&/refresh|ratio/.test(what)?"a refresh":/project|tool/.test(what)?"a change to dig-a":/showcase/.test(what)?"a showcase pass":"a unit";
  return{icon:"robot",word,sub:model,agent:true}}
/* the steps as chapters: a run of steps by one hand */
function tlChapters(steps){const out=[];steps.forEach((s,j)=>{const c=out[out.length-1];if(c&&c.by===s.by)c.to=j;else out.push({by:s.by,from:j,to:j,at:s.at})});return out}
const TL_ICON=s=>s.kind==="reading"?(s.reader==="import"?(s.came&&!s.came.typed?"arrow-right-left":"keyboard"):/ocr|paddle|rapid/.test(s.reader||"")?"scan":s.reader==="textlayer"?"doc":"eye")
  :{diagnose:"search",adopt:"seal",correct:"pencil",drop:"minus",issue:"flag",resolve:"check",resettle:"check",decide:"clock",checked:"target",note:"note",role:"tag",span:"span",header:"header",header_cell:"header",key:"sup",rename:"rename",cite:"footnote",waits:"clock",retire:"archive",retire_reading:"archive"}[s.kind]||"note";
const TL_WORD={eye:"read by the vision model",keyboard:"typed from the scan by an agent",scan:"read by the OCR",doc:"taken from the PDF's text",seal:"a reading taken as the table",
  pencil:"cells fixed",minus:"lines dropped",flag:"doubts raised",check:"doubts settled",clock:"decided meanwhile",target:"checked against the print",note:"notes",tag:"line roles",span:"spans",
  header:"the printed header",sup:"footnote keys",rename:"columns renamed",footnote:"links",archive:"set aside"};
function tlChapterHtml(T,c,k){const h=tlHand(c.by),on=T.i>=c.from&&T.i<=c.to,cnt=new Map();
  for(let j=c.from;j<=c.to;j++){const s=T.steps[j],i=TL_ICON(s);cnt.set(i,(cnt.get(i)||0)+(s.count||1))}
  const day=d=>{const t=new Date(String(d||"").replace(" ","T"));return isNaN(t)?"":t.toLocaleDateString(undefined,{day:"numeric",month:"short"})};
  const what=[...cnt].map(([i,n])=>`<span class="tdo" data-tip="${esc(n+" "+(TL_WORD[i]||""))}">${ic(i)}${n>1?`<b>${n}</b>`:""}</span>`).join("");
  const dots=[];for(let j=c.from;j<=c.to;j++){const s=T.steps[j];dots.push(`<button type="button" class="tdt k-${TL_KIND[s.kind]||"note"}${s.changes?" big":""}${j===T.i?" on":""}" data-tl="${j}" aria-label="step ${j+1}" data-tip="${esc(esc(s.text.slice(0,160)))}"></button>`)}
  return`<div class="tch${on?" on":""}" data-tlc="${k}"><button type="button" class="tchh" data-tl="${c.to}" data-tip="${esc(esc(String(c.by||"")))}">${ic(h.icon)}<span class="tchw">${esc(h.word)}</span>${h.sub?`<span class="tchs">${esc(h.sub)}</span>`:""}<span class="tchd">${esc(day(c.at))}</span></button>
    <div class="tchi">${what}</div><div class="tchr">${dots.join("")}</div></div>`}
/* who gave each figure of the table as shown: from the readings' differences with it and the fixes on each cell */
const PAINT=[["vlm","eye","vision model","Read by the vision model; nobody changed it since"],
  ["agree","keyboard","typed, reader agrees","Typed from the scan by an agent; the vision model read the same"],
  ["over","keyboard","typed over the reader","Typed from the scan by an agent where the vision model read something else. Hover a cell: it says whether anything on it (a doubt, a check) says why"],
  ["typed","keyboard","typed, no reader","Typed from the scan by an agent; no reader read this cell"],
  ["ocr","scan","OCR","Read by the OCR"],["text","doc","PDF text","Taken from the PDF's own text"],
  ["fix","pencil","fixed on sight","Corrected later by someone who looked at the print and said what they saw"],
  ["person","person","fixed by a reviewer","Corrected by a person"],["held","hold","held","A digit nobody could make out, held with ?"]];
function tlPaintOf(el){const out=new Map(),base=el.base||{},R=base.reader||"",vl=(el.readings||[]).filter(r=>isVlmReader(r.reader)&&!r.is_base&&r.distance&&r.distance.differ);
  const fixes=el.corrected||{};
  for(const r of el.rows||[])for(const c of el.columns||[]){const v=String((r.cells||{})[c.id]??"").trim();if(!/[\d?]/.test(v))continue;      /* figures: words are painted by nobody */const k=r.id+"|"+c.id;
    if(/\?/.test(v)){out.set(k,"held");continue}
    const fx=(fixes[k]||[]).filter(x=>String(x.after??"").trim()===v).slice(-1)[0];
    if(fx){out.set(k,/viewer|online|reviewer/i.test(String(fx.by||""))&&!/claude/i.test(String(fx.by||""))?"person":"fix");continue}
    if(isVlmReader(R)){out.set(k,"vlm");continue}
    if(/ocr|paddle|rapid/.test(R)){out.set(k,"ocr");continue}
    if(R==="textlayer"){out.set(k,"text");continue}
    if(R==="import"){let cov=false,agree=false,said=null;
      for(const x of vl){const d=x.distance;if(!(d.rows_in||[]).includes(r.id)||!(d.cols_in||[]).includes(c.id))continue;cov=true;if(k in d.differ){said=said??d.differ[k]}else agree=true}
      out.set(k,agree?"agree":cov?"over":"typed");if(!agree&&cov){out.set(k+"#",said);out.set(k+"#why",!!((el.doubts||{})[k]||[]).length||!!((el.settled||{})[k]||[]).length||(el.history||[]).some(e=>e.event==="checked"&&e.row===r.id&&e.col===c.id))}continue}}
  return out}
/* the steps in one strip: each run a short label, then its steps as small icons; the step open ringed */
function tlStrip(T){const day=d=>{const t=new Date(String(d||"").replace(" ","T"));return isNaN(t)?"":t.toLocaleDateString(undefined,{day:"numeric",month:"short"})};
  return tlChapters(T.steps).map(c=>{const h=tlHand(c.by),bs=[];
    for(let j=c.from;j<=c.to;j++){const s=T.steps[j];bs.push(`<button type="button" class="tst k-${TL_KIND[s.kind]||"note"}${s.kind==="reading"&&/^(compared|set aside|not aligned)$/.test((s.read||{}).role||"")?" wit":""}${j===T.i?" on":""}" data-tl="${j}" aria-label="step ${j+1}: ${esc(hxTitle(s))}" data-tip="${esc(esc(`${j+1}. ${hxTitle(s)}`))}">${hic(TL_ICON(s))}</button>`)}
    return`<span class="tsg"><span class="tsl" data-tip="${esc(esc(String(c.by||"")))}">${ic(h.icon)}${esc(h.word)}${h.sub?` <i>${esc(h.sub)}</i>`:""} <i>${esc(day(c.at))}</i></span>${bs.join("")}</span>`}).join("")}
function tlHtml(){const T=S.tl,st=T.steps[T.i],n=T.steps.length;
  S.tlP=S.tlPaint&&S.el&&!T.other?tlPaintOf(S.el):new Map();if(S.tlOnly&&![...S.tlP.values()].includes(S.tlOnly))S.tlOnly=null;
  const did=T.did||new Map(),lines=new Set([...did.keys()].map(k=>k.split("|")[0]));
  /* what the table below shows; one switch to the other way to see it */
  const seg=T.other?`<span class="seg"><button type="button" class="on">${T.other.show==="reading"?"This reading":"Side by side"}</button><button type="button" data-tlview="table">The table</button></span>`
:"";
  const online=window.DIGA_STATIC&&T.i<n-1?`<p class="tlc">${ic("table")}online, the table is shown as it is now</p>`:"";
  const diag=st.kind==="diagnose"&&st.diagnosis?`<div class="hxev">${hxDiagEvidence(st.diagnosis)}</div>`:"";
  const P=S.tlP,cnt={};for(const [k,v] of P)if(!k.includes("#"))cnt[v]=(cnt[v]||0)+1;
  const vlW=k=>k==="vlm"&&S.el&&S.el.base&&/^diga-/.test(S.el.base.reader||"")?vlmLabel(S.el.base.reader):null;
  const leg=S.tlPaint?`<div class="tpleg">${PAINT.filter(([k])=>cnt[k]).map(([k,i,w,tip])=>`<button type="button" class="tpl p-${k}${S.tlOnly===k?" on":""}" data-tlp="${k}" data-tip="${esc(vlW(k)?`Read by ${vlW(k)}; nobody changed it since`:tip)}"><i class="sw"></i>${ic(i)}${esc(vlW(k)||w)}<b>${cnt[k]}</b></button>`).join("")}</div>`:"";
  const words=hxExplain(st,T,did)||`<p>${esc(st.text)}</p>`;
  return`<div class="tl2">
    <div class="tstrip" id="tlch">${tlStrip(T)}</div>
    <div class="tls"><button type="button" class="ic" data-tlstep="-1" aria-label="earlier step" data-tip="Earlier step  <kbd>↑</kbd>" ${T.i?"":"disabled"}>‹</button>
      <span class="tln">${T.i+1}/${n}</span>
      <button type="button" class="ic" data-tlstep="1" aria-label="later step" data-tip="Later step  <kbd>↓</kbd>" ${T.i<n-1?"":"disabled"}>›</button>
      <span class="tlsi k-${TL_KIND[st.kind]||"note"}">${hic(TL_ICON(st))}</span><b class="tlt">${esc(hxTitle(st))}</b>
      ${seg}${T.other?"":`<button type="button" class="ic tpt${S.tlPaint?" on":""}" data-tlpaint="1" aria-label="who gave each figure" data-tip="Paint the cells by who gave each figure  <kbd>p</kbd>">${ic("region")}</button>`}
      <button type="button" class="ic" id="tlX" aria-label="close the history" data-tip="Back to the table as it is now  <kbd>Esc</kbd>">✕</button></div>
    <div class="tlw" id="tlw" tabindex="-1" style="height:${S.tlExpand?Math.round(window.innerHeight*.7):tlwH()}px">${words}${diag}${T.other&&T.other.show!=="reading"?"":hxItemList(st,did,HX.T||S.el,S.el)}${hxReport(st)}${online}</div>
    <div class="tlgrip" id="tlgrip" role="separator" aria-orientation="horizontal" aria-label="drag to give the step's words more or less room" data-tip="Drag: more or less room for the step's words; the table takes the rest"></div>${leg}</div>`}
/* the words' box: its height is the reader's (dragged, remembered), never the step's, so going through steps moves nothing */
function tlwH(){let h=0;try{h=+localStorage.getItem("diga.tlwH")||0}catch(e){}return Math.max(70,Math.min(window.innerHeight*.6,h||170))}
document.addEventListener("pointerdown",e=>{const g=e.target.closest&&e.target.closest("#tlgrip");if(!g)return;e.preventDefault();const w=$("#tlw"),tw=$("#tw"),T=S.tl;if(!w||!T)return;
  const y0=e.clientY,h0=w.offsetHeight,t0=tw?tw.offsetHeight:0;g.setPointerCapture(e.pointerId);
  const mv=ev=>{const h=Math.max(70,Math.min(window.innerHeight*.6,h0+ev.clientY-y0));w.style.height=h+"px";if(tw){T.h=Math.max(160,t0-(h-h0));tw.style.height=T.h+"px"}};
  const up=()=>{g.removeEventListener("pointermove",mv);g.removeEventListener("pointerup",up);try{localStorage.setItem("diga.tlwH",String(w.offsetHeight))}catch(e){}};
  g.addEventListener("pointermove",mv);g.addEventListener("pointerup",up)});
/* a cell in the step's list: the scan and the table go to it */
document.addEventListener("click",e=>{const it=e.target.closest&&e.target.closest("#tlw .hxitem");if(!it||!S.tl)return;const k=it.dataset.hxk,b=cellBoxOf(k);
  focusSet({id:"tl:item:"+k,ref:S.tl.ref,boxes:b?[b]:[],cells:[k],rows:[],tag:false},{pan:true,scroll:false});const td=tdOf(k);if(td)td.scrollIntoView({block:"nearest",inline:"nearest"})});
/* the table keeps one height while the history is open (the pane's height below the bar), so going through steps moves nothing */
function tlFit(){const T=S.tl,tw=$("#tw");if(!T||!tw)return;const part=tw.closest(".ds"),doc=$("#doc");
  if(part&&doc&&!T.placed){T.placed=true;doc.scrollTop+=part.getBoundingClientRect().top-doc.getBoundingClientRect().top-4;T.docTop=doc.scrollTop}
  if(doc&&T.docTop!=null)doc.scrollTop=T.docTop;
  const box=(part&&doc?doc:$("#right")).getBoundingClientRect(),foot=$("#tabEl .twfoot"),fh=foot?foot.offsetHeight:0;
  if(!T.h)T.h=Math.max(160,Math.round(box.bottom-tw.getBoundingClientRect().top-fh-8));tw.style.height=T.h+"px";tw.style.maxHeight="none";tw.style.flex="none"}
/* after the table is drawn: the step's cells ringed; unless the whole table is asked for, only the lines the step touched (and the
   line either side of each, for where it sits), a dashed rule where lines are left out */
function tlMark(){const T=S.tl;if(!T)return;const did=T.did||new Map(),tw=$("#tw");if(!tw)return;$("#tabEl").classList.add("tlon");tlFit();tlMore();
  for(const k of did.keys()){if(k.endsWith("|")){tw.querySelectorAll(`tr[data-row="${CSS.escape(k.slice(0,-1))}"] td`).forEach(td=>td.classList.add("tlchg"));continue}const td=tdOf(k);if(td)td.classList.add("tlchg")}
  const lines=new Set([...did.keys()].map(k=>k.split("|")[0]));
  /* the lines the step did not touch stay, faded: they say where the touched ones sit, and the table keeps its height */
  if(lines.size&&!T.whole&&!T.other)tw.querySelectorAll("tbody tr[data-row]").forEach(tr=>tr.classList.toggle("tldim",!lines.has(tr.dataset.row)));
  tw.classList.toggle("tlpaint",!!S.tlPaint);tw.classList.toggle("tlonly",!!S.tlOnly);
  if(!S.tlPaint||T.other)return;const P=S.tlP||new Map();
  for(const [k,v] of P){if(k.includes("#"))continue;const td=tdOf(k);if(!td)continue;td.classList.add("p-"+v);if(S.tlOnly===v)td.classList.add("tlsel");
    if(v==="over"){const said=P.get(k+"#");if(said!=null&&!td.dataset.tlsaid){td.dataset.tlsaid=said;td.dataset.tip=(td.dataset.tip?td.dataset.tip+"\n":"")+`Typed by an agent; the vision model read ${said||"nothing"} here. ${P.get(k+"#why")?"A doubt or a check on this cell says why.":"Nothing on this cell says why."}`}}}}
document.addEventListener("click",e=>{const d=e.target.closest&&e.target.closest("#tabEl [data-tl],#tabEl [data-tlstep],#tabEl #tlX,#tabEl [data-tlp],#tabEl [data-tlpaint],#tabEl [data-tlview]");if(!d)return;
  if(d.id==="tlX"){tlClose();tabMark()}else if(d.dataset.tlview==="all"||d.dataset.tlview==="only"){S.tlAll=d.dataset.tlview==="all";renderEl();tlFocus(S.tl.steps[S.tl.i],HX.T)}
  else if(d.dataset.tlview==="table"){const T=S.tl;T.other=null;S.el=HX.T;S.mode="settled";renderEl();tlFocus(T.steps[T.i],HX.T)}else if(d.dataset.tl!=null)tlGo(+d.dataset.tl);else if(d.dataset.tlp){S.tlOnly=S.tlOnly===d.dataset.tlp?null:d.dataset.tlp;renderEl()}
  else if(d.dataset.tlpaint){S.tlPaint=!S.tlPaint;renderEl()}else tlGo(S.tl.i+(+d.dataset.tlstep))});
/* keys while the history is open: they come before the page's own arrows (the attention list) */
document.addEventListener("keydown",e=>{const T=S.tl;if(!T||(S.tab!=="el"&&S.tab!=="pg")||e.ctrlKey||e.metaKey||e.altKey)return;const t=e.target||{};
  if(/INPUT|SELECT|TEXTAREA/.test(t.tagName||"")||t.isContentEditable||document.querySelector("dialog[open]"))return;
  const C=$("#xpC");if(C&&!C.hidden)return;           /* a figure's card is open: its keys */
  if(["ArrowLeft","ArrowRight","ArrowUp","ArrowDown"].includes(e.key)){e.preventDefault();e.stopImmediatePropagation();const d=e.key==="ArrowRight"||e.key==="ArrowDown"?1:-1;
    if(e.shiftKey){const ch=tlChapters(T.steps),k=ch.findIndex(c=>T.i>=c.from&&T.i<=c.to),c=ch[Math.max(0,Math.min(ch.length-1,k+d))];tlGo(c.to)}else tlGo(T.i+d);return}
  if(e.key==="p"&&!e.shiftKey){e.preventDefault();e.stopImmediatePropagation();S.tlPaint=!S.tlPaint;renderEl();return}
  if(e.key==="PageDown"||e.key==="PageUp"){const w=$("#tlw");if(w){e.preventDefault();e.stopImmediatePropagation();w.scrollBy({top:(e.key==="PageDown"?1:-1)*Math.max(40,w.clientHeight*.8),behavior:"smooth"})}return}
  if(e.key==="e"&&!e.shiftKey){e.preventDefault();e.stopImmediatePropagation();tlExpand();return}
  if(e.key==="Escape"){e.preventDefault();e.stopImmediatePropagation();tlClose();tabMark()}},true);
