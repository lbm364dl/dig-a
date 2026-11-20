/* History: how this part was made. Above the table, its life as chapters (one run of one hand: a unit agent, a book step, a check,
   a reviewer), each with what it did in icons and counts, and its steps as dots; the step open below them in a sentence. The table
   shows the part as it stood after that step, its cells painted by who gave each figure (the vision model, an agent typing from the
   scan — with whether the vision model read the same —, a fix made on sight, a held digit), and the cells the step touched ringed.
   Keys: ← → a step, Shift+← → a chapter, p the paint, Esc back to the table as it is now. */
async function tlOpen(){const ref=S.ref;if(!ref||!S.el)return;const t=await api("/api/timeline",{slug:S.slug,ref});if(S.ref!==ref)return;
  S.elNow=S.el;S.tl={ref,steps:t.steps,i:t.steps.length-1};S.mode="settled";if(S.tlPaint==null)S.tlPaint=true;await tlGo(t.steps.length-1)}
async function tlGo(i){const T=S.tl;if(!T)return;i=Math.max(0,Math.min(T.steps.length-1,i));T.i=i;
  const last=i===T.steps.length-1;
  T.cache=T.cache||new Map();
  const get=j=>{const x=T.steps[j];if(!x||j===T.steps.length-1)return null;if(!T.cache.has(x.n))T.cache.set(x.n,api("/api/element",{slug:S.slug,ref:T.ref,upto:x.n}));return T.cache.get(x.n)};
  S.el=last||window.FOLIO_STATIC?S.elNow:await get(i);      /* online, the table is shown as it is now at every step */if(S.tl!==T||T.i!==i)return;
  const rx=$("#tlch")?$("#tlch").scrollLeft:0;renderEl();if($("#tlch"))$("#tlch").scrollLeft=rx;get(i+1);get(i-1);     /* the neighbours load meanwhile: the next step shows at once */
  const tw=$("#tw"),td=document.querySelector("#tw td.tlchg");
  if(tw&&td){const a=tw.getBoundingClientRect(),b=td.getBoundingClientRect();if(b.top<a.top+40||b.bottom>a.bottom-10)td.scrollIntoView({block:"center",inline:"nearest"})}
  const rl=$("#tlch"),r=$("#tlch .tch.on");if(rl&&r&&(r.offsetLeft<rl.scrollLeft||r.offsetLeft+r.offsetWidth>rl.scrollLeft+rl.clientWidth))rl.scrollLeft=r.offsetLeft-24}
/* the record changed while the history is open (the reader's own decision, or an agent's): its steps are read again. On the latest
   step the reader stays on the latest; on an earlier one they stay on that step. `now` is the part as it stands, when already loaded */
async function tlRefresh(now){const T=S.tl;if(!T||T.ref!==S.ref)return;
  let t,el;try{[t,el]=await Promise.all([api("/api/timeline",{slug:S.slug,ref:T.ref}),now||api("/api/element",{slug:S.slug,ref:T.ref})])}catch(e){return}
  if(S.tl!==T||S.ref!==T.ref)return;
  const wasLast=T.i===T.steps.length-1,n=(T.steps[T.i]||{}).n,same=t.steps.length===T.steps.length&&(t.steps[t.steps.length-1]||{}).n===(T.steps[T.steps.length-1]||{}).n;
  S.elNow=el;if(same&&wasLast){S.el=el;renderEl();return}
  T.steps=t.steps;T.cache=new Map();const at=wasLast?-1:t.steps.findIndex(x=>x.n===n);
  await tlGo(at<0?t.steps.length-1:at)}
function tlClose(){if(!S.tl)return;S.el=S.elNow||S.el;S.tl=null;S.elNow=null;renderEl()}

