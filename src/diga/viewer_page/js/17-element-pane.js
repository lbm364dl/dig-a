function renderEl(){
  const el=S.el,box=$("#tabEl");if(!el){box.innerHTML='<div class="pad dim">Nothing selected. Click a box on the scan, or an element above.</div>';return}
  fixSpanDiffs(el);ocrBuild();
  const b=el.base,f=el.first,nd=f?f.diffs.length:0;
  const rdWho=r=>vlmLabel(r.reader)||(/^(import|agent|typed)$/.test(r.reader||"")?"an agent's typing":r.reader==="ocr"||/paddle|rapid/i.test(r.reader||"")?"the OCR":(r.reader||"a reading"));
  const rdWhen=r=>{if(!r.made)return"";const d=new Date(r.made);return isNaN(d)?String(r.made).slice(0,16):d.toLocaleDateString(undefined,{day:"numeric",month:"short"})+(String(r.made).length>10?" "+d.toLocaleTimeString([],{hour:"2-digit",minute:"2-digit",hour12:false}):"")};
  const readingsOpts=el.readings.filter(r=>!r.is_base).map(r=>`<option value="${esc(r.id)}"${r.id===el.first_id?" selected":""} title="${esc(`${r.reader||""} ${r.model||""} ${r.made||""}`)}">${esc(rdWho(r))}${rdWhen(r)?", "+esc(rdWhen(r)):""}${r.id===el.first_id?" (first)":""}${r.retired?" (set aside)":""}</option>`).join("");
  const info=`${el.ref}\nbase: ${b.reader}${b.model?" "+b.model:""}${b.how?" ("+b.how+")":""}, ${b.made}\n${el.box?`${el.box_kind==="own"?"box":el.box_kind==="approx"?"approx box":"column box"} ${el.box.map(Math.round).join(" ")} (${el.box_how})`:"no box recorded for this element"}`;
  const W=(icon,col,tip,txt)=>`<span class="wchip" style="--wc:${col}" data-tip="${esc(tip)}">${ic(icon)}${txt?`<span>${txt}</span>`:""}</span>`;
  const warns=[!el.box?W("region","var(--doubt)","No box recorded for this element."):"",
    el.kind==="text"&&/^(ocr|textlayer)$/.test(b.reader||"")?W("eye","var(--amber)","Not read yet: this is the page as the OCR (or the PDF's text layer) gave it, unchecked. Nobody has read this page; it is here only because the page has nothing else.","machine text, not read"):"",
    S.cells&&S.cells.pinned&&S.cells.outdated&&S.cells.ref===el.ref?W("clock","var(--amber)",`Boxes made ${String(S.cells.made||"").slice(0,10)}, before the latest improvements: some may sit a little off. They are made again when the page is pinned again.`,"old boxes"):"",
    el.kind==="table"&&el.structure&&!el.structure.recorded?W("header","var(--dim)","Printed header not yet recorded: the column names are the reader's, not the page's. The book's agents record the printed head and line roles in a later pass.","header"):"",
    S.cells&&S.cells.ref===el.ref&&!S.cells.pinned&&(el.kind==="table"||el.role==="head"||el.role==="footnote")?W("pin","var(--dim)",`Not yet placed on the scan: its ${el.kind==="table"?"cells have":"lines have"} no boxes yet. They come when the page is pinned.`,"no boxes"):""].join("");
  let head=`<div class="elhead">
   ${S.tl?"":warns}
</div>
   <div id="ocrWrap"></div>
   ${(el.limit_list||[]).length&&!S.tl?el.limit_list.map(l=>`<div class="elwarn lim">${licon("scissors")} <b>Lost from the scan</b> (${esc(l.pages)}${l.column?`, column ${esc(l.column)}`:""}): ${esc(l.what)}. Its cells hold only what is printed, ? for a character lost; nobody is asked to fill them.</div>`).join(""):""}
   ${el.elemdoubts.length&&!S.tl?`<div class="elwarn">${el.elemdoubts.length} doubt${el.elemdoubts.length===1?"":"s"} on the whole element: ${el.elemdoubts.map(i=>esc(i.reason)).join(" | ").slice(0,300)}</div>`:""}`;
  const hasFirst=!!f;
  const cmp=hasFirst?`${nd} cell${nd===1?"":"s"} differ${f.only_first.length?`, ${f.only_first.length} rows only in it`:""}${f.only_settled.length?`, ${f.only_settled.length} rows only in settled`:""}${f.same_layout?"":", laid out differently (columns compared by position)"}${f.aligned==="labels"?", rows paired by printed labels":""}`
      :el.readings.length>1?"the base is the only reading shown":"only one reading: nothing to compare";
  const noFirst=hasFirst?"":` disabled data-tip="Only one reading: nothing to compare"`;
  /* compare: hidden until asked for; then one strip that says in words what is compared, and two ways to see it */
  const fr=hasFirst?el.readings.find(r=>r.id===el.first_id):null;
  const frWho=fr?(vlmLabel(fr.reader)||(/^(import|agent|typed)$/.test(fr.reader||"")?"an agent":fr.reader||"a reader")):"";
  const frWhen=fr&&fr.made?new Date(fr.made).toLocaleDateString(undefined,{day:"numeric",month:"short"}):"";
  const tlOn=!!(S.tl&&S.tl.ref===el.ref);if(S.tl&&!tlOn){S.tl=null;S.elNow=null}
  const cmpOn=!tlOn&&hasFirst&&S.mode!=="settled";
  if(tlOn)head+=tlHtml();
  head+=cmpOn?`<div class="cmpstrip"><p>Compared with ${el.readings.length>2?`<select id="rsel" aria-label="the reading to compare with">${readingsOpts}</select>`:`the first reading, by ${esc(frWho)}${frWhen?` on ${esc(frWhen)}`:""}`}: <b>${nd}</b> cell${nd===1?"":"s"} changed${f.only_first.length?`, ${f.only_first.length} row${f.only_first.length===1?"":"s"} dropped`:""}${f.only_settled.length?`, ${f.only_settled.length} added`:""}.</p>
      <span class="seg" id="modes" role="group" aria-label="how to show it"><button data-m="diff">In the table</button><button data-m="side">Side by side</button><button data-m="first" data-tip="The first reading alone">Before</button></span><button class="ic" id="cmpX" aria-label="stop comparing" data-tip="Stop comparing">✕</button></div>`:"";
  const foot=`<div class="twfoot"><span id="rown"></span>
    ${hasFirst&&!tlOn?`<button id="cmpBtn" class="${cmpOn?"on":""}" aria-pressed="${cmpOn}" data-tip="What changed since the first reading of this table">Compare${cmpOn?"":` <span class="dim">${nd}</span>`}</button>`:""}
    <button id="noteBtn" data-tip="Comment on the picked cell, row, or this element. Or right-click any box on the scan: a cell, a table, a column header, a region, a pink line  <kbd>m</kbd>">Comment</button>
    ${el.kind==="table"&&el.columns.length>1?`<button id="stb" class="${S.struct?"on":""}" aria-pressed="${!!S.struct}" data-tip="Show each row's role (heading, item, total, note) and outline the values printed across columns, and show the column ids under the header. Dashed role: guessed, not recorded">Structure</button>`:""}
    <button id="lg" class="${S.legend?"on":""}" aria-pressed="${S.legend}" data-tip="What the cell colours and marks mean">Legend</button>
    <span class="tzc" role="group" aria-label="table zoom"><button id="tzo" aria-label="smaller" data-tip="Smaller (Ctrl+wheel)">&minus;</button><span id="tzp"></span><button id="tzi" aria-label="larger" data-tip="Larger (Ctrl+wheel)">+</button><button id="tzf" data-tip="Fit the pane  <kbd>t</kbd>">Fit</button></span></div>`;
  if(S.legend)head+=legendHtml();
  const mode=(!hasFirst&&S.mode!=="settled")?"settled":S.mode;
  let body;
  if(el.contents&&el.contents.structured&&mode==="settled")body=contentsHtml(el);
  else if(el.kind==="text"||el.columns.length===1)body=linesHtml(el,mode);else body=tableHtml(el,mode);
  const old=$("#tw"),keep=old&&TZ.key===el.ref+"|"+mode?[old.scrollLeft,old.scrollTop]:null;
  const flow=el.kind==="text"||el.columns.length===1;
  box.innerHTML=head+`<div class="tw" id="tw"><div id="tz" class="${flow?"flow":""}${S.struct?" struct":""}${cmpOn?" cmp":""}">${body}</div></div>`+foot;
  const md=$("#modes");if(md){md.querySelectorAll("button").forEach(x=>x.classList.toggle("on",x.dataset.m===mode));
    md.onclick=e=>{const m=e.target.dataset.m;if(m){S.mode=m;if(m==="side")document.querySelector("main").style.setProperty("--rw","64%");renderEl()}}}
  const cb=$("#cmpBtn");if(cb)cb.onclick=()=>{S.mode=cmpOn?"settled":"diff";renderEl()};
  const cx=$("#cmpX");if(cx)cx.onclick=()=>{S.mode="settled";renderEl()};
  $("#elInfo").innerHTML=`<span class="info" data-tip="${esc(esc(info))}">${ic("note")}</span>`;tabMark();$('[data-t="el"]').dataset.tip=el.kind==="table"?`${el.rows.length} rows, ${el.columns.length} columns`:`${el.rows.length} line${el.rows.length===1?"":"s"}`;
  const rs=$("#rsel");if(rs)rs.onchange=()=>reloadReading(rs.value);
  $("#lg").onclick=()=>{S.legend=!S.legend;renderEl()};
  const stb=$("#stb");if(stb)stb.onclick=()=>{S.struct=!S.struct;renderEl()};
  $("#noteBtn").onclick=()=>noteHere();
  $("#tzo").onclick=()=>tzZoom(1/1.2);$("#tzi").onclick=()=>tzZoom(1.2);$("#tzf").onclick=()=>tzFit();
  tzBind($("#tw"));renderRowNote();bindRows();markNotes();renderMulti();renderOcr();if(tlOn)tlMark();
  docSync({scroll:S._docRef!==el.ref});S._docRef=el.ref;
  if(el.paras&&el.paras.length)requestAnimationFrame(renderCells);   /* the blocks on the scan come with the element */
  /* lines printed inside a table of the page (its column heads typed again here): the table holds them; here they are folded away */
  {const IT=el.in_table||{},ks=Object.keys(IT),tw=$("#tw");if(ks.length&&tw){let n=0;for(const r of ks)tw.querySelectorAll(`[data-row="${CSS.escape(r)}"]`).forEach(x=>{(x.closest("tr")||x.closest(".pb")||x).classList.add("intab");n++});
    if(n&&!tw.querySelector(".pbheld")){const t=IT[ks[0]],d=document.createElement("button");d.className="pbheld cite";d.dataset.tip="These lines are printed inside the table (its column heads). The table holds them as its printed head; they are not shown here a second time. Click to open the table.";
      d.innerHTML=`${licon("table-2")}<span>${ks.length} line${ks.length===1?"":"s"} printed in the table</span>`;d.onclick=ev=>{ev.stopPropagation();selectEl(t,{pan:true,user:true})};tw.appendChild(d)}}}
  {const tw=$("#tw");if(tw)tw.addEventListener("mouseover",e=>{const pb=e.target.closest(".pb[data-blk]");document.querySelectorAll("#cells .pbx.hi").forEach(x=>x.classList.remove("hi"));
    if(pb){const x=document.querySelector(`#cells .pbx[data-blk="${CSS.escape(pb.dataset.blk)}"]`);if(x)x.classList.add("hi")}})}
  if(S.selCell){const t=tdOf(S.selCell);if(t)t.classList.add("selcell");markCross(S.selCell)}
  if(S.focus)requestAnimationFrame(()=>focusRight(false));
  if(keep&&(TZ.user||tlOn)){tzApply();const tw=$("#tw");tw.scrollLeft=keep[0];tw.scrollTop=keep[1]}
  else if(keep){tzFit();const tw=$("#tw");tw.scrollLeft=keep[0];tw.scrollTop=keep[1]}
  else{TZ.key=el.ref+"|"+mode;TZ.user=false;tzFit()}
}
/* ---- the result table's zoom: fit the pane on first view (no scrollbars when the whole table can be read that way;
   otherwise fit the width and scroll down), then the person zooms (Ctrl+wheel, - + buttons) and drags to pan ---- */
