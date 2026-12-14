/* ---------------- ONE FOCUS: the thing a Review item, a comment's Show, a deep link, a picked cell or line, a cited footnote, the
   OCR stepper or a map selection points at. f = {id, label (what it is, said in the table's label), icon, boxes (permille, on the scan),
   cells (keys in the table), rows (row ids), ref (the element they belong to), els() (other things on the right: a comment card,
   a map row), none (said when nothing on the right corresponds), tag:false (no label: the figure's card says it)}.
   Left: the scan dimmed around it, a ring outside the ink, a pulse on arrival. Right: outlined and tinted, flashed, labelled.
   A dashed leader joins the two. It stays until Esc or a click elsewhere; hovering either side lights the other. ---------------- */
S.focus=null;S.focusAt=0;
const uniBox=bs=>[Math.min(...bs.map(b=>b[0])),Math.min(...bs.map(b=>b[1])),Math.max(...bs.map(b=>b[2])),Math.max(...bs.map(b=>b[3]))];
/* the focused thing's printed lines, when it has several (a paragraph, one wrapping round a figure): the focus follows them */
function focusLines(f){if(!S.cells||!S.cells.cells||f.ref&&f.ref!==S.ref)return null;
  const ks=f.cells||[],rs=f.rows||[];let c=null;
  if(ks.length===1)c=S.cells.cells.find(x=>cellKey(x)===ks[0]);else if(!ks.length&&rs.length===1)c=S.cells.cells.find(x=>x.row===rs[0]&&x.boxes);
  return c&&Array.isArray(c.boxes)&&c.boxes.length>1?c.boxes.slice().sort((a,b)=>a[1]-b[1]):null}
/* an outline round lines one under the other: right edges top to bottom, left edges back up, each line from midway to its neighbours */
function stairPts(ls,m=0){const t=ls.map((b,i)=>i?(ls[i-1][3]+b[1])/2:b[1]-m),bt=ls.map((b,i)=>i<ls.length-1?(b[3]+ls[i+1][1])/2:b[3]+m),pts=[];
  ls.forEach((b,i)=>pts.push([b[2]+m,t[i]],[b[2]+m,bt[i]]));for(let i=ls.length-1;i>=0;i--)pts.push([ls[i][0]-m,bt[i]],[ls[i][0]-m,t[i]]);return pts}
function focusPoly(f){if(!S.cells||!S.cells.cells||f.ref&&f.ref!==S.ref)return null;
  const ks=f.cells||[];if(ks.length!==1)return null;
  const c=S.cells.cells.find(x=>cellKey(x)===ks[0]);
  return c&&Array.isArray(c.poly)&&c.poly.length>=3?c.poly:null}
function focusSet(f,o={}){const fresh=!S.focus||S.focus.id!==f.id;
  f.boxes=(f.boxes||[]).filter(b=>b&&b.length===4);f.lines=f.lines||focusLines(f);f.poly=f.poly||focusPoly(f);S.focus=f;if(fresh)S.focusAt=performance.now();
  if(o.pan&&f.boxes.length){const u=uniBox(f.boxes);if(o.pan==="figure")focusFigure(u);else showSpot(u)}
  focusRight(fresh&&o.scroll!==false);requestAnimationFrame(focusDraw)}
function focusClear(){const f=S.focus;if(!f)return false;S.focus=null;
  if(f.note&&S.noteHi===f.note){S.noteHi=null;renderNotes()}
  focusRight(false);focusDraw();return true}
/* the cell boxes of a row (a row with no cell boxes: where the reading placed it) */
function rowBox(row){const cs=S.cells&&S.cells.cells?S.cells.cells.filter(c=>c.box&&c.row===row):[];if(cs.length)return uniBox(cs.map(c=>c.box));
  const p=S.rows&&S.rows.rows&&S.rows.rows[row];return p&&p.box||null}
function cellBoxOf(key){const c=S.cells&&S.cells.cells&&S.cells.cells.find(x=>cellKey(x)===key);return c&&(c.box||c.slot)||null}
/* What a focus on the scan is on the right: whatever shows it there. A cell or a row of the open table in that table (wherever the
   table is drawn: in the document, or alone); a row or a block of a text, a table, a group in the document. One rule for every focus. */