/* who worked: "claude subagent (sonnet, tabgencom-fr-1928-p1 step, run …) for catalin" -> a book step on sonnet */
function tlHand(by){by=String(by||"");const m=by.match(/^claude[^(]*\(([^)]*)\)/i);
  if(!m){if(/^folio|^dig-a|check/i.test(by))return{icon:"calc",word:"checks",sub:"dig-a",agent:false};
    if(/^viewer$|online|reviewer/i.test(by))return{icon:"person",word:"a reviewer",sub:"",agent:false};
    return{icon:"person",word:by.replace(/\s+for\s+\S+$/,"")||"someone",sub:"",agent:false}}
  const parts=m[1].split(",").map(x=>x.trim()),model=/^(opus|sonnet|haiku|fable)/i.test(parts[0])?parts[0]:"",what=parts.slice(model?1:0).join(" ");
  const word=/\bcomments?\b|\bc\d{3}\b/.test(what)?"answering comments":/\bstep\b/.test(what)?"a book step":/\brefresh\b|ratio|-\d+-\d+/.test(what)&&/refresh|ratio/.test(what)?"a refresh":/project|tool/.test(what)?"a change to dig-a":/showcase/.test(what)?"a showcase pass":"a unit";
  return{icon:"robot",word,sub:model,agent:true}}
/* the steps as chapters: a run of steps by one hand */
function tlChapters(steps){const out=[];steps.forEach((s,j)=>{const c=out[out.length-1];if(c&&c.by===s.by)c.to=j;else out.push({by:s.by,from:j,to:j,at:s.at})});return out}
const TL_ICON=s=>s.kind==="reading"?(s.reader==="import"?"keyboard":/ocr|paddle|rapid/.test(s.reader||"")?"scan":s.reader==="textlayer"?"doc":"eye")
  :{adopt:"seal",correct:"pencil",drop:"minus",issue:"flag",resolve:"check",resettle:"check",decide:"clock",checked:"target",note:"note",role:"tag",span:"span",header:"header",header_cell:"header",key:"sup",rename:"rename",cite:"footnote",waits:"clock",retire:"archive",retire_reading:"archive"}[s.kind]||"note";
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
function tlPaintOf(el){const out=new Map(),base=el.base||{},R=base.reader||"",vl=(el.readings||[]).filter(r=>r.reader==="vlm"&&!r.is_base&&r.distance&&r.distance.differ);
  const fixes=el.corrected||{};
  for(const r of el.rows||[])for(const c of el.columns||[]){const v=String((r.cells||{})[c.id]??"").trim();if(!/[\d?]/.test(v))continue;      /* figures: words are painted by nobody */const k=r.id+"|"+c.id;
    if(/\?/.test(v)){out.set(k,"held");continue}
    const fx=(fixes[k]||[]).filter(x=>String(x.after??"").trim()===v).slice(-1)[0];
    if(fx){out.set(k,/viewer|online|reviewer/i.test(String(fx.by||""))&&!/claude/i.test(String(fx.by||""))?"person":"fix");continue}
    if(R==="vlm"){out.set(k,"vlm");continue}
    if(/ocr|paddle|rapid/.test(R)){out.set(k,"ocr");continue}
    if(R==="textlayer"){out.set(k,"text");continue}
    if(R==="import"){let cov=false,agree=false,said=null;
      for(const x of vl){const d=x.distance;if(!(d.rows_in||[]).includes(r.id)||!(d.cols_in||[]).includes(c.id))continue;cov=true;if(k in d.differ){said=said??d.differ[k]}else agree=true}
      out.set(k,agree?"agree":cov?"over":"typed");if(!agree&&cov){out.set(k+"#",said);out.set(k+"#why",!!((el.doubts||{})[k]||[]).length||!!((el.settled||{})[k]||[]).length||(el.history||[]).some(e=>e.event==="checked"&&e.row===r.id&&e.col===c.id))}continue}}
  return out}