const TZ={z:1,user:false,key:null,min:.25,max:3,readable:.6};
function tzApply(){const tz=$("#tz");if(!tz)return;tz.style.zoom=TZ.z;const p=$("#tzp");if(p)p.textContent=Math.round(TZ.z*100)+"%";requestAnimationFrame(headStick)}
/* phones: one line above the table says what the figure in view is (its row, its column path), so the table itself can stay compact.
   It follows the picked figure, else the figure in the middle of the table as it scrolls */
function ctxUpdate(){if(!PHONE.matches)return;const tw=$("#tw");if(!tw)return;let bar=$("#tctx");
  if(!bar||bar.nextElementSibling!==tw){bar?.remove();bar=document.createElement("div");bar.id="tctx";tw.before(bar)}
  let td=S.selCell&&tdOf(S.selCell);const r=tw.getBoundingClientRect();
  const inView=t=>{if(!t)return false;const b=t.getBoundingClientRect();return b.bottom>r.top+30&&b.top<r.bottom&&b.right>r.left&&b.left<r.right};
  if(!inView(td)){const l=tw.querySelector("tbody td.l"),lx=l?l.getBoundingClientRect().right:r.left;
    const x=lx+(r.right-lx)/2,y=r.top+(r.bottom-r.top)/2;td=document.elementsFromPoint(x,y).map(e=>e.closest&&e.closest("td[data-cell]")).find(Boolean)||null}
  if(!td){bar.innerHTML="";return}const [row,col]=td.dataset.cell.split("|");
  const rl=(cellLabel(row)||"").replace(/(\s*[.·…_]\s*){3,}/g," ").trim(),ch=colHead(col)||"";
  bar.innerHTML=`<span class="v">${esc(td.textContent.trim()||"—")}</span><span class="w"><b>${esc(rl)}</b><i>${esc(ch)}</i></span>`;
  document.querySelectorAll("#tw .ctxr,#tw .ctxc").forEach(x=>x.classList.remove("ctxr","ctxc"));
  tw.querySelectorAll(`tr[data-row="${CSS.escape(row)}"] td.l, td.l[data-row="${CSS.escape(row)}"]`).forEach(x=>x.classList.add("ctxr"))}