function focusTargets(){const f=S.focus;if(!f)return{cells:[],rows:[],els:[]};const tw=$("#tw"),doc=$("#doc"),docOn=doc&&!doc.hidden,
    mine=tw&&tw.offsetParent!==null&&(!f.ref||f.ref===S.ref);
  /* a cell of a text (one line, one cell) is its line */
  const cells=mine?(f.cells||[]).map(k=>tdOf(k)||tw.querySelector(`.ln[data-row="${CSS.escape(k.split("|")[0])}"]`)).filter(Boolean):[];
  const rows=mine?(f.rows||[]).flatMap(r=>[...tw.querySelectorAll(`tr[data-row="${CSS.escape(r)}"],.ln[data-row="${CSS.escape(r)}"]`)]):[];
  const els=f.els?f.els().filter(Boolean):[];
  if(docOn&&f.ref){const rs=new Set([...(f.rows||[]),...(f.cells||[]).map(k=>k.split("|")[0])]);
    for(const r of rs){const s0=doc.querySelector(`.ds[data-ref="${CSS.escape(f.ref)}"][data-row="${CSS.escape(r)}"],.ds[data-ref="${CSS.escape(f.ref)}"][data-rows~="${CSS.escape(r)}"]`);if(s0&&!els.includes(s0))els.push(s0)}
    if(!cells.length&&!rows.length&&!els.length&&!f.node){const s1=doc.querySelector(`.ds[data-ref="${CSS.escape(f.ref)}"]`);if(s1)els.push(s1)}}   /* at least the part it is in */
  return{cells,rows,els}}
function focusRight(fresh){document.querySelectorAll(".fx,.fxr").forEach(x=>x.classList.remove("fx","fxr","fxin","hov"));
  const T=focusTargets(),all=[...T.cells,...T.els];
  for(const t of all)t.classList.add("fx");for(const t of T.rows)t.classList.add("fxr");
  if(fresh){for(const t of [...all,...T.rows]){t.classList.remove("fxin");void t.offsetWidth;t.classList.add("fxin")}
    /* the right goes to it: the whole of it in view, in the middle; what is taller than the pane, from its top */
    const first=all[0]||T.rows[0];if(first){const host=first.closest("#doc")||first.closest(".scroll")||first.closest("#tabEl");
      if(host){const r=first.getBoundingClientRect(),h=host.getBoundingClientRect(),room=h.height-r.height;
        host.scrollTo({top:host.scrollTop+r.top-h.top-(room>40?room/2:18),behavior:"smooth"});
        const inner=first.closest(".tw,#tw");if(inner&&inner!==host&&inner.scrollWidth>inner.clientWidth)first.scrollIntoView({block:"nearest",inline:"center"})}
      else first.scrollIntoView({block:"center",inline:"center"})}}
  requestAnimationFrame(focusDraw)}
