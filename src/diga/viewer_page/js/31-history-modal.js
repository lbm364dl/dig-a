/* History, full screen: how a part was made, step by step. Left, the steps in order, grouped by the run that made them. Middle, the
   table as it stood after the step, with what the step did drawn on it: a fixed figure shows its old value struck through above the
   new one, a cell the step looked at (a doubt, a settlement, a check) is ringed with the step's icon, everything else is faded. Right,
   each cell the step touched with its picture from the scan, what it was and became, and the agent's words in short. Keys: ↑ ↓ a step,
   Page Up / Page Down a run, p who gave each figure, Esc closes. */
const HX={};
function hxDlg(){let d=$("#hxM");if(d)return d;d=document.createElement("dialog");d.id="hxM";d.setAttribute("aria-label","History of this part");
  d.innerHTML=`<div class="hxw"><header class="hxh"><span class="hxt"></span><span class="hxsum"></span><span class="hxsp"></span>
    <div class="hxmode" role="group" aria-label="what the table shows"><button type="button" data-hxm="steps" class="on">${ic("history")}What each step did</button><button type="button" data-hxm="paint" data-tip="Paint every figure by who gave it  <kbd>p</kbd>">${ic("region")}Who gave each figure</button><button type="button" data-hxm="page" data-tip="The page, with where the step worked drawn on it  <kbd>g</kbd>">${ic("page")}On the page</button></div>
    <button type="button" class="ic hxx" aria-label="close" data-tip="Close  <kbd>Esc</kbd>">✕</button></header>
    <nav class="hxl" aria-label="steps"></nav><section class="hxc"></section><aside class="hxr"></aside></div>`;
  document.body.appendChild(d);
  d.addEventListener("close",()=>{HX.open=false});
  d.addEventListener("click",e=>{if(e.target===d){d.close();return}
    const x=e.target.closest(".hxx");if(x){d.close();return}
    const s=e.target.closest("[data-hxs]");if(s){hxGo(+s.dataset.hxs);return}
    const m=e.target.closest("[data-hxm]");if(m){HX.mode=m.dataset.hxm;hxDraw();return}
    const c=e.target.closest("[data-hxk]");if(c){hxFlash(c.dataset.hxk);return}});
  d.addEventListener("keydown",e=>{if(e.ctrlKey||e.metaKey||e.altKey)return;const k=e.key;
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
  Object.assign(HX,{ref,slug:S.slug,page:S.page,steps:t.steps,i:t.steps.length-1,now:S.el,cache:new Map(),mode:HX.mode||"steps",open:true});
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
    ${HX.noBox?`<p class="hxnb">${ic("keyboard")}${esc(HX.noBox)}</p>`:R.length?"":`<p class="hxnb">${ic("page")}nothing of this step has a place on the page</p>`}`}
function hxDraw(){const d=$("#hxM");if(!d||!HX.el)return;const st=HX.steps[HX.i],el=HX.el,did=hxDid(st,el,HX.prev),paint=HX.mode==="paint";
  d.querySelectorAll("[data-hxm]").forEach(b=>b.classList.toggle("on",b.dataset.hxm===HX.mode));
  d.querySelector(".hxt").textContent=(el.name||el.title||HX.ref.split("/").pop());
  const bs=el.base||{};d.querySelector(".hxsum").innerHTML=`${ic(bs.reader==="import"?"keyboard":bs.reader==="vlm"?"eye":"scan")}${esc(bs.reader==="import"?"typed from the scan by an agent":bs.reader==="vlm"?"the vision model's reading":"read by "+(bs.reader||"?"))}`;
  /* left: the steps by run */
  const ch=tlChapters(HX.steps),day=t=>{const x=new Date(String(t||"").replace(" ","T"));return isNaN(x)?"":x.toLocaleDateString(undefined,{day:"numeric",month:"short"})+" "+x.toLocaleTimeString([],{hour:"2-digit",minute:"2-digit",hour12:false})};
  const L=d.querySelector(".hxl"),ly=L.scrollTop;
  L.innerHTML=ch.map(c=>{const h=tlHand(c.by);let s=`<div class="hxg"><div class="hxgh" data-tip="${esc(esc(String(c.by||"")))}">${ic(h.icon)}<b>${esc(h.word)}</b>${h.sub?`<span>${esc(h.sub)}</span>`:""}<span class="hxgd">${esc(day(c.at).split(" ")[0]+" "+(day(c.at).split(" ")[1]||""))}</span></div>`;
    for(let j=c.from;j<=c.to;j++){const x=HX.steps[j];s+=`<button type="button" class="hxs k-${TL_KIND[x.kind]||"note"}${j===HX.i?" on":""}" data-hxs="${j}">${ic(TL_ICON(x))}<span>${esc(hxTitle(x))}</span></button>`}
    return s+"</div>"}).join("");
  L.scrollTop=ly;const on=L.querySelector(".hxs.on");if(on){const a=L.getBoundingClientRect(),b=on.getBoundingClientRect();if(b.top<a.top||b.bottom>a.bottom)on.scrollIntoView({block:"center"})}
  /* middle: the table after the step */
  const P=paint?tlPaintOf(el):null,cols=el.columns||[];
  const cell=(r,c)=>{const k=r.id+"|"+c.id,v=String((r.cells||{})[c.id]??""),x=did.get(k)||did.get(r.id+"|"),cls=[];let inner=esc(v);
    if(paint){const p=P.get(k);if(p)cls.push("p-"+p)}
    else if(x){cls.push("hit","h-"+(x.kind||"fix"));if(x.kind==="fix"&&did.get(k))inner=`<s>${esc(x.before??"")||"&nbsp;"}</s>${esc(x.after??v)}`;else if(did.get(k))inner+=`<i class="hxi">${ic((HX_KIND[x.kind]||["note"])[0])}</i>`}
    else if(!HX.whole)cls.push("dim");
    return`<td class="${cls.join(" ")}" data-k="${esc(k)}">${inner}</td>`};
  const rowCls=r=>{const x=did.get(r.id+"|");return x?` class="hitrow h-${x.kind}"`:""};
  const C=d.querySelector(".hxc"),sy=C.scrollTop,sx=C.scrollLeft;
  const note=window.FOLIO_STATIC&&HX.i<HX.steps.length-1?`<p class="hxn">${ic("table")}Online the table is shown as it is now; the step's cells are marked on it.</p>`:HX.whole&&!paint?`<p class="hxn">${ic("table")}The whole table was taken from a new reading here: every figure came in with it.</p>`:"";
  if(HX.mode==="page"){C.innerHTML=`<div class="hxbig">${hxPage(st,el,did,1400)}</div>`;if(typeof adoptImgs==="function")adoptImgs(C)}
  else C.innerHTML=`${note}<table class="hxtab"><thead>${hxHead(el)}</thead><tbody>${(el.rows||[]).map((r,j)=>`<tr${rowCls(r)}><th>${j+1}</th>${cols.map(c=>cell(r,c)).join("")}</tr>`).join("")}</tbody></table>`;
  if(paint){const leg={};for(const [k,v] of P)if(!k.includes("#"))leg[v]=(leg[v]||0)+1;C.insertAdjacentHTML("afterbegin",`<p class="hxleg">${PAINT.filter(([k])=>leg[k]).map(([k,i,w])=>`<span class="p-${k}"><i class="sw"></i>${ic(i)}${esc(w)} <b>${leg[k]}</b></span>`).join("")}</p>`)}
  if(HX.drawnStep!==HX.i){HX.drawnStep=HX.i;const f=C.querySelector("td.hit,tr.hitrow");if(f)f.scrollIntoView({block:"center",inline:"nearest"});else C.scrollTop=0}else{C.scrollTop=sy;C.scrollLeft=sx}
  /* right: who, when, and each touched cell with its picture */
  const h=tlHand(st.by),boxes=new Map(((S.cells&&S.cells.ref===HX.ref&&S.cells.cells)||[]).filter(c=>c.box).map(c=>[cellKey(c),c.box]));
  const rowOf2=id=>(el.rows||[]).find(r=>r.id===id),lab=id=>{const r=rowOf2(id);return r?String(r.label||"").replace(/(\s*[—–\-.·…_]\s*){3,}/g," ").trim().slice(0,46)||lineWord(id):lineWord(id)};
  const pic=k=>{const b=boxes.get(k);if(!b)return"";const pad=[Math.max(0,b[0]-8),Math.max(0,b[1]-1.5),Math.min(1000,b[2]+8),Math.min(1000,b[3]+1.5)];return`<img alt="the print" loading="lazy" src="/img?slug=${encodeURIComponent(HX.slug)}&page=${HX.page}&box=${pad.map(x=>Math.round(x*10)/10).join(",")}&dpi=200">`};
  const items=[...did].filter(([k])=>!k.endsWith("|")||true).slice(0,40).map(([k,x])=>{const [row,col]=k.split("|"),K=HX_KIND[x.kind]||["note",x.kind];
    const val=x.kind==="fix"?`<span class="hxv"><s>${esc(x.before??"")||"—"}</s>${ic("fold")}<b>${esc(x.after??"")||"—"}</b></span>`:x.use!=null&&x.use!==""?`<span class="hxv">use <b>${esc(x.use)}</b></span>`:x.outcome?`<span class="hxo">${ic("check")}${esc(String(x.outcome).replace(/_/g," "))}</span>`:"";
    const words=[x.seen?`<p class="hxq"><span>printed</span>${esc(hxBrief(x.seen))}</p>`:"",x.doubt?`<p class="hxq"><span>doubt</span>${esc(hxBrief(x.doubt))}</p>`:"",x.text?`<p class="hxq" data-tip="${esc(esc(x.text))}"><span>${x.kind==="fix"?"why":"said"}</span>${esc(hxBrief(x.text))}</p>`:""].join("");
    return`<div class="hxitem h-${x.kind||"fix"}" data-hxk="${esc(k)}"><div class="hxih">${ic(K[0])}<b>${esc(lab(row))}</b>${col?`<span data-tip="${esc(esc(hxCol(el,col)))}">${esc(hxCol(el,col))}</span>`:""}</div>${pic(k)}${val}${words}</div>`}).join("");
  d.querySelector(".hxr").innerHTML=`<div class="hxst"><div class="hxsh">${ic(TL_ICON(st))}<b>${esc(hxTitle(st))}</b></div>
    <p class="hxwho">${ic(h.icon)}${esc(h.word)}${h.sub?` <span>${esc(h.sub)}</span>`:""} <span>${esc(day(st.at))}</span> <span class="hxn2">step ${HX.i+1} of ${HX.steps.length}</span></p>
    ${HX.mode==="page"?"":hxPage(st,el,did,520)}
    ${did.size?"":`<p class="hxq solo" data-tip="${esc(esc(st.text))}">${esc(hxBrief(st.text))}</p>`}</div>${items}`;
  if(typeof adoptImgs==="function")adoptImgs(d)}
function hxFlash(k){const td=$("#hxM").querySelector(`td[data-k="${CSS.escape(k)}"]`)||$("#hxM").querySelector(`td[data-k^="${CSS.escape(k.split("|")[0])}|"]`);if(!td)return;td.scrollIntoView({block:"center",inline:"center"});td.classList.remove("flash");void td.offsetWidth;td.classList.add("flash")}