document.addEventListener("scroll",e=>{if(e.target&&e.target.id==="tw"&&PHONE.matches){cancelAnimationFrame(ctxUpdate.t);ctxUpdate.t=requestAnimationFrame(ctxUpdate)}},true);
function headStick(){ctxUpdate();const tw0=$("#tw");if(tw0){const l=tw0.querySelector("tbody td.l");if(l){const x=l.offsetLeft;tw0.querySelectorAll("thead th").forEach(th=>th.classList.toggle("lc",th.offsetLeft===x))}}const tw=$("#tw");if(!tw)return;let y=0;[...tw.querySelectorAll("thead tr")].forEach((tr,i)=>{if(i)tw.style.setProperty("--h"+i,y+"px");y+=tr.offsetHeight});tw.style.setProperty("--thh",y+"px")}
function tzFit(){requestAnimationFrame(headStick);const tw=$("#tw"),tz=$("#tz");if(!tw||!tz||!tw.clientWidth)return;
  const ov=tw.style.overflow;tw.style.overflow="hidden";tz.style.zoom=1;tz.style.minWidth="0";
  const cs=getComputedStyle(tw),aw=tw.clientWidth-parseFloat(cs.paddingLeft)-parseFloat(cs.paddingRight),ah=tw.clientHeight-parseFloat(cs.paddingTop)-parseFloat(cs.paddingBottom);
  const W=tz.scrollWidth,H=tz.scrollHeight;tw.style.overflow=ov;tz.style.minWidth="";
  /* first view: the whole table if it reads; else the full width if that reads; else a reading size, scrolled both ways
     (the label column stays pinned on the left), starting at the picked figure if there is one */
  const READ=.9;let z=Math.min(1,aw/W,ah/H);const whole=z>=READ;let fitW=false;
  if(!whole){z=Math.min(1,(aw-10)/W);fitW=z>=READ;if(!fitW)z=READ}
  TZ.z=Math.max(TZ.min,z);TZ.user=false;tzApply();
  if(!whole&&!fitW){tw.scrollLeft=0;tw.scrollTop=0;const t=S.selCell&&tdOf(S.selCell);if(t)t.scrollIntoView({block:"center",inline:"center"});return}
  /* text does not shrink exactly with the zoom (hinting, many header lines): measure again and take off what still sticks out */
  for(let i=0;i<3&&TZ.z>TZ.min;i++){const over=tw.scrollWidth-tw.clientWidth;if(over<=0)break;const w=tz.getBoundingClientRect().width;TZ.z=Math.max(TZ.min,TZ.z*(w-over-2)/w);tzApply()}
  for(let i=0;whole&&i<3&&TZ.z>TZ.min;i++){const over=tw.scrollHeight-tw.clientHeight;if(over<=0)break;const h=tz.getBoundingClientRect().height;TZ.z=Math.max(TZ.min,TZ.z*(h-over-2)/h);tzApply()}
  tw.scrollLeft=0;tw.scrollTop=0}