/* screen-space drawing, redrawn on every pan, zoom and scroll; the animations keep their clock (a negative delay) across redraws */
function focusDraw(){const Lk=$("#xpLink");if(!Lk)return;let ln=$("#fxLine"),tag=$("#fxTag");
  if(!ln){ln=document.createElementNS("http://www.w3.org/2000/svg","svg");ln.id="fxLine";ln.setAttribute("aria-hidden","true");document.body.appendChild(ln)}
  if(!tag){tag=document.createElement("div");tag.id="fxTag";tag.hidden=true;tag.setAttribute("role","status");document.body.appendChild(tag);
    tag.onclick=ev=>{const f=S.focus;if(!f)return;const fb=ev.target.closest("[data-fc]");if(fb){ev.stopPropagation();if(fb.dataset.fc==="ok")lineSettle();else if(fb.dataset.fc==="held"||fb.dataset.fc==="not_table")lineAnswer(fb.dataset.fc);else if(f.card&&f.card.note)openNote(f.card.note);return}if(f.onTag){f.onTag();return}const T=focusTargets(),t=[...T.cells,...T.els,...T.rows][0];
      if(t)t.scrollIntoView({block:"center",inline:"center",behavior:"smooth"});if(f.boxes.length)showSpot(uniBox(f.boxes))};
    tag.onmouseenter=()=>fxHover(true);tag.onmouseleave=()=>fxHover(false);
    cardDrag(tag,".fh",()=>S.focus&&S.fxDrag&&S.fxDrag.id===S.focus.id?S.fxDrag:null,o=>{S.fxDrag=o&&S.focus&&{id:S.focus.id,...o}},()=>focusDraw(),()=>tag.classList.contains("card"))}
  const f=S.focus;if(!f||!S.pv){Lk.innerHTML="";ln.innerHTML="";tag.hidden=true;return}
  const V=view.getBoundingClientRect(),R=stage.getBoundingClientRect(),k=R.width/1000,kh=R.height/1000,age=performance.now()-S.focusAt;
  const vis=!$("#view").hidden&&V.width>0&&f.boxes.length&&(!f.page||f.page===S.page);
  let h="",rings=[];
  if(vis&&f.lines){   /* several printed lines: one outline that follows them (a notch where the text wraps round a figure) */
    const toS=([x,y])=>[R.left+x*k-V.left,R.top+y*kh-V.top],lh=Math.min(...f.lines.map(b=>(b[3]-b[1])*kh)),m=Math.max(4,Math.min(10,lh*.3))/kh;
    const pts=stairPts(f.lines,m).map(toS),d="M"+pts.map(p=>p[0].toFixed(1)+" "+p[1].toFixed(1)).join("L")+"Z",fr=age<2600,pl=age<1800;
    const U=uniBox(f.lines),u0=toS([U[0],U[1]]),u1=toS([U[2],U[3]]);rings.push([u0[0],u0[1],u1[0]-u0[0],u1[1]-u0[1]]);
    h+=`<path class="fxdim${fr?" fresh":""}" style="animation-delay:-${Math.round(age)}ms" fill-rule="evenodd" d="M-10 -10H${V.width+10}V${V.height+10}H-10Z${d}"/>`
      +`<path class="fxwash" d="${d}"/><path class="fxhalo" d="${d}"/><path class="fxring${pl?" pulse":""}" style="animation-delay:-${Math.round(age)}ms" d="${d}"/>`}
  else if(vis&&Array.isArray(f.poly)&&f.poly.length>=3){   /* tilted or curved cell polygon: spotlight and ring follow its true vertices */
    const toS=([x,y])=>[R.left+x*k-V.left,R.top+y*kh-V.top];
    const pts0=f.poly.map(toS);
    const cx=pts0.reduce((a,p)=>a+p[0],0)/pts0.length,cy=pts0.reduce((a,p)=>a+p[1],0)/pts0.length;
    const xs=pts0.map(p=>p[0]),ys=pts0.map(p=>p[1]),ht=Math.max(...ys)-Math.min(...ys),m=Math.max(4,Math.min(11,ht*.28));
    const pts=pts0.map(([px,py])=>{const dx=px-cx,dy=py-cy,l=Math.hypot(dx,dy)||1;return[px+dx/l*m,py+dy/l*m]});
    const d="M"+pts.map(p=>p[0].toFixed(1)+" "+p[1].toFixed(1)).join("L")+"Z",fr=age<2600,pl=age<1800;
    rings.push([Math.min(...xs)-m,Math.min(...ys)-m,Math.max(...xs)-Math.min(...xs)+2*m,ht+2*m]);
    h+=`<path class="fxdim${fr?" fresh":""}" style="animation-delay:-${Math.round(age)}ms" fill-rule="evenodd" d="M-10 -10H${V.width+10}V${V.height+10}H-10Z${d}"/>`
      +`<path class="fxwash" d="${d}"/><path class="fxhalo" d="${d}"/><path class="fxring${pl?" pulse":""}" style="animation-delay:-${Math.round(age)}ms" d="${d}"/>`}
  else if(vis){for(const b of f.boxes){const x0=R.left+b[0]*k-V.left,y0=R.top+b[1]*kh-V.top,w=(b[2]-b[0])*k,ht=(b[3]-b[1])*kh,m=Math.max(5,Math.min(14,ht*.3));
      rings.push([x0-m,y0-m,w+2*m,ht+2*m])}
    const holes=rings.map(([x,y,w,ht])=>`M${x} ${y}h${w}v${ht}h${-w}Z`).join(""),fr=age<2600;
    h+=`<path class="fxdim${fr?" fresh":""}" style="animation-delay:-${Math.round(age)}ms" fill-rule="evenodd" d="M-10 -10H${V.width+10}V${V.height+10}H-10Z${holes}"/>`;
    const pl=age<1800;
    for(const [x,y,w,ht] of rings)h+=`<rect class="fxwash" x="${x}" y="${y}" width="${w}" height="${ht}" rx="4"/><rect class="fxhalo" x="${x}" y="${y}" width="${w}" height="${ht}" rx="4"/><rect class="fxring${pl?" pulse":""}" style="animation-delay:-${Math.round(age)}ms" x="${x}" y="${y}" width="${w}" height="${ht}" rx="4"/>`}
  Lk.innerHTML=h;
  /* the right side's first target in view, its pane's box */
  const T=focusTargets(),list=[...T.cells,...T.els,...T.rows];
  const pane=$("#right").getBoundingClientRect(),inPane=r=>r.width>0&&r.bottom>pane.top+30&&r.top<pane.bottom-8&&r.right>pane.left&&r.left<pane.right;
  const box0=["#tw","#tabCm","#tabMap","#tabPg"].map(q=>$(q)).find(x=>x&&x.getClientRects().length&&x.getBoundingClientRect().height>0);
  const scr=box0?box0.getBoundingClientRect():pane;
  const within=r=>r.width>0&&r.bottom>scr.top+4&&r.top<scr.bottom-4&&r.right>scr.left+4&&r.left<scr.right-4&&inPane(r);
  const tg=list.find(t=>within(t.getBoundingClientRect()));const tr=tg&&tg.getBoundingClientRect();
  /* the leader: from the table's target to the nearest ring, when both are in view */
  ln.innerHTML="";
  if(tr&&rings.length&&!PHONE.matches){const cx=tr.left,cy=(tr.top+tr.bottom)/2;
    const rs=rings.map(([x,y,w,ht])=>[x+V.left,y+V.top,w,ht]).filter(([x,y,w,ht])=>x+w>V.left&&x<V.right&&y+ht>V.top&&y<V.bottom);
    /* to the figure's own ring when the target is a cell that has one, else to the nearest */
    const own=tg.dataset&&tg.dataset.cell&&cellBoxOf(tg.dataset.cell),ob=own&&[R.left+own[0]*k,R.top+own[1]*kh,R.left+own[2]*k,R.top+own[3]*kh];
    const mine=ob&&rs.find(([x,y,w,ht])=>x<=ob[0]&&y<=ob[1]&&x+w>=ob[2]&&y+ht>=ob[3]);
    const r=mine||rs.sort((a,b)=>Math.hypot(a[0]+a[2]-cx,a[1]+a[3]/2-cy)-Math.hypot(b[0]+b[2]-cx,b[1]+b[3]/2-cy))[0];
    if(r&&r[0]+r[2]<cx){const ex=r[0]+r[2],ey=Math.max(r[1],Math.min(r[1]+r[3],cy));
      ln.innerHTML=`<line class="halo" x1="${ex}" y1="${ey}" x2="${cx}" y2="${cy}"/><line class="ld" x1="${ex}" y1="${ey}" x2="${cx}" y2="${cy}"/><circle cx="${cx}" cy="${cy}" r="3"/>`}}
  /* the label: above its target in the table; at the pane's edge (with an arrow) when the target is scrolled away; at the pane's top
     when nothing on the right corresponds, saying so */
  if((typeof f.tag==="function"?!f.tag():f.tag===false)||(!f.label&&!f.none)){tag.hidden=true;return}
  const none=!list.length;let arrow="";
  if(!tg&&list.length){const r0=list[0].getBoundingClientRect();arrow=r0.top>=scr.bottom-4?"↓ ":r0.bottom<=scr.top+4?"↑ ":""}
  tag.className=(none?"none":"")+(f.card?" card":"");
  const hd=`${f.icon?licon(f.icon):""}<span>${arrow}${esc(f.label||"")}${none&&f.none?` <i>${esc(f.none)}</i>`:f.more?` <i>${esc(f.more)}</i>`:""}</span>`;
  tag.innerHTML=(f.card?`<div class="fh" data-tip="Drag to move it · double click to put it back">${hd}<span class="grip">${licon("grip-vertical")}</span></div>`:hd)+
    (f.card?`<div class="fc">${f.long&&!(f.card.cms||[]).some(x=>`“${x.what}”`===f.long)?`<p>${esc(f.long)}</p>`:""}${f.card.waits?`<p class="by">${esc(f.card.waits)}</p>`:f.card.by?`<p class="by">raised by ${esc(f.card.by)}</p>`:""}${f.card.meanwhile?`<p class="by">${esc(f.card.meanwhile)}</p>`:""}${(f.card.pns||[]).map(pnBlock).join("")}${(f.card.cms||[]).map(cmBlock).join("")}<p class="ac">${f.card.line?`<button type="button" data-fc="held" data-tip="The table already holds what this line prints (the box runs over cells that hold it): it leaves the list  <kbd>1</kbd>">Held already <kbd>1</kbd></button><button type="button" data-fc="not_table" data-tip="This line is not part of a table (a heading, a note, a page number): it leaves the list  <kbd>2</kbd>">Not a table line <kbd>2</kbd></button>`:""}${f.card.issue?`<button type="button" data-fc="ok" data-tip="You looked at the print and the line stands as it is: the doubt is settled  <kbd>1</kbd>">Right as printed <kbd>1</kbd></button>`:""}<button type="button" data-fc="note" data-tip="Comment on this doubt: it is handed to an agent and waits for the answer  <kbd>m</kbd>">Comment <kbd>m</kbd></button></p></div>`:"");
  tag.dataset.tip=esc([f.label,f.none&&none?f.none:f.more,f.long].filter(Boolean).join("\n"))+"\n<span class=why>Esc or a click elsewhere: done</span>";
  tag.hidden=false;const W=tag.offsetWidth,H=tag.offsetHeight;
  /* a doubt's card stands over the scan at its place, as a figure's card does: under the line (over it when there is no room),
     clear of the strip at the foot and of the panels at the top */
  if(f.card&&vis){const ub=uniBox(f.boxes),x0=R.left+ub[0]*k,y0=R.top+ub[1]*kh,y1=R.top+ub[3]*kh,gap=14,pad=10;
    const tray=document.querySelector("#right.ondoc #tabPg .pgv>.s-att"),trT=tray&&tray.offsetHeight?tray.getBoundingClientRect().top:0,bot=(trT>V.top+260?trT-4:V.bottom)-pad;
    const cx=Math.max(V.left+pad,Math.min(V.right-pad-W,Math.max(x0,V.left+pad)));
    const top=[$("#crumb"),$("#zo")&&$("#zo").parentElement].filter(o=>o&&o.offsetHeight).map(o=>o.getBoundingClientRect()).filter(o=>o.right>cx-4&&o.left<cx+W+4).reduce((t,o)=>Math.max(t,o.bottom+6),V.top+pad);
    const cy=y1+gap+H<=bot?y1+gap:y0-gap-H>=top?y0-gap-H:Math.max(top,bot-H);
    const dg=S.fxDrag&&S.fxDrag.id===f.id?S.fxDrag:(S.fxDrag=null),px=dg?Math.max(V.left+pad-W+60,Math.min(innerWidth-60,cx+dg.dx)):cx,py=dg?Math.max(V.top+pad,Math.min(innerHeight-40,cy+dg.dy)):cy;
    tag.classList.toggle("moved",!!dg);Object.assign(tag.style,{left:Math.round(px)+"px",top:Math.round(py)+"px"});return}
  tag.classList.remove("moved");
  let x,y;if(tg){x=tr.left;y=tr.top-H-4;if(y<scr.top+2)y=tr.bottom+4}
  else{x=scr.left+10;y=arrow==="↓ "?scr.bottom-H-8:scr.top+8}
  x=Math.max(pane.left+6,Math.min(pane.right-W-8,x));
  Object.assign(tag.style,{left:x+"px",top:y+"px"})}
