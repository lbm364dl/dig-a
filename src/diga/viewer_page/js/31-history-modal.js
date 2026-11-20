/* History, full screen: how a part was made, step by step. Left, the steps in order, grouped by the run that made them. Middle, the
   table as it stood after the step, with what the step did drawn on it: a fixed figure shows its old value struck through above the
   new one, a cell the step looked at (a doubt, a settlement, a check) is ringed with the step's icon, everything else is faded. Right,
   each cell the step touched with its picture from the scan, what it was and became, and the agent's words in short. Keys: ↑ ↓ a step,
   Page Up / Page Down a run, p who gave each figure, Esc closes. */
const HX={};
const hic=n=>ICONS[n]?ic(n):licon(n);      /* the small set first, else the larger one */
function hxDlg(){let d=$("#hxM");if(d)return d;d=document.createElement("dialog");d.id="hxM";d.setAttribute("aria-label","History of this part");
  d.innerHTML=`<div class="hxw"><header class="hxh"><span class="hxt"></span><span class="hxsum"></span><span class="hxsp"></span>
    <div class="hxmode" role="group" aria-label="what the table shows"><button type="button" data-hxm="story" class="on" data-tip="What the table is made of, and each figure's story  <kbd>o</kbd>">${hic("layers")}Overview</button><button type="button" data-hxm="steps" data-tip="Every step in order  <kbd>s</kbd>">${hic("history")}Step by step</button><button type="button" data-hxm="paint" data-tip="Paint every figure by who gave it  <kbd>p</kbd>">${hic("region")}Who gave each figure</button><button type="button" data-hxm="page" data-tip="The page, with where the step worked drawn on it  <kbd>g</kbd>">${hic("page")}On the page</button></div>
    <button type="button" class="ic hxx" aria-label="close" data-tip="Close  <kbd>Esc</kbd>">✕</button></header>
    <nav class="hxl" aria-label="steps"></nav><section class="hxc"></section><aside class="hxr"></aside><footer class="hxkeys"></footer></div>`;
  document.body.appendChild(d);
  d.addEventListener("close",()=>{HX.open=false;hxScanHome()});
  d.addEventListener("click",e=>{if(e.target===d){d.close();return}
    const x=e.target.closest(".hxx");if(x){d.close();return}
    const s=e.target.closest("[data-hxs]");if(s){hxGo(+s.dataset.hxs);return}
    const m=e.target.closest("[data-hxm]");if(m){HX.mode=m.dataset.hxm;hxDraw();return}
    const fl=e.target.closest("[data-hxf]");if(fl){HX.showFirst=fl.dataset.hxf==="1";HX.flipKeep=true;hxDraw();return}
    const sg=e.target.closest("[data-hxstage]");if(sg){hxStage(sg.dataset.hxstage);return}
    const td=e.target.closest("#hxM td[data-k],#hxM .hxsc [data-k]");if(td&&HX.mode==="story"){HX.sel=td.dataset.k;hxDraw();return}
    const c=e.target.closest("[data-hxk]");if(c){hxFlash(c.dataset.hxk);return}});
  d.addEventListener("keydown",e=>{if(e.ctrlKey||e.metaKey||e.altKey)return;const k=e.key;
    if(k==="o"||k==="s"){e.preventDefault();HX.mode=k==="o"?"story":"steps";hxDraw();return}
    if(HX.mode==="story"&&k==="v"){e.preventDefault();HX.scan=!HX.scan;hxDraw();return}
    if(HX.mode==="story"&&k==="f"){e.preventDefault();HX.showFirst=!HX.showFirst;HX.flipKeep=true;hxDraw();return}
    if(HX.mode==="story"){if(/^[1-9]$/.test(k)){e.preventDefault();const st=HX.stages[+k-1];if(st)hxStage(st.key);return}
      if(k==="ArrowDown"||k==="ArrowUp"){e.preventDefault();const L=HX.stages||[],j=L.findIndex(x=>x.key===HX.stage),n=Math.max(0,Math.min(L.length-1,j<0?0:j+(k==="ArrowDown"?1:-1)));if(L[n])hxStage(L[n].key,true);return}
      if(k==="ArrowRight"||k==="ArrowLeft"||k==="n"||k==="N"){e.preventDefault();if(!HX.stage&&HX.stages&&HX.stages[0]){HX.stage=HX.stages[0].key}hxNextMarked(k==="ArrowRight"||k==="n"?1:-1);return}
      if(k==="Escape"&&HX.stage){e.preventDefault();HX.stage=null;HX.sel=null;hxDraw();return}return}
    if(k==="ArrowDown"||k==="ArrowUp"){e.preventDefault();hxGo(HX.i+(k==="ArrowDown"?1:-1))}
    else if(k==="PageDown"||k==="PageUp"){e.preventDefault();const ch=tlChapters(HX.steps),j=ch.findIndex(c=>HX.i>=c.from&&HX.i<=c.to),c=ch[Math.max(0,Math.min(ch.length-1,j+(k==="PageDown"?1:-1)))];hxGo(k==="PageDown"?c.from:c.from)}
    else if(k==="Home"){e.preventDefault();hxGo(0)}else if(k==="End"){e.preventDefault();hxGo(HX.steps.length-1)}
    else if(k==="p"){e.preventDefault();HX.mode=HX.mode==="paint"?"steps":"paint";hxDraw()}
    else if(k==="g"){e.preventDefault();HX.mode=HX.mode==="page"?"steps":"page";hxDraw()}});
  d.addEventListener("mouseover",e=>{const it=e.target.closest(".hxitem");d.querySelectorAll(".hxbx.hl").forEach(x=>x.classList.remove("hl"));if(it)d.querySelectorAll(`.hxbx[data-k="${CSS.escape(it.dataset.hxk)}"]`).forEach(x=>x.classList.add("hl"))});
  return d}
async function hxOpen(){
  if(!S.ref&&S.pv){const m=(S.pv.elements||[]).filter(x=>x.group!=="scratch").sort((a,b)=>((a.box||[0,0])[1]-(b.box||[0,0])[1])||((a.box||[0])[0]-(b.box||[0])[0])),f=m.find(x=>(x.kind||x.role)==="table")||m[0];if(f)await selectEl(f.ref,{pan:true})}
  if(!S.ref||!S.el)return status("open a table first","new");
  const ref=S.ref,t=await api("/api/timeline",{slug:S.slug,ref});if(S.ref!==ref)return;
  Object.assign(HX,{ref,slug:S.slug,page:S.page,steps:t.steps,i:t.steps.length-1,now:S.el,cache:new Map(),mode:HX.mode||"story",open:true,sel:null,stage:null});
  const d=hxDlg();if(!d.open)d.showModal();await hxGo(HX.i)}