function tzZoom(f,cx,cy){const tw=$("#tw");if(!tw)return;if(cx==null){cx=tw.clientWidth/2;cy=tw.clientHeight/2}
  const z0=TZ.z,z=Math.max(TZ.min,Math.min(TZ.max,z0*f)),k=z/z0;const sx=(tw.scrollLeft+cx)*k-cx,sy=(tw.scrollTop+cy)*k-cy;
  TZ.z=z;TZ.user=true;tzApply();tw.scrollLeft=sx;tw.scrollTop=sy}
function tzBind(tw){
  tw.addEventListener("wheel",e=>{if(!(e.ctrlKey||e.metaKey))return;e.preventDefault();const r=tw.getBoundingClientRect();tzZoom(Math.exp(-e.deltaY*0.0022),e.clientX-r.left,e.clientY-r.top)},{passive:false});
  let p=null;   /* drag to pan: starts after 4 px, so a click still picks a cell; ends the moment the button is up */
  const end=()=>{if(!p)return;if(p.on){tw.classList.remove("panning");tw._swallow=true;setTimeout(()=>{tw._swallow=false},0)}try{tw.releasePointerCapture(p.id)}catch(_){}p=null};
  tw.addEventListener("pointerdown",e=>{if(e.pointerType==="touch")return;if(e.button!==0||e.target.closest("button,select,input,a"))return;p={id:e.pointerId,x:e.clientX,y:e.clientY,sl:tw.scrollLeft,st:tw.scrollTop,on:false}});
  tw.addEventListener("pointermove",e=>{if(!p||e.pointerId!==p.id)return;if(e.buttons===0){end();return}const dx=e.clientX-p.x,dy=e.clientY-p.y;
    if(!p.on&&Math.abs(dx)+Math.abs(dy)>4){p.on=true;tw.classList.add("panning");try{tw.setPointerCapture(p.id)}catch(_){}getSelection().removeAllRanges()}
    if(p.on){tw.scrollLeft=p.sl-dx;tw.scrollTop=p.st-dy;e.preventDefault()}});
  for(const ev of ["pointerup","pointercancel","lostpointercapture"])tw.addEventListener(ev,end);
  tw.addEventListener("click",e=>{if(tw._swallow){e.stopPropagation();e.preventDefault();tw._swallow=false}},true);
  /* two fingers: pinch to make the table larger or smaller, about the point between them */
  let pin=null;const mid=t=>[(t[0].clientX+t[1].clientX)/2,(t[0].clientY+t[1].clientY)/2],dist=t=>Math.hypot(t[0].clientX-t[1].clientX,t[0].clientY-t[1].clientY);
  tw.addEventListener("touchstart",e=>{if(e.touches.length===2){pin={d:dist(e.touches),z:TZ.z}}},{passive:true});
  tw.addEventListener("touchmove",e=>{if(!pin||e.touches.length!==2)return;e.preventDefault();const r=tw.getBoundingClientRect(),[mx,my]=mid(e.touches);
    tzZoom(pin.z*dist(e.touches)/pin.d/TZ.z,mx-r.left,my-r.top)},{passive:false});
  tw.addEventListener("touchend",e=>{if(e.touches.length<2)pin=null},{passive:true});
  tw.addEventListener("contextmenu",e=>{const t=e.target.closest("td[data-cell],[data-row]");if(!t)return;e.preventDefault();pick(t);noteHere()});
}
new ResizeObserver(()=>{if(!TZ.user&&S.tab==="el")tzFit()}).observe($("#tabEl"));