/* hovering one side lights the other */
function fxHover(on){$("#xpLink").classList.toggle("hov",!!on);const T=focusTargets();for(const t of [...T.cells,...T.els,...T.rows])t.classList.toggle("hov",!!on);const g=$("#fxTag");if(g)g.classList.toggle("hov",!!on)}
document.addEventListener("mouseover",e=>{if(!S.focus)return;const t=e.target.closest&&e.target.closest(".fx,.fxr");if(t)fxHover(true);else if(e.target.closest&&e.target.closest("#right"))fxHover(false)});
view.addEventListener("mousemove",e=>{if(!S.focus||!S.focus.boxes.length)return;const [x,y]=toPermille(e),p=6;
  fxHover(S.focus.boxes.some(b=>x>=b[0]-p&&x<=b[2]+p&&y>=b[1]-p&&y<=b[3]+p))});
view.addEventListener("mouseleave",()=>{if(S.focus)fxHover(false)});
document.addEventListener("scroll",()=>{if(S.focus){cancelAnimationFrame(focusDraw.t);focusDraw.t=requestAnimationFrame(focusDraw)}},true);
addEventListener("resize",()=>{if(S.focus)requestAnimationFrame(focusDraw)});
/* the focus for a cell, a row, or a printed line no cell holds; a cell printed once for several lines is shown with every line it holds */
function heldRows(key){const [row,col]=key.split("|"),x=((S.el&&S.el.ref===S.ref&&S.el.structure&&S.el.structure.spans)||[]).find(s=>(s.cols||[]).length===1&&s.cols[0]===col&&(s.rows||[]).length>1&&s.rows[0]===row);return x?(x.applies||x.rows):[]}
function cellFocus(key,o={}){const [row,col]=key.split("|"),b=cellBoxOf(key),held=heldRows(key),hb=held.map(rowBox).filter(Boolean);
  return{id:o.id||"cell:"+S.ref+"/"+key,ref:S.ref,page:S.page,cells:[key],rows:o.rows||held,boxes:hb.length?[b,...hb]:b?[b]:(rowBox(row)?[rowBox(row)]:[]),...o}}