function tlHtml(){S.tlP=S.el?tlPaintOf(S.el):new Map();if(S.tlOnly&&![...S.tlP.values()].includes(S.tlOnly))S.tlOnly=null;const T=S.tl,st=T.steps[T.i],n=T.steps.length,ch=tlChapters(T.steps),h=tlHand(st.by);
  const when=new Date(String(st.at||"").replace(" ","T")),day=isNaN(when)?"":when.toLocaleDateString(undefined,{day:"numeric",month:"short"})+" "+when.toLocaleTimeString([],{hour:"2-digit",minute:"2-digit",hour12:false});
  /* until agents record their decisions as fields (R114), a long record shows its first clause; the whole is on hover */
  const brief=t=>{t=String(t||"");const m=t.slice(0,140).match(/^(.{20,}?)(?:[;(]|\. |, so |: (?=[a-z]{2,} [a-z]))/);const b=m?m[1].trim():t.length>140?t.slice(0,130).replace(/\s+\S*$/,""):t;return b===t?esc(t):`<span data-tip="${esc(esc(t))}">${esc(b)} <span class="dim">…</span></span>`};
  const items=st.items&&st.items.length>1?`<ul>${st.items.slice(0,3).map(t=>`<li>${brief(t)}</li>`).join("")}${st.items.length>3?`<li class="more" data-tip="${esc(esc(st.items.slice(3).join("\n")))}">and ${st.items.length-3} more</li>`:""}</ul>`:`<p>${brief(st.text)}</p>`;
  const online=window.FOLIO_STATIC&&T.i<n-1?`<span class="tlc">${ic("table")}online, the table is shown as it is now</span>`:"";
  const touched=st.cells.length?`<span class="tlc">${ic("cell")}${st.cells.length} cell${st.cells.length===1?"":"s"} ringed in the table</span>`:st.whole?`<span class="tlc">${ic("table")}the whole table, laid out anew</span>`:"";
  /* the paint's legend, with how many cells of each in the table as shown */
  const P=S.tlP||new Map(),cnt={};for(const [k,v] of P)if(!k.includes("#"))cnt[v]=(cnt[v]||0)+1;
  const leg=PAINT.filter(([k])=>cnt[k]).map(([k,i,w,tip])=>`<button type="button" class="tpl p-${k}${S.tlOnly===k?" on":""}" data-tlp="${k}" data-tip="${esc(tip+(S.tlOnly===k?". Click again to show every kind":". Click to show only these"))}"><i class="sw"></i>${ic(i)}${esc(w)}<b>${cnt[k]}</b></button>`).join("");
  /* what the table as shown is, in one sentence: whose reading it starts from, and what that reading replaced */
  const bs=(S.el&&S.el.base)||{},bw=bs.reader==="import"?"typed from the scan by an agent":bs.reader==="vlm"?"the vision model's reading":/ocr|paddle|rapid/.test(bs.reader||"")?"the OCR's reading":bs.reader==="textlayer"?"the PDF's own text":"";
  const ad=T.steps.slice(0,T.i+1).filter(x=>x.kind==="adopt"),la=ad[ad.length-1],was=ad.length>1?ad[ad.length-2]:null,wday=x=>{const t=new Date(String(x.at||"").replace(" ","T"));return isNaN(t)?"":t.toLocaleDateString(undefined,{day:"numeric",month:"short"})};
  const wword=r=>r==="import"?"an earlier typing":r==="vlm"?"the vision model's reading":/ocr|paddle|rapid/.test(r||"")?"the OCR's reading":"an earlier reading";
  const vlmEver=T.steps.slice(0,T.i+1).some(x=>x.kind==="reading"&&x.reader==="vlm");
  const before=ad.slice(0,-1).map(x=>x.reader==="import"?"typed":x.reader||"?"),runs=[];for(const r of before){const l=runs[runs.length-1];if(l&&l.r===r)l.n++;else runs.push({r,n:1})}
  const bword=({r,n})=>r==="typed"?(n>1?`${n} typings by an agent`:"a typing by an agent"):r==="vlm"?(n>1?`${n} readings by the vision model`:"the vision model's reading"):/ocr|paddle|rapid/.test(r)?"the OCR's reading":"another reading";
  const sum=bw?`<p class="tlsum">${ic(bs.reader==="import"?"keyboard":bs.reader==="vlm"?"eye":"scan")}<span>The table is <b>${esc(bw)}</b>${la?`, taken on ${esc(wday(la))}`:""}.${runs.length?` Before it: ${esc(runs.map(bword).join(", then "))}.`:""}</span></p>`:"";
  return`<div class="tl2">${sum}
    <div class="tlch" id="tlch">${ch.map((c,k)=>tlChapterHtml(T,c,k)).join('<span class="tcha" aria-hidden="true"></span>')}</div>
    <div class="tls"><button type="button" class="ic" data-tlstep="-1" aria-label="earlier step" data-tip="Earlier step  <kbd>←</kbd>" ${T.i?"":"disabled"}>‹</button>
      <span class="tlsi k-${TL_KIND[st.kind]||"note"}">${ic(TL_ICON(st))}</span>
      <div class="tlb"><div class="tlh"><b>${esc(h.word)}</b>${h.sub?`<span class="dim">${esc(h.sub)}</span>`:""}<span class="dim">${esc(day)}</span><span class="dim tln">step ${T.i+1} of ${n}</span></div>${items}${touched}${online}</div>
      <button type="button" class="ic" data-tlstep="1" aria-label="later step" data-tip="Later step  <kbd>→</kbd>" ${T.i<n-1?"":"disabled"}>›</button>
      <button type="button" class="ic" id="tlX" aria-label="close the history" data-tip="Back to the table as it is now  <kbd>Esc</kbd>">✕</button></div>
    ${leg?`<div class="tpleg${S.tlPaint?"":" off"}"><button type="button" class="tpt${S.tlPaint?" on":""}" data-tlpaint="1" data-tip="Paint the cells by who gave each figure  <kbd>p</kbd>">${ic("region")}Who gave each figure</button>${S.tlPaint?leg:""}</div>`:""}</div>`}
/* after the table is drawn: the step's cells ringed, every cell painted */
function tlMark(){const T=S.tl;if(!T)return;const st=T.steps[T.i];
  for(const k of st.cells){const td=tdOf(k);if(td)td.classList.add("tlchg")}
  const tw=$("#tw");if(!tw)return;tw.classList.toggle("tlpaint",!!S.tlPaint);tw.classList.toggle("tlonly",!!S.tlOnly);
  if(!S.tlPaint)return;const P=S.tlP||new Map();
  for(const [k,v] of P){if(k.includes("#"))continue;const td=tdOf(k);if(!td)continue;td.classList.add("p-"+v);if(S.tlOnly===v)td.classList.add("tlsel");
    if(v==="over"){const said=P.get(k+"#");if(said!=null&&!td.dataset.tlsaid){td.dataset.tlsaid=said;td.dataset.tip=(td.dataset.tip?td.dataset.tip+"\n":"")+`Typed by an agent; the vision model read ${said||"nothing"} here. ${P.get(k+"#why")?"A doubt or a check on this cell says why.":"Nothing on this cell says why."}`}}}}
document.addEventListener("click",e=>{const d=e.target.closest&&e.target.closest("#tabEl [data-tl],#tabEl [data-tlstep],#tabEl #tlX,#tabEl [data-tlp],#tabEl [data-tlpaint]");if(!d)return;
  if(d.id==="tlX")tlClose();else if(d.dataset.tl!=null)tlGo(+d.dataset.tl);else if(d.dataset.tlp){S.tlOnly=S.tlOnly===d.dataset.tlp?null:d.dataset.tlp;renderEl()}
  else if(d.dataset.tlpaint){S.tlPaint=!S.tlPaint;renderEl()}else tlGo(S.tl.i+(+d.dataset.tlstep))});
/* keys while the history is open: they come before the page's own arrows (the attention list) */
document.addEventListener("keydown",e=>{const T=S.tl;if(!T||(S.tab!=="el"&&S.tab!=="pg")||e.ctrlKey||e.metaKey||e.altKey)return;const t=e.target||{};
  if(/INPUT|SELECT|TEXTAREA/.test(t.tagName||"")||t.isContentEditable||document.querySelector("dialog[open]"))return;
  const C=$("#xpC");if(C&&!C.hidden)return;           /* a figure's card is open: its keys */
  if(e.key==="ArrowLeft"||e.key==="ArrowRight"){e.preventDefault();e.stopImmediatePropagation();const d=e.key==="ArrowRight"?1:-1;
    if(e.shiftKey){const ch=tlChapters(T.steps),k=ch.findIndex(c=>T.i>=c.from&&T.i<=c.to),c=ch[Math.max(0,Math.min(ch.length-1,k+d))];tlGo(c.to)}else tlGo(T.i+d);return}
  if(e.key==="p"&&!e.shiftKey){e.preventDefault();e.stopImmediatePropagation();S.tlPaint=!S.tlPaint;renderEl();return}
  if(e.key==="Escape"){e.preventDefault();e.stopImmediatePropagation();tlClose();tabMark()}},true);