function hxEl(j){const x=HX.steps[j];if(!x)return Promise.resolve(null);if(j===HX.steps.length-1||window.FOLIO_STATIC)return Promise.resolve(HX.now);
  if(!HX.cache.has(x.n))HX.cache.set(x.n,api("/api/element",{slug:HX.slug,ref:HX.ref,upto:x.n}));return HX.cache.get(x.n)}
async function hxGo(i){i=Math.max(0,Math.min(HX.steps.length-1,i));HX.i=i;const [a,b]=await Promise.all([hxEl(i),i?hxEl(i-1):null]);if(HX.i!==i)return;
  HX.el=a;HX.prev=b;hxDraw();hxEl(i+1);hxEl(i-2)}
/* what the step did, cell by cell: from the step's own fields; a reading taken as the table, from the table before and after */
function hxDid(st,el,prev){const did=new Map(),put=(k,o)=>{const p=did.get(k)||{};did.set(k,{...p,...o})};
  for(const w of st.what||[]){if(!w.row)continue;const k=w.row+"|"+(w.col||"");
    if("after" in w)put(k,{kind:"fix",before:w.before,after:w.after,text:w.text,seen:w.seen});else put(k,{kind:w.kind,text:w.text,seen:w.seen,outcome:w.outcome,use:w.use,doubt:w.doubt})}
  if(!st.what)for(const k of st.cells||[])put(k,{kind:st.kind==="correct"?"fix":st.kind,text:st.text});      /* steps published before they carried their fields */
  HX.whole=false;
  if(st.kind==="adopt"&&prev&&el){const pr=new Map((prev.rows||[]).map(r=>[r.id,r.cells||{}]));let n=0,tot=0;const ch=[];
    for(const r of el.rows||[]){const o=pr.get(r.id);for(const c of el.columns||[]){const v=String((r.cells||{})[c.id]??"").trim();if(!v)continue;tot++;const w=o?String(o[c.id]??"").trim():null;if(w!==v){n++;ch.push([r.id+"|"+c.id,w,v])}}}
    if(n>0.4*tot)HX.whole=true;else for(const [k,w,v] of ch)put(k,{kind:"fix",before:w,after:v})}
  return did}
const HX_KIND={fix:["pencil","fixed"],issue:["flag","doubt raised"],resolve:["check","doubt settled"],resettle:["check","settled again"],decide:["clock","decided meanwhile"],checked:["target","checked against the print"],note:["note","note"],role:["tag","line role"],span:["span","printed across"],drop:["minus","line dropped"]};
function hxTitle(st){const n=st.count||1,c=(st.what||[]).length;
  switch(st.kind){case"reading":return(st.reader==="import"?"Typed from the scan by an agent":st.reader==="vlm"?"Read by the vision model":/ocr|paddle|rapid/.test(st.reader||"")?"Read by the OCR":"Read")+(st.size?` (${st.size[0]} × ${st.size[1]})`:"");
    case"adopt":return st.first?"Taken as the table":"A new reading replaces the table";case"correct":return`${c||n} figure${(c||n)===1?"":"s"} fixed`;
    case"issue":return`${n} doubt${n===1?"":"s"} raised`;case"resolve":return`${n} doubt${n===1?"":"s"} settled`;case"decide":return`${n} decision${n===1?"":"s"} meanwhile`;
    case"checked":return`${n} figure${n===1?"":"s"} checked against the print`;case"role":return`${n} line role${n===1?"":"s"} recorded`;case"header":return"The printed header recorded";
    case"header_cell":return`${n} header cell${n===1?"":"s"} changed`;case"span":return`${n} figure${n===1?"":"s"} printed across columns`;case"note":return`${n} note${n===1?"":"s"}`;
    case"key":return`${n} footnote key${n===1?"":"s"} set apart`;case"drop":return`${n} line${n===1?"":"s"} dropped`;default:return st.text.split(":")[0].slice(0,60)}}