function rowFocus(row,o={}){const b=rowBox(row);return{id:o.id||"row:"+S.ref+"/"+row,ref:S.ref,page:S.page,rows:[row],cells:[],boxes:b?[b]:[],...o}}
const rowName=r=>{const l=rowLabelOf(S.ref,r);return l?`‘${String(l).replace(/(\s*[—–\-.·…_]\s*){3,}/g," ").trim().slice(0,28)}’`:lineWord(r)};
/* a printed line no cell holds: its boxes on the scan; on the right the cell that prints its words, else the cells straight above or
   below it in the rows beside it, else those rows, saying no cell holds it (viewer.line_place) */
function lineFocus(u,o={}){const pl=u.place||{rows:u.after?[u.after]:[],between:u.after?[u.after]:[],cells:[],how:null};
  const bt=(pl.between||[]).map(rowName),at=bt.length>1?`between ${bt[0]} and ${bt[1]}`:bt.length?`below ${bt[0]}`:"above the first line";
  const how=pl.how==="text"?`its figures are in the cell of ${rowName(pl.rows[0])}`:pl.how==="position"?`no cell holds it; it is printed ${at}, under these cells`:`no cell holds it; it is printed ${at}`;
  return{id:o.id||"line:"+S.ref+"/"+(u.key||u.y),ref:S.ref,page:S.page,icon:"text-select",boxes:u.boxes&&u.boxes.length?[uniBox(u.boxes)]:u.box?[u.box]:[],
    cells:pl.cells||[],rows:pl.how==="text"?pl.rows:(pl.cells||[]).length?[]:pl.rows||[],
    label:`printed, not held: ${String(u.text||"").slice(0,48)}`,more:pl.how==="text"?"":"",long:how,
    none:`nothing in this table corresponds (${at})`,...o}}