const hxBrief=t=>{t=String(t||"");const m=t.slice(0,160).match(/^(.{20,}?)(?:[;(]|\. |, so |: (?=[a-z]{2,} [a-z]))/);return m?m[1].trim():t.length>150?t.slice(0,140).replace(/\s+\S*$/,"")+" …":t};
/* the printed header over the table, its cells spanning columns and levels as printed; with none recorded, the columns' names */
const hxTidy=t=>String(t||"").replace(/\s*\/\s*/g," ").trim();
function hxHead(el){const cols=(el.columns||[]).map(c=>c.id),H=((el.structure||{}).header||[]).filter(h=>(h.cols||[]).length&&h.levels);
  if(!H.length)return`<tr><th>#</th>${cols.map(c=>`<th>${esc(c==="label"?"":colName(el,c))}</th>`).join("")}</tr>`;
  const L=Math.max(...H.map(h=>h.levels[1]||h.levels[0])),rows=[];
  for(let l=1;l<=L;l++){let tr=l===1?`<th rowspan="${L}">#</th>`:"";
    for(let i=0;i<cols.length;){const c=cols[i],st=H.find(h=>h.levels[0]===l&&h.cols[0]===c);
      if(st){const n=st.cols.length,rs=(st.levels[1]||l)-l+1;tr+=`<th colspan="${n}" rowspan="${rs}"${n>1?' class="span"':""}>${esc(hxTidy(st.text))}</th>`;i+=n;continue}
      const cov=H.some(h=>h.cols.includes(c)&&h.levels[0]<l&&(h.levels[1]||h.levels[0])>=l);
      if(!cov)tr+=`<th></th>`;i++}
    rows.push(`<tr>${tr}</tr>`)}
  return rows.join("")}
const hxCol=(el,c)=>{const H=((el.structure||{}).header||[]).filter(h=>(h.cols||[]).includes(c)).sort((a,b)=>a.levels[0]-b.levels[0]);return H.length?H.map(h=>hxTidy(h.text)).join(" › "):colName(el,c)};
/* where on the page the step worked: the region a reading was read from, the boxes of the cells it touched; the part's own box dashed */
function hxRegions(st,el,did){const out=[],boxes=new Map(((S.cells&&S.cells.ref===HX.ref&&S.cells.cells)||[]).filter(c=>c.box).map(c=>[cellKey(c),c.box]));
  if(st.reading){const r=(el.readings||[]).find(x=>x.id===st.reading)||(HX.now.readings||[]).find(x=>x.id===st.reading);
    if(r&&r.box)out.push({box:r.box,kind:"read",tip:st.kind==="adopt"?"where the reading taken as the table was read":"where this reading was read"});
    else HX.noBox=r&&r.reader==="import"?"typed by an agent: no region of the page is recorded with it":"no region recorded with this reading"}
  for(const [k,x] of did){const b=boxes.get(k);if(b)out.push({box:b,kind:x.kind||"fix",k,tip:k});
    else if(k.endsWith("|")){const rb=[...boxes].filter(([kk])=>kk.startsWith(k)).map(([,b])=>b);if(rb.length)out.push({box:[Math.min(...rb.map(b=>b[0])),Math.min(...rb.map(b=>b[1])),Math.max(...rb.map(b=>b[2])),Math.max(...rb.map(b=>b[3]))],kind:x.kind,k,tip:k})}}
  return out}
function hxPage(st,el,did,w){HX.noBox="";const R=hxRegions(st,el,did),eb=el.box;
  const bx=(b,cls,extra)=>`<i class="hxbx ${cls}"${extra||""} style="left:${b[0]/10}%;top:${b[1]/10}%;width:${(b[2]-b[0])/10}%;height:${(b[3]-b[1])/10}%"></i>`;
  return`<div class="hxpg"><img alt="the page" src="/img?slug=${encodeURIComponent(HX.slug)}&page=${HX.page}&w=${w}">${eb?bx(eb,"el"):""}${R.map(r=>bx(r.box,"h-"+r.kind,` data-k="${esc(r.k||"")}" data-tip="${esc(r.tip)}"`)).join("")}</div>
    ${HX.noBox?`<p class="hxnb">${hic("keyboard")}${esc(HX.noBox)}</p>`:R.length?"":`<p class="hxnb">${hic("page")}nothing of this step has a place on the page</p>`}`}
function hxDraw(){if(HX.mode==="story"){hxStory();return}hxScanHome();const d=$("#hxM");if(!d||!HX.el)return;d.querySelector(".hxc").classList.remove("hxsplit");const st=HX.steps[HX.i],el=HX.el,did=hxDid(st,el,HX.prev),paint=HX.mode==="paint";
  d.querySelectorAll("[data-hxm]").forEach(b=>b.classList.toggle("on",b.dataset.hxm===HX.mode));
  d.querySelector(".hxt").textContent=(el.name||el.title||HX.ref.split("/").pop());
  const bs=el.base||{};d.querySelector(".hxsum").innerHTML=`${hic(bs.reader==="import"?"keyboard":bs.reader==="vlm"?"eye":"scan")}${esc(bs.reader==="import"?"typed from the scan by an agent":bs.reader==="vlm"?"the vision model's reading":"read by "+(bs.reader||"?"))}`;
  /* left: the steps by run */
  const ch=tlChapters(HX.steps),day=t=>{const x=new Date(String(t||"").replace(" ","T"));return isNaN(x)?"":x.toLocaleDateString(undefined,{day:"numeric",month:"short"})+" "+x.toLocaleTimeString([],{hour:"2-digit",minute:"2-digit",hour12:false})};
  const L=d.querySelector(".hxl"),ly=L.scrollTop;
  L.innerHTML=ch.map(c=>{const h=tlHand(c.by);let s=`<div class="hxg"><div class="hxgh" data-tip="${esc(esc(String(c.by||"")))}">${hic(h.icon)}<b>${esc(h.word)}</b>${h.sub?`<span>${esc(h.sub)}</span>`:""}<span class="hxgd">${esc(day(c.at).split(" ")[0]+" "+(day(c.at).split(" ")[1]||""))}</span></div>`;
    for(let j=c.from;j<=c.to;j++){const x=HX.steps[j];s+=`<button type="button" class="hxs k-${TL_KIND[x.kind]||"note"}${j===HX.i?" on":""}" data-hxs="${j}">${hic(TL_ICON(x))}<span>${esc(hxTitle(x))}</span></button>`}
    return s+"</div>"}).join("");
  L.scrollTop=ly;const on=L.querySelector(".hxs.on");if(on){const a=L.getBoundingClientRect(),b=on.getBoundingClientRect();if(b.top<a.top||b.bottom>a.bottom)on.scrollIntoView({block:"center"})}
  /* middle: the table after the step */
  const P=paint?tlPaintOf(el):null,cols=el.columns||[];
  const cell=(r,c)=>{const k=r.id+"|"+c.id,v=String((r.cells||{})[c.id]??""),x=did.get(k)||did.get(r.id+"|"),cls=[];let inner=esc(v);
    if(paint){const p=P.get(k);if(p)cls.push("p-"+p)}
    else if(x){cls.push("hit","h-"+(x.kind||"fix"));if(x.kind==="fix"&&did.get(k))inner=`<s>${esc(x.before??"")||"&nbsp;"}</s>${esc(x.after??v)}`;else if(did.get(k))inner+=`<i class="hxi">${hic((HX_KIND[x.kind]||["note"])[0])}</i>`}
    else if(!HX.whole)cls.push("dim");
    return`<td class="${cls.join(" ")}" data-k="${esc(k)}">${inner}</td>`};
  const rowCls=r=>{const x=did.get(r.id+"|");return x?` class="hitrow h-${x.kind}"`:""};
  const C=d.querySelector(".hxc"),sy=C.scrollTop,sx=C.scrollLeft;
  const note=window.FOLIO_STATIC&&HX.i<HX.steps.length-1?`<p class="hxn">${hic("table")}Online the table is shown as it is now; the step's cells are marked on it.</p>`:HX.whole&&!paint?`<p class="hxn">${hic("table")}The whole table was taken from a new reading here: every figure came in with it.</p>`:"";
  if(HX.mode==="page"){C.innerHTML=`<div class="hxbig">${hxPage(st,el,did,1400)}</div>`;if(typeof adoptImgs==="function")adoptImgs(C)}
  else C.innerHTML=`${note}<table class="hxtab"><thead>${hxHead(el)}</thead><tbody>${(el.rows||[]).map((r,j)=>`<tr${rowCls(r)}><th>${j+1}</th>${cols.map(c=>cell(r,c)).join("")}</tr>`).join("")}</tbody></table>`;
  if(paint){const leg={};for(const [k,v] of P)if(!k.includes("#"))leg[v]=(leg[v]||0)+1;C.insertAdjacentHTML("afterbegin",`<p class="hxleg">${PAINT.filter(([k])=>leg[k]).map(([k,i,w])=>`<span class="p-${k}"><i class="sw"></i>${hic(i)}${esc(w)} <b>${leg[k]}</b></span>`).join("")}</p>`)}
  if(HX.drawnStep!==HX.i){HX.drawnStep=HX.i;const f=C.querySelector("td.hit,tr.hitrow");if(f)f.scrollIntoView({block:"center",inline:"nearest"});else C.scrollTop=0}else{C.scrollTop=sy;C.scrollLeft=sx}
  /* right: who, when, and each touched cell with its picture */
  const h=tlHand(st.by),boxes=new Map(((S.cells&&S.cells.ref===HX.ref&&S.cells.cells)||[]).filter(c=>c.box).map(c=>[cellKey(c),c.box]));
  const rowOf2=id=>(el.rows||[]).find(r=>r.id===id),lab=id=>{const r=rowOf2(id);return r?String(r.label||"").replace(/(\s*[—–\-.·…_]\s*){3,}/g," ").trim().slice(0,46)||lineWord(id):lineWord(id)};
  const pic=k=>{const b=boxes.get(k);if(!b)return"";const pad=[Math.max(0,b[0]-8),Math.max(0,b[1]-1.5),Math.min(1000,b[2]+8),Math.min(1000,b[3]+1.5)];return`<img alt="the print" loading="lazy" src="/img?slug=${encodeURIComponent(HX.slug)}&page=${HX.page}&box=${pad.map(x=>Math.round(x*10)/10).join(",")}&dpi=200">`};
  const items=[...did].filter(([k])=>!k.endsWith("|")||true).slice(0,40).map(([k,x])=>{const [row,col]=k.split("|"),K=HX_KIND[x.kind]||["note",x.kind];
    const val=x.kind==="fix"?`<span class="hxv"><s>${esc(x.before??"")||"—"}</s>${hic("fold")}<b>${esc(x.after??"")||"—"}</b></span>`:x.use!=null&&x.use!==""?`<span class="hxv">use <b>${esc(x.use)}</b></span>`:x.outcome?`<span class="hxo">${hic("check")}${esc(String(x.outcome).replace(/_/g," "))}</span>`:"";
    const words=[x.seen?`<p class="hxq"><span>printed</span>${esc(hxBrief(x.seen))}</p>`:"",x.doubt?`<p class="hxq"><span>doubt</span>${esc(hxBrief(x.doubt))}</p>`:"",x.text?`<p class="hxq" data-tip="${esc(esc(x.text))}"><span>${x.kind==="fix"?"why":"said"}</span>${esc(hxBrief(x.text))}</p>`:""].join("");
    return`<div class="hxitem h-${x.kind||"fix"}" data-hxk="${esc(k)}"><div class="hxih">${hic(K[0])}<b>${esc(lab(row))}</b>${col?`<span data-tip="${esc(esc(hxCol(el,col)))}">${esc(hxCol(el,col))}</span>`:""}</div>${pic(k)}${val}${words}</div>`}).join("");
  d.querySelector(".hxr").innerHTML=`<div class="hxst"><div class="hxsh">${hic(TL_ICON(st))}<b>${esc(hxTitle(st))}</b></div>
    <p class="hxwho">${hic(h.icon)}${esc(h.word)}${h.sub?` <span>${esc(h.sub)}</span>`:""} <span>${esc(day(st.at))}</span> <span class="hxn2">step ${HX.i+1} of ${HX.steps.length}</span></p>
    ${HX.mode==="page"?"":hxPage(st,el,did,520)}
    ${did.size?"":`<p class="hxq solo" data-tip="${esc(esc(st.text))}">${esc(hxBrief(st.text))}</p>`}</div>${items}`;
  d.querySelector(".hxkeys").innerHTML=`<span><kbd>↑</kbd><kbd>↓</kbd> a step</span><span><kbd>PgUp</kbd><kbd>PgDn</kbd> a run</span><span><kbd>p</kbd> who gave each figure</span><span><kbd>g</kbd> on the page</span><span><kbd>o</kbd> overview</span><span><kbd>Esc</kbd> close</span>`;
  if(typeof adoptImgs==="function")adoptImgs(d)}
function hxFlash(k){const td=$("#hxM").querySelector(`td[data-k="${CSS.escape(k)}"]`)||$("#hxM").querySelector(`td[data-k^="${CSS.escape(k.split("|")[0])}|"]`);if(!td)return;td.scrollIntoView({block:"center",inline:"center"});td.classList.remove("flash");void td.offsetWidth;td.classList.add("flash")}

/* ---- Overview: what the table is made of, and each figure's story ---------------------------------------------------------- */
function hxCellEvents(el,k){const [row,col]=k.split("|"),iss=new Map();const out=[];
  for(const e of el.history||[]){if(e.event==="issue"&&e.id)iss.set(e.id,e);
    const i=e.issue?iss.get(e.issue):null,r=e.row??(i&&i.row),c=e.col??(i&&i.col);if(r!==row||(c||null)!==(col||null)&&c)continue;if(r!==row)continue;
    if(["pinned","pinbox","reasons","placement_reviewed","part_of","explain"].includes(e.event))continue;out.push({...e,_issue:i})}
  return out}
/* each figure against the first reading of the table: kept as first read, changed when an agent typed the table, changed later by a
   fix, not in the first reading at all, or held. What the History opens on: the table coloured by it, the first value struck above. */
function hxSince(el){const R=(el.readings||[]).slice().sort((a,b)=>String(a.made).localeCompare(String(b.made))),first=R[0],out=new Map(),rowsOut=new Map(),dropped=[];
  const fixes=el.corrected||{},checked=new Set((el.history||[]).filter(e=>e.event==="checked"&&e.row).map(e=>e.row+"|"+e.col));
  const F=el.first&&el.first.id===(first&&first.id)?el.first:null;          /* the first reading in full, when the table is not that reading any more */
  const fr=F?new Map(F.rows.map(r=>[r.id,r.cells||{}])):null,rmap=F?F.rowmap||{}:null,cmap=F?F.colmap||{}:null,frIdx=F?new Map(F.rows.map((r,i)=>[r.id,i])):null;
  const flab=fid=>{const r=F&&F.rows.find(x=>x.id===fid);return r?String(r.cells.label??Object.values(r.cells)[0]??"").replace(/(\s*[—–\-.·…_]\s*){3,}/g," ").trim().slice(0,50):""};
  const d=first&&first.distance||{},rowsIn=new Set(d.rows_in||[]),colsIn=new Set(d.cols_in||[]);
  const labelCol=(el.columns||[])[0]&&(el.columns||[])[0].id;
  for(const r of el.rows||[]){
    if(first&&!rowsIn.has(r.id))rowsOut.set(r.id,"added");
    for(const c of el.columns||[]){const v=String((r.cells||{})[c.id]??"").trim(),k=r.id+"|"+c.id,fig=/\d/.test(v)&&c.id!==labelCol;
      const cov=first&&rowsIn.has(r.id)&&colsIn.has(c.id),was=cov?(k in (d.differ||{})?String(d.differ[k]):v):null;
      if(!v&&!(cov&&was&&was.trim()))continue;
      const fx=(fixes[k]||[]).slice(-1)[0];let kind,from=null;
      if(/\?/.test(v))kind="held";else if(!cov)kind=fig?"absent":null;else if((was||"").trim()===v)kind=fig?"same":null;
      else if(!fig)kind="words";
      else{/* a figure the first reading printed on another line of the same column: the line it came from */
        if(F){const fc=cmap[c.id],at=frIdx.get(rmap[r.id]);if(fc!=null)for(let o=1;o<=3&&!from;o++)for(const s of [-o,o]){const fr2=F.rows[at+s];if(fr2&&String(fr2.cells[fc]??"").trim()===v){from={row:fr2.id,label:flab(fr2.id),by:s};break}}}
        kind=from?"moved":fx&&String(fx.after??"").trim()===v?"fixed":"typed"}
      if(!kind)continue;
      out.set(k,{kind,was,from,fix:fx,checked:checked.has(k),doubt:!!((el.doubts||{})[k]||[]).length})}}
  if(F)for(const x of el.first.only_first||[]){const m=/^(\S+)\s+'(.*)'$/.exec(x);dropped.push({id:m?m[1]:x,label:m?m[2]:x})}
  for(const e of el.history||[])if(e.event==="drop"){const b=e.before&&typeof e.before==="object"?Object.values(e.before).filter(Boolean).join("  "):e.before;dropped.push({id:e.row,label:String(b||e.row).slice(0,90),why:e.reason,by:e.by})}
  /* who put the table as it is in place of the first reading, when and why: the adoption of the reading the table is now */
  const bid=(el.base||{}).id,ad=(el.history||[]).filter(e=>e.event==="adopt"&&e.reading===bid).slice(-1)[0],adopt=ad&&first&&bid!==first.id?ad:null;
  return{first,cells:out,rows:rowsOut,dropped,adopt}}
const SINCE=[["same","circle-check","kept as first read","The value is what the first reading gave; nobody changed it"],
  ["moved","move-vertical","moved from another line","The first reading had this figure on a nearby line (↓: it was higher, ↑: lower); press f to see the table as it read it"],
  ["typed","keyboard","changed by an agent's typing","The first reading gave something else; an agent typed the table over it"],
  ["fixed","pencil","changed later by a fix","Fixed after, by someone who looked at the print"],
  ["words","text","labels or words changed","A line's label or a word in the table is not what the first reading had"],
  ["absent","circle-dashed","figures on lines the first reading lacked","The first reading had no such line or column"],
  ["held","hold","held with ?","A digit nobody could make out"]];
function hxStages(el){const Z=hxSince(el),n={};for(const [,x] of Z.cells)(n[x.kind]=n[x.kind]||[]).push(x);HX.Z=Z;
  const fr=Z.first,who=fr?(fr.reader==="vlm"?"the vision model":fr.reader==="import"?"an agent typing":/ocr|paddle|rapid/.test(fr.reader||"")?"the OCR":fr.reader):"";
  HX.firstWho=who;
  const A=Z.adopt,aday=A?(()=>{const x=new Date(String(A.at).replace(" ","T"));return isNaN(x)?"":x.toLocaleDateString(undefined,{day:"numeric",month:"short"})})():"",ah=A?tlHand(A.by):null;
  const byAdopt=A?`Done on ${aday} by ${ah.word}${ah.sub?` (${ah.sub})`:""}, typing the table anew: “${hxBrief(A.reason||"")}”`:"";
  HX.byAdopt=byAdopt;
  const out=SINCE.filter(([k])=>n[k]).map(([k,i,t,tip])=>({key:k,icon:i,t:`${n[k].length} ${t}`,sub:["moved","typed","words","absent"].includes(k)&&A?byAdopt:tip,cells:[...Z.cells].filter(([,x])=>x.kind===k).map(([kk])=>kk)}));
  const add=[...Z.rows].filter(([,v])=>v==="added").map(([r])=>r);
  if(add.length)out.push({key:"rowsadded",icon:"row",t:`${add.length} line${add.length===1?"":"s"} the first reading did not have`,sub:A?byAdopt:"added: a heading, a line it missed, or one split from another",cells:add.flatMap(r=>(el.columns||[]).map(c=>r+"|"+c.id)),rows:add});
  if(Z.dropped.length)out.push({key:"dropped",icon:"minus",t:`${Z.dropped.length} line${Z.dropped.length===1?"":"s"} of the first reading taken out`,sub:A?byAdopt:"invented, merged into another, or header junk",cells:[],dropped:Z.dropped});
  return out}
function hxStory(){const d=$("#hxM");if(!d||!HX.now)return;const el=HX.now;
  d.querySelectorAll("[data-hxm]").forEach(b=>b.classList.toggle("on",b.dataset.hxm==="story"));
  d.querySelector(".hxt").textContent=(el.name||el.title||HX.ref.split("/").pop());
  const bs=el.base||{};d.querySelector(".hxsum").innerHTML=`${hic(bs.reader==="import"?"keyboard":bs.reader==="vlm"?"eye":"scan")}the table is ${esc(bs.reader==="import"?"typed from the scan by an agent":bs.reader==="vlm"?"the vision model's reading":"read by "+(bs.reader||"?"))}`;
  HX.stages=hxStages(el);const on=HX.stages.find(x=>x.key===HX.stage),mark=new Set(on?on.cells:[]);
  d.querySelector(".hxl").innerHTML=`<p class="hxlh">Each figure now, against the first reading${HX.firstWho?` (by ${esc(HX.firstWho)})`:""}</p>${HX.stages.map((x,j)=>`<button type="button" class="hxstg${x.tone?" "+x.tone:""}${HX.stage===x.key?" on":""}" data-hxstage="${x.key}"><kbd>${j+1}</kbd>${hic(x.icon)}<span><b>${esc(x.t)}</b><i>${esc(x.sub||"")}</i></span></button>`).join("")}
    <p class="hxmarks"><span><i class="hxck">${hic("check")}</i> checked against the print</span><span><i class="hxdb"></i> still in doubt</span><span><s>173</s> what the first reading had</span></p>
    <button type="button" class="hxlnk" data-hxm="steps">${hic("history")}Every step in order (${HX.steps.length})</button>`;
  const Z=HX.Z,cols=el.columns||[],sel=HX.sel;
  const cell=(r,c)=>{const k=r.id+"|"+c.id,v=String((r.cells||{})[c.id]??""),x=Z.cells.get(k),cls=[];let inner=esc(v);
    if(x){cls.push("s-"+x.kind);if((x.kind==="typed"||x.kind==="fixed"||x.kind==="words")&&x.was!=null)inner=`<s>${esc(x.was)||"&nbsp;"}</s>${esc(v)}`;
      if(x.kind==="moved"&&x.from)inner=`<i class="hxmv" title="${esc(`the first reading had ${v} ${Math.abs(x.from.by)} line${Math.abs(x.from.by)>1?"s":""} ${x.from.by<0?"higher":"lower"}, on ${x.from.label}; press f to see it`)}">${x.from.by<0?"↓":"↑"}</i>${esc(v)}`;
      if(x.checked)inner+=`<i class="hxck" title="checked against the print">${hic("check")}</i>`;if(x.doubt)inner+=`<i class="hxdb" title="in doubt"></i>`}
    if(on)cls.push(mark.has(k)?"hxmk":"dim");if(k===sel)cls.push("hxsel");return`<td class="${cls.join(" ")}" data-k="${esc(k)}">${inner}</td>`};
  const C0=d.querySelector(".hxc");if(HX.scan==null)HX.scan=true;C0.classList.toggle("hxsplit",!!HX.scan);
  if(!C0.querySelector(".hxct")){hxScanHome();C0.innerHTML=`<div class="hxsc"></div><div class="hxct"></div>`}
  const C=C0.querySelector(".hxct"),sy=C.scrollTop,sx=C.scrollLeft;
  const F=el.first&&HX.Z&&HX.Z.first&&el.first.id===HX.Z.first.id?el.first:null;if(!F)HX.showFirst=false;
  const flip=F?`<div class="hxflip" role="group" aria-label="which table"><button type="button" data-hxf="0" class="${HX.showFirst?"":"on"}">Now</button><button type="button" data-hxf="1" class="${HX.showFirst?"on":""}" data-tip="The table as the first reading had it, lines as it read them  <kbd>f</kbd>">As first read</button><span><kbd>f</kbd> switches; the figure picked stays in place</span></div>`:"";
  const keep=HX.flipKeep?(()=>{const t=C.querySelector("td.hxsel");return t?t.getBoundingClientRect().top-C.getBoundingClientRect().top:null})():null;
  C.innerHTML=flip+(HX.showFirst?hxFirstTable(el,F,on,mark,sel):`<table class="hxtab story"><thead>${hxHead(el)}</thead><tbody>${(el.rows||[]).map((r,j)=>`<tr${Z.rows.get(r.id)?` class="r-${Z.rows.get(r.id)}"`:""}><th>${Z.rows.get(r.id)==="added"?`<span data-tip="a line the first reading did not have">+</span>`:j+1}</th>${cols.map(c=>cell(r,c)).join("")}</tr>`).join("")}</tbody></table>`);
  if(!HX.showFirst){const tr=C.querySelector(".hxtab.story tbody tr");if(tr)HX.colW=[...tr.children].map(x=>x.getBoundingClientRect().width)}
  C.scrollTop=sy;C.scrollLeft=sx;
  if(HX.flipKeep){HX.flipKeep=false;HX.scrollSel=false;const t=C.querySelector("td.hxsel");if(t&&keep!=null)C.scrollTop+=t.getBoundingClientRect().top-C.getBoundingClientRect().top-keep}
  if(HX.scrollSel){HX.scrollSel=false;const t=C.querySelector("td.hxsel");if(t){const a=C.getBoundingClientRect(),b=t.getBoundingClientRect();if(b.top<a.top+80||b.bottom>a.bottom-10||b.left<a.left||b.right>a.right)t.scrollIntoView({block:"center",inline:"nearest"})}}
  if(HX.stageDrawn!==HX.stage){HX.stageDrawn=HX.stage;const f=C.querySelector("td.hxmk");if(f)f.scrollIntoView({block:"center",inline:"nearest"})}
  const SC=C0.querySelector(".hxsc");SC.hidden=!HX.scan;if(HX.scan)hxScan(SC,el,on,mark);else hxScanHome();
  d.querySelector(".hxr").innerHTML=on&&on.dropped?`<div class="hxcs"><div class="hxsh"><b>Lines taken out</b></div><p class="hxwho">lines the first reading had that are not in the table now</p><ol class="hxdrop">${on.dropped.map(x=>`<li>${hic("minus")}<div><s>${esc(x.label)}</s>${x.why?`<p class="hxq"><span>why</span>${esc(hxBrief(x.why))}</p>`:""}</div></li>`).join("")}</ol></div>`:sel?hxCellStory(el,sel):`<div class="hxhint">${hic("cell")}<p><b>Pick a figure</b>: click it, or take a kind with <kbd>↑</kbd> <kbd>↓</kbd> and go through its figures with <kbd>←</kbd> <kbd>→</kbd>. You see where it came from: what each reader read, who changed it and why, and the print.</p></div>`;
  d.querySelector(".hxkeys").innerHTML=`<span><kbd>↑</kbd><kbd>↓</kbd> a kind of figure</span><span><kbd>←</kbd><kbd>→</kbd> its figures one by one</span><span><kbd>1</kbd>–<kbd>${Math.max(1,HX.stages.length)}</kbd> a kind directly</span><span><kbd>f</kbd> now / as first read</span><span><kbd>v</kbd> the scan above the table</span><span>drag and wheel on the scan, as beside the table</span><span><kbd>s</kbd> every step in order</span><span><kbd>Esc</kbd> close</span>`;
  if(typeof adoptImgs==="function")adoptImgs(d)}
function hxCellStory(el,k){const [row,col]=k.split("|"),r=(el.rows||[]).find(x=>x.id===row);if(!r)return"";const v=String((r.cells||{})[col]??"");
  const lab=String(r.label||"").replace(/(\s*[—–\-.·…_]\s*){3,}/g," ").trim()||lineWord(row);
  const box=(((S.cells&&S.cells.ref===HX.ref&&S.cells.cells)||[]).find(c=>cellKey(c)===k)||{}).box;
  const pic=box?`<img class="hxpic" alt="the print" src="/img?slug=${encodeURIComponent(HX.slug)}&page=${HX.page}&box=${[Math.max(0,box[0]-10),Math.max(0,box[1]-2),Math.min(1000,box[2]+10),Math.min(1000,box[3]+2)].map(x=>Math.round(x*10)/10).join(",")}&dpi=300">`:`<p class="hxnb">${hic("page")}this figure has no place found on the page</p>`;
  /* what each reading had in this cell */
  const rd=(el.readings||[]).map(x=>{const d=x.distance||{};if(!d.rows_in||!d.rows_in.includes(row)||!(d.cols_in||[]).includes(col))return null;const val=k in (d.differ||{})?d.differ[k]:v;return{x,val}}).filter(Boolean);
  const rw=x=>x.reader==="vlm"?["eye","the vision model"]:x.reader==="import"?["keyboard","an agent typing"]:/ocr|paddle|rapid/.test(x.reader||"")?["scan","the OCR"]:["doc",x.reader||"a reader"];
  const grp=new Map();for(const {x,val} of rd){const g=(x.reader||"")+"\u0000"+String(val).trim();const o=grp.get(g)||{x,val,n:0,base:false};o.n++;o.base=o.base||x.is_base;grp.set(g,o)}
  const rdH=grp.size?`<div class="hxrd">${[...grp.values()].map(({x,val,n,base})=>{const [i,w]=rw(x);const same=String(val).trim()===v.trim();return`<span class="${same?"same":"diff"}${base?" base":""}">${hic(i)}<b>${esc(val||"—")}</b><i>${esc(w)}${n>1?` (${n} times)`:""}</i></span>`}).join("")}</div>`:"";
  /* what happened to it */
  const ev=hxCellEvents(el,k),day=t=>{const x=new Date(String(t||"").replace(" ","T"));return isNaN(x)?"":x.toLocaleDateString(undefined,{day:"numeric",month:"short"})};
  const one=e=>{const h=tlHand(e.by);let what="",icon="note",tone="";
    switch(e.event){case"correct":icon="pencil";tone="fix";what=`<span class="hxv"><s>${esc(e.before||"")||"—"}</s>${hic("fold")}<b>${esc(e.after||"")||"—"}</b></span>`;break;
      case"issue":icon="flag";tone="issue";what=`<b>Doubt</b>`;break;case"resolve":icon="check";tone="resolve";what=`<b>Settled: ${esc(String(e.outcome||"").replace(/_/g," "))}</b>`;break;
      case"decide":icon="clock";tone="decide";what=`<b>Meanwhile ${e.use!=null&&e.use!==""?`use ${esc(e.use)}`:"decided"}</b>`;break;case"checked":icon="target";tone="checked";what=`<b>Checked: ${esc(e.outcome||"as printed")}</b>`;break;
      case"adopt":icon="keyboard";tone="fix";what=`<b>Table typed anew: ${esc(e._was||"—")} → ${esc(v||"—")}</b>`;break;
      case"note":what="<b>Note</b>";break;case"key":icon="sup";what=`<b>Footnote key set apart</b>`;break;default:what=`<b>${esc(e.event)}</b>`}
    const words=[e.seen?`<p class="hxq"><span>printed</span>${esc(hxBrief(e.seen))}</p>`:"",(e.reason||e.decision||e.note||e.text)?`<p class="hxq" data-tip="${esc(esc(e.reason||e.decision||e.note||e.text))}"><span>${e.event==="issue"?"why":"said"}</span>${esc(hxBrief(e.reason||e.decision||e.note||e.text))}</p>`:""].join("");
    return`<li class="h-${tone||"note"}">${hic(icon)}<div><div class="hxeh">${what}<span>${hic(h.icon)}${esc(h.word)} ${esc(day(e.at))}</span></div>${words}</div></li>`};
  const zk=HX.Z&&HX.Z.cells.get(k),A=HX.Z&&HX.Z.adopt;
  if(A&&zk&&["moved","typed","words","absent"].includes(zk.kind))ev.unshift({event:"adopt",at:A.at,by:A.by,reason:A.reason,_was:zk.was});
  const evH=ev.length?`<ol class="hxev">${ev.map(one).join("")}</ol>`:`<p class="hxnb">${hic("check")}nothing happened to this figure after it was read</p>`;
  const zx=HX.Z&&HX.Z.cells.get(k),mvH=zx&&zx.kind==="moved"&&zx.from?`<p class="hxnb">${hic("move-vertical")}the first reading had ${esc(v)} ${["","one","two","three"][Math.abs(zx.from.by)]} line${Math.abs(zx.from.by)>1?"s":""} ${zx.from.by<0?"higher":"lower"}, on ‘${esc(zx.from.label)}’; here it had ${esc(zx.was||"nothing")}</p>`:"";
  return`<div class="hxcs"><div class="hxsh"><b>${esc(v||"—")}</b></div>${mvH}<p class="hxwho"><span>${esc(lab.slice(0,60))}</span> › <span>${esc(hxCol(el,col))}</span></p>${pic}
    <h4>What each reading had</h4>${rdH||`<p class="hxnb">no reading covers this cell</p>`}<h4>What happened to it</h4>${evH}</div>`}
function hxMove(dr,dc){const el=HX.now,rows=el.rows||[],cols=el.columns||[];let [row,col]=(HX.sel||"").split("|");let i=rows.findIndex(r=>r.id===row),j=cols.findIndex(c=>c.id===col);
  if(i<0){i=0;j=Math.min(1,cols.length-1)}else{i=Math.max(0,Math.min(rows.length-1,i+dr));j=Math.max(0,Math.min(cols.length-1,j+dc))}
  HX.sel=rows[i].id+"|"+cols[j].id;HX.scrollSel=true;hxDraw()}
function hxNextMarked(d){const on=HX.stages&&HX.stages.find(x=>x.key===HX.stage);if(!on||!on.cells.length)return;const el=HX.now,order=[];
  for(const r of el.rows||[])for(const c of el.columns||[]){const k=r.id+"|"+c.id;if(on.cells.includes(k))order.push(k)}
  const i=order.indexOf(HX.sel);HX.sel=order[(i+d+order.length)%order.length];HX.scrollSel=true;hxDraw()}
/* a kind of figure taken: its figures marked, the first of them picked and its story shown; taken again, it is let go */
function hxStage(key,keep){if(HX.stage===key&&!keep){HX.stage=null;HX.sel=null;hxDraw();return}
  HX.stage=key;HX.sel=null;HX.stageDrawn=null;hxDraw();hxNextMarked(1)}

/* the scan above the table: the page's own scan view (#view), moved into the History while it is open, so it pans, zooms and draws as it
   does beside the table; on the figure picked it glides to the lines around it and rings it, the kind's figures outlined. Put back on close. */
function hxScan(SC,el,on,mark){
  if(!HX.home){HX.home={parent:view.parentNode,next:view.nextSibling};SC.textContent="";SC.appendChild(view);requestAnimationFrame(()=>{fitPage();hxScanGo(el,on,mark)});return}
  if(view.parentNode!==SC){SC.textContent="";SC.appendChild(view)}
  hxScanGo(el,on,mark)}
function hxScanGo(el,on,mark){const cells=((S.cells&&S.cells.ref===HX.ref&&S.cells.cells)||[]).filter(c=>c.box),bx=new Map(cells.map(c=>[cellKey(c),c.box]));
  let L=$("#hxmarks");if(!L){L=document.createElement("div");L.id="hxmarks";stage.appendChild(L)}
  const Z=HX.Z;L.innerHTML=[...mark].filter(k=>bx.has(k)).map(k=>{const b=bx.get(k),x=Z&&Z.cells.get(k);return`<i class="${x?"s-"+x.kind:""}${k===HX.sel?" sel":""}" style="left:${b[0]/10}%;top:${b[1]/10}%;width:${(b[2]-b[0])/10}%;height:${(b[3]-b[1])/10}%"></i>`}).join("");
  const k=HX.sel||(on&&on.cells.find(c=>bx.has(c)));if(!k)return;const b=bx.get(k);
  if(!b){const r=rowBox&&rowBox(k.split("|")[0]);if(r)showBox(r,.3);return}
  if(HX.sel&&!mark.has(HX.sel))L.insertAdjacentHTML("beforeend",`<i class="sel" style="left:${b[0]/10}%;top:${b[1]/10}%;width:${(b[2]-b[0])/10}%;height:${(b[3]-b[1])/10}%"></i>`);
  /* the lines around it, across the table's width */
  const row=k.split("|")[0],rows=(el.rows||[]).map(r=>r.id),i=rows.indexOf(row),near=new Set(rows.slice(Math.max(0,i-4),i+5));
  const nb=cells.filter(c=>near.has(c.row)).map(c=>c.box);if(!nb.length){showBox(b,.6);return}
  showBox([Math.min(...nb.map(x=>x[0])),Math.min(...nb.map(x=>x[1])),Math.max(...nb.map(x=>x[2])),Math.max(...nb.map(x=>x[3]))],.06)}
function hxScanHome(){const L=$("#hxmarks");if(L)L.remove();if(!HX.home)return;const h=HX.home;HX.home=null;h.parent.insertBefore(view,h.next);requestAnimationFrame(()=>{if(S.pv)fitPage()})}

/* the table as the first reading had it: its own lines and cells, with where each figure of the table now came from marked (a figure
   moved, changed or taken out), and the figure picked shown where the first reading had it */
function hxFirstTable(el,F,on,mark,sel){const Z=HX.Z,rmap=F.rowmap||{},cmap=F.colmap||{},inv=new Map(Object.entries(rmap).map(([a,b])=>[b,a])),cinv=new Map(Object.entries(cmap).map(([a,b])=>[b,a]));
  const tag=new Map();      /* first-reading cell "fr|fc" -> {kind, now: "row|col", sel} */
  for(const [k,x] of Z.cells){if(x.kind==="same")continue;const [r,c]=k.split("|"),fc=cmap[c];if(fc==null)continue;
    let fr=x.kind==="moved"&&x.from?x.from.row:rmap[r];if(!fr)continue;const t=fr+"|"+fc;const o={kind:x.kind,now:k,sel:k===sel,mk:mark.has(k)};
    if(!tag.has(t)||o.sel)tag.set(t,o)}
  const dropped=new Set(F.rows.filter(r=>!inv.has(r.id)).map(r=>r.id));
  const same=F.columns.length===(el.columns||[]).length&&F.columns.every((c,i)=>cinv.get(c.id)===el.columns[i].id);
  const head=same?hxHead(el):`<tr><th>#</th>${F.columns.map(c=>`<th>${esc(cinv.has(c.id)?hxCol(el,cinv.get(c.id)).split(" › ").slice(-2).join(" › "):c.name||c.id)}</th>`).join("")}</tr>`;
  const body=F.rows.map((r,j)=>`<tr${dropped.has(r.id)?' class="r-dropped"':""}><th>${dropped.has(r.id)?`<span data-tip="taken out: the table has no such line now">−</span>`:j+1}</th>${F.columns.map(c=>{const t=tag.get(r.id+"|"+c.id),v=String((r.cells||{})[c.id]??"");
      const cls=[];if(t){cls.push("s-"+t.kind);if(on)cls.push(t.mk?"hxmk":"dim");if(t.sel)cls.push("hxsel")}else if(on)cls.push("dim");
      return`<td class="${cls.join(" ")}"${t?` data-k="${esc(t.now)}"`:""}>${esc(v)}</td>`}).join("")}</tr>`).join("");
  /* the same columns at the same widths as the table now, so switching moves nothing but the figures */
  const W=same&&HX.colW&&HX.colW.length===F.columns.length+1?HX.colW:null;
  const cg=W?`<colgroup>${W.map(w=>`<col style="width:${w}px">`).join("")}</colgroup>`:"";
  return`<table class="hxtab story first"${W?` style="table-layout:fixed;width:${W.reduce((a,b)=>a+b,0)}px"`:""}>${cg}<thead>${head}</thead><tbody>${body}</tbody></table>`}
