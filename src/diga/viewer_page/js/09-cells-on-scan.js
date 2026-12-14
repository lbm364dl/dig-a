function renderCells(){requestAnimationFrame(crossPreview);   /* the figure's ring and card follow the pick: gone when nothing is picked */

  const lay=$("#cells");lay.innerHTML="";const C=S.cells;lay.classList.toggle("ocronly",!!S.ocrOnly);
  $("#cellsBtn").classList.toggle("on",S.showCells);$("#cellsBtn").classList.toggle("stale",!!(C&&C.pinned&&C.stale));
  if(!S.showCells||!C||!C.pinned){return}
  if((S.pv&&S.pv.tree||[]).length&&!treeAt(S.ref))return;   /* cells are what is inside a part: shown when that part is the level entered */
  {const e=S.pv&&S.pv.elements.find(x=>x.ref===S.ref);if(e&&e.item&&!itemChain().includes(e.item.id))return}   /* R61: a part's boxes only inside its picked item */
  const only=itemRows(S.ref);   /* an open block of rows (a good in its table): its rows' cells */
  const pos=(d,b)=>Object.assign(d.style,{left:b[0]/10+"%",top:b[1]/10+"%",width:(b[2]-b[0])/10+"%",height:(b[3]-b[1])/10+"%"});
  const small=b=>{const cx=(b[0]+b[2])/2,cy=(b[1]+b[3])/2;return[cx-1.6,cy-.35,cx+1.6,cy+.35]};
  drawCross(lay);
  /* R72: an open text shows its blocks (a paragraph, a heading) on the scan; a printed line's own box only under the pointer or when picked */
  {const P=S.el&&S.el.ref===S.ref&&!(S.el.text&&S.el.text.blocks)?(S.el.paras||[]):[];const on=P.some(b=>b.rows.length>1||b.role!=="paragraph");lay.classList.toggle("tp",on);
    if(on)for(const b of P){if(!b.box||b.role==="line"||b.role==="table")continue;const d=document.createElement("div");d.className="pbx r-"+b.role;d.dataset.blk=b.id;pos(d,[b.box[0]-2,b.box[1]-1.5,b.box[2]+2,b.box[3]+1.5]);lay.appendChild(d)}}
  const inTab=S.el&&S.el.ref===S.ref&&S.el.in_table||{};      /* lines printed inside a table of the page: the table's, not drawn for this text */
  const lvl=S.treeOpen.length?treeNode(S.treeOpen[S.treeOpen.length-1]):null,onlyRows=lvl&&lvl.kind==="block"?[lvl.row]:lvl&&lvl.rows?lvl.rows:null;   /* inside one block of a text, or some lines of a part: those lines only */
  for(const c of C.cells){if(onlyRows&&!onlyRows.includes(c.row))continue;
    if(only&&!only.has(c.row))continue;
    if(inTab[c.row])continue;
    if(c.how==="agent"&&c.status==="blank")c.how="grid";      /* a hand box on an empty cell is still an empty slot: not drawn as content */
    const slotOnly=c.how==="grid"&&(c.status==="blank"||c.status==="text"||c.status==="dash");
    const dash=c.status==="dash",untr=c.how==="grid"&&!slotOnly;
    if(!S.showSlots&&slotOnly&&!dash&&!c.blank_doubt&&!(C.doubts[cellKey(c)])&&!(S.cross&&S.selCell&&S.cross.lab.includes(cellKey(c))))continue;     // blank and label slots only with Slots on
    const d=document.createElement("div");
    const chk=c.checked&&/^(near|wider|differs|no_token|ink)$/.test(c.status)&&!C.doubts[cellKey(c)];   // checked against the print: not a problem
    const ox=OCR_OFF.test(c.status)?(chk?" ocrok":" ocrx"):"";
    if(S.ocrOnly&&!ox)continue;
    const xk=S.cross&&S.selCell?(S.cross.lab.includes(cellKey(c))?" xl":""):"";
    d.className=`cb${ox}${xk} ${c.how==="agent"?"agent":chk?"checked":c.status}${c.how==="grid"?" grid":""}${untr&&!chk?" untraced":""}${slotOnly&&S.showSlots?" slot":""}${dash&&!S.showSlots?" dashmark":""}${S.selCell===cellKey(c)?" sel":""}${(C.doubts[cellKey(c)])?" doubt":""}${c.blank_doubt?" blankdoubt":""}`;
    d.dataset.cell=cellKey(c);if(c.guessed)d.classList.add("guess");
    if(c.guessed)d.dataset.tip=tcard({v:esc(String(c.value||"")),sub:"position guessed",st:["eye","#9aa4b2","No printed words found here: the box is where its row and column cross"],foot:esc((c.text_fit&&c.text_fit.why)||"")});
    /* a text printed over several lines: one shape for the paragraph, following its lines (a block that wraps round a figure keeps its notch) */
    if(!c.guessed&&Array.isArray(c.boxes)&&c.boxes.length>1){const ls=c.boxes.slice().sort((a,b)=>a[1]-b[1]);
      const U=[Math.min(...ls.map(b=>b[0])),ls[0][1],Math.max(...ls.map(b=>b[2])),Math.max(...ls.map(b=>b[3]))];pos(d,U);
      const W=U[2]-U[0]||1,H=U[3]-U[1]||1,X=x=>((x-U[0])/W*100).toFixed(2),Y=y=>((y-U[1])/H*100).toFixed(2);
      const tops=ls.map((b,i)=>i?(ls[i-1][3]+b[1])/2:U[1]),bots=ls.map((b,i)=>i<ls.length-1?(b[3]+ls[i+1][1])/2:U[3]);
      const ragged=ls.some(b=>b[2]<U[2]-W*.12||b[0]>U[0]+W*.12);
      if(ragged&&ls.length>1){const pts=[];ls.forEach((b,i)=>{pts.push([b[2],tops[i]],[b[2],bots[i]])});for(let i=ls.length-1;i>=0;i--)pts.push([ls[i][0],bots[i]],[ls[i][0],tops[i]]);
        d.style.clipPath=`polygon(${pts.map(([x,y])=>X(x)+"% "+Y(y)+"%").join(",")})`;d.classList.add("shaped");
        d.innerHTML=`<svg class="cbo" viewBox="0 0 100 100" preserveAspectRatio="none"><polygon points="${pts.map(([x,y])=>X(x)+","+Y(y)).join(" ")}"/></svg>`}
      lay.appendChild(d)}
    else if(!c.guessed&&Array.isArray(c.poly)&&c.poly.length>=3&&!(dash&&!S.showSlots)){const pts=c.poly;
      const U=[Math.min(...pts.map(p=>p[0])),Math.min(...pts.map(p=>p[1])),Math.max(...pts.map(p=>p[0])),Math.max(...pts.map(p=>p[1]))];pos(d,U);
      const W=U[2]-U[0]||1,H=U[3]-U[1]||1,X=x=>((x-U[0])/W*100).toFixed(2),Y=y=>((y-U[1])/H*100).toFixed(2);
      d.style.clipPath=`polygon(${pts.map(([x,y])=>X(x)+"% "+Y(y)+"%").join(",")})`;d.classList.add("shaped");
      d.innerHTML=`<svg class="cbo" viewBox="0 0 100 100" preserveAspectRatio="none"><polygon points="${pts.map(([x,y])=>X(x)+","+Y(y)).join(" ")}"/></svg>`;
      lay.appendChild(d)}
    else{pos(d,dash&&!S.showSlots?small(c.box):c.box);lay.appendChild(d)}}
  /* a label a brace holds for several lines (GIROFLE, TOTAUX) is not a cell, but it is printed: its place on the scan, as a cell's */
  for(const L of C.labels||[]){if(!L.box||(onlyRows&&!(L.rows||[]).some(x=>onlyRows.includes(x))))continue;const d=document.createElement("div");
    d.className="lblb"+(L.how==="agent"?" agent":"")+(L.status==="no_token"?" no_token":"")+(L.status==="part"?" part":"");d.dataset.label=L.gather+"|"+(L.col||"");if(S.selLabel===d.dataset.label)d.classList.add("lbl-sel");pos(d,L.box);
    d.dataset.tip=tcard({loupe:loupe(L.box),v:esc(L.text||""),mono:false,sub:`printed once for ${(L.rows||[]).length} lines`,st:L.how==="carried"?["eye","#9aa4b2","The box its cell had before the label was set over its lines"]:L.how==="agent"?["eye","#00aac8","A box drawn by hand"]:L.status==="part"?["eye","#e68c00","Only part of the label was found in the page's words: the box may leave some of it out"]:["eye","#00963c","Found in the page's words"]});lay.appendChild(d)}
  for(const h of C.header||[]){const d=document.createElement("div");   // the printed column head, one box per header cell (spanning its columns)
    d.className="hb"+(h.how==="grid"?" grid":"")+(S.selHead===headKey(h)?" sel":"")+(S.cross&&S.selCell&&h.cols.includes(S.cross.col)?" xh":"");d.dataset.hk=headKey(h);pos(d,h.box);
    d.dataset.tip=tcard({loupe:loupe(h.box),v:esc(h.text),mono:false,sub:`column header${h.cols.length>1?` · over ${h.cols.length} columns`:""}`,st:h.how==="grid"?["eye","#9aa4b2","Not found on the scan: where it should be"]:h.source==="names"?["header","#facc15","No printed header recorded yet"]:null,rows:h.token&&h.token!==h.text?[["eye","OCR",`‘${esc(h.token)}’`]]:[]});lay.appendChild(d)}
  // one-figure lines are mostly prose read by OCR, and lines someone settled as not part of the table are grey: both shown with Slots
  for(const [ui,u] of C.unclaimed.entries())if((!u.weak&&!u.decided)||S.showSlots)for(const b of u.boxes){const d=document.createElement("div");d.className="ub"+(u.weak?" weak":"")+(u.decided?" decided":"");d.dataset.u=ui;pos(d,b);
    d.dataset.tip=tcard({loupe:loupe(b),v:esc(u.text),sub:`below ${u.after?(rowLabelOf(S.ref,u.after)||lineWord(u.after)):"the top"}`,
      st:u.decided?["check","#9aa4b2","Not part of this table: settled"]:["flag","#ff00c8",u.weak?"Printed, not in the table (one figure)":"Printed, not in the table"],
      foot:u.decided?esc(u.decided.seen||""):esc(u.why||"")});lay.appendChild(d)}
}
function renderLayout(){
  const lay=$("#lay");lay.innerHTML="";$("#layBtn").classList.toggle("on",S.showLayout);
  if(!S.showLayout||!S.pv)return;
  for(const r of S.pv.layout||[]){const d=document.createElement("div");d.className="lr";const b=r.box;
    Object.assign(d.style,{left:b[0]/10+"%",top:b[1]/10+"%",width:(b[2]-b[0])/10+"%",height:(b[3]-b[1])/10+"%"});
    d.innerHTML=`<span class="lb">${esc(r.label)}</span>`;d.dataset.tip=tcard({v:esc(r.label),mono:false,sub:"layout region",rows:[["eye","sure",`${Math.round((+r.score||0)*100)}%${pct(+r.score||0)}`]],foot:`region ${r.n}`});lay.appendChild(d)}
  if(!(S.pv.layout||[]).length)status("no layout stored for this page (dig-a layout)");
}
/* the printed header and the scan (R15): a header cell in the table and its teal frame on the scan share a key */
const headKey=h=>h.text+"␟"+h.cols.join(",");
const tdOf=key=>{const tw=$("#tw");if(!tw)return null;return tw.querySelector(`td[data-cell="${CSS.escape(key)}"]`)||[...tw.querySelectorAll("td[data-cover]")].find(t=>t.dataset.cover.split(" ").includes(key))||null};
function selectHead(hk,o={}){
  if(S.selCell){S.focusOff=S.selCell;S.selCell=null}
  if(S.pv&&!treeAt(S.ref)&&treeToRef(S.ref)){renderBoxes();renderPageTab()}   /* a head picked anywhere: the nest is at its table */
  requestAnimationFrame(crumbNow);
  S.selHead=hk;document.querySelectorAll("#tw th.hsel").forEach(x=>x.classList.remove("hsel"));
  const th=[...document.querySelectorAll("#tw th[data-hk]")].find(x=>x.dataset.hk===hk);if(th)th.classList.add("hsel");
  renderCells();
  const h=S.cells&&(S.cells.header||[]).find(x=>headKey(x)===hk);
  /* like any part: the camera goes to it and rings it, wherever it was picked */
  if(h&&h.box)focusSet({id:"head:"+S.ref+"/"+hk,ref:S.ref,page:S.page,boxes:[h.box],tag:false,els:()=>[...document.querySelectorAll("#tw th[data-hk]")].filter(x=>x.dataset.hk===hk)},{pan:true,scroll:false});
  else status(S.cells&&S.cells.pinned?"this header cell has no frame on the scan":"no boxes on the scan for this table yet (dig-a pin)");
  if(th&&o.scan===false)th.scrollIntoView({block:"nearest",inline:"nearest"})}
function linkClear(){document.querySelectorAll("#cells .hi,#cells .hov,#cells .colhi").forEach(x=>x.classList.remove("hi","hov","colhi"))}
function linkHover(t){ /* hover in the table: a header cell lights its frame and its columns' cells on the scan; a cell lights its box */
  linkClear();if(!t||!t.closest)return;
  const th=t.closest("th[data-cols]");
  if(th){const hk=th.dataset.hk,cs=new Set(th.dataset.cols.split(" "));
    document.querySelectorAll("#cells .hb").forEach(b=>{if(b.dataset.hk===hk)b.classList.add("hi")});
    document.querySelectorAll("#cells .cb").forEach(b=>{if(cs.has(b.dataset.cell.split("|")[1]))b.classList.add("colhi")});return}
  const td=t.closest("td[data-cell]");if(!td)return;const keys=new Set((td.dataset.cover||td.dataset.cell).split(" "));
  document.querySelectorAll("#cells .cb").forEach(b=>{if(keys.has(b.dataset.cell))b.classList.add("hov")})}
$("#cells").addEventListener("mouseover",e=>{const hb=e.target.closest(".hb");document.querySelectorAll("#tw th.hov").forEach(x=>x.classList.remove("hov"));
  if(hb)document.querySelectorAll("#tw th[data-hk]").forEach(x=>{if(x.dataset.hk===hb.dataset.hk)x.classList.add("hov")})});
$("#cells").addEventListener("mouseout",e=>{if(e.target.closest(".hb"))document.querySelectorAll("#tw th.hov").forEach(x=>x.classList.remove("hov"))});
/* what a figure is: the cells that name it (its row's label and unit columns, its column's headings), lit in the table and on the scan */
function labelCols(el){if(el._lc)return el._lc;const out=[];
  for(const c of el.columns){const vs=el.rows.map(r=>r.cells[c.id]).filter(v=>v!=null&&String(v).trim()!=="");
    const txt=vs.filter(v=>isText(v)||/^(idem|id\.|d°|do)/i.test(String(v).trim())).length;if(vs.length&&txt/vs.length>.5)out.push(c.id);else break}
  return el._lc=out.length?out:[el.columns[0].id]}
function crossKeys(key){const el=S.el;if(!el||!key)return{lab:[],col:null,row:null};const [row,col]=key.split("|");
  return{row,col,lab:labelCols(el).filter(c=>c!==col).map(c=>row+"|"+c)}}
function markCross(key){
  document.querySelectorAll("#tw .xl,#tw .xh,#tw .xr,#tw .xc").forEach(x=>x.classList.remove("xl","xh","xr","xc"));
  const X=crossKeys(key);S.cross=key?X:null;if(!key)return;
  for(const k of X.lab){const t=tdOf(k);if(t)t.classList.add("xl")}
  document.querySelectorAll("#tw th[data-cols]").forEach(th=>{if(th.dataset.cols.split(/[ ,]+/).includes(X.col))th.classList.add("xh")});
  document.querySelectorAll(`#tw td[data-cell^="${CSS.escape(X.row)}|"]`).forEach(t=>t.classList.add("xr"));
  document.querySelectorAll("#tw td[data-cell]").forEach(t=>{if(t.dataset.cell.split("|")[1]===X.col)t.classList.add("xc")})}
function crossBoxes(c){const X=S.cross||crossKeys(cellKey(c));
  const lab=S.cells.cells.filter(x=>X.lab.includes(cellKey(x))&&x.box).map(x=>x.box);
  const hd=(S.cells.header||[]).filter(h=>h.box&&h.cols.includes(X.col)).map(h=>h.box);return{lab,hd}}
function crossUnion(c){const {lab,hd}=crossBoxes(c),all=[c.box,...lab,...hd];if(all.length<2)return null;
  return[Math.min(...all.map(b=>b[0])),Math.min(...all.map(b=>b[1])),Math.max(...all.map(b=>b[2])),Math.max(...all.map(b=>b[3]))]}
function drawCross(lay){if(!S.selCell||!S.cross||!S.cells)return;const c=S.cells.cells.find(x=>cellKey(x)===S.selCell);if(!c||!c.box)return;
  const {lab,hd}=crossBoxes(c),b=c.box,band=(x0,y0,x1,y1)=>{if(x1<=x0||y1<=y0)return;const d=document.createElement("div");d.className="xband";
    Object.assign(d.style,{left:x0/10+"%",top:y0/10+"%",width:(x1-x0)/10+"%",height:(y1-y0)/10+"%"});lay.appendChild(d)};
  if(lab.length){const x0=Math.min(...lab.map(l=>l[2]));band(x0,b[1],b[0],b[3])}
  if(hd.length){const y0=Math.max(...hd.map(h=>h[3]));band(b[0],y0,b[2],b[1])}}
/* phones: one view at a time (scan, table, comments), switched by the bar at the bottom; picking a figure in the table shows it on the scan */
const PHONE=matchMedia("(max-width:720px)");
function mView(v){if(!PHONE.matches)return;document.body.dataset.mv=v;document.querySelectorAll("#mnav button").forEach(b=>b.classList.toggle("on",b.dataset.mv===v));
  if(v==="cm")setTab("cm");else if(S.tab==="cm")setTab("el");
  if(v==="scan"||v==="both"){fitPage();const c=S.selCell&&S.cells&&S.cells.cells&&S.cells.cells.find(x=>cellKey(x)===S.selCell);if(c&&c.box)focusFigure(c.box);requestAnimationFrame(crossPreview)}   /* sized now that the scan is visible */
  if(v!=="scan")requestAnimationFrame(()=>{if(!TZ.user)tzFit()})}
/* the handle between the scan and the table: drag to give either more of the screen; remembered */
{let sh=48;try{sh=+localStorage.getItem("fv-msplit")||48}catch(e){}document.documentElement.style.setProperty("--sh",sh+"%");
  const h=$("#msplit");$("main").appendChild(h);let d=null;
  h.addEventListener("pointerdown",e=>{d={y:e.clientY};h.setPointerCapture(e.pointerId);e.preventDefault()});
  h.addEventListener("pointermove",e=>{if(!d)return;const r=$("main").getBoundingClientRect();sh=Math.max(18,Math.min(80,(e.clientY-r.top)/r.height*100));document.documentElement.style.setProperty("--sh",sh+"%")});
  h.addEventListener("pointerup",()=>{if(!d)return;d=null;try{localStorage.setItem("fv-msplit",Math.round(sh))}catch(e){}fitPage();const c=S.selCell&&S.cells&&S.cells.cells.find(x=>cellKey(x)===S.selCell);if(c&&c.box)focusFigure(c.box);if(!TZ.user)tzFit()})}
document.addEventListener("click",e=>{const b=e.target.closest&&e.target.closest("#mnav [data-mv]");if(b)mView(b.dataset.mv)});
PHONE.addEventListener("change",()=>{if(PHONE.matches)mView(document.body.dataset.mv||"both");else delete document.body.dataset.mv});
if(PHONE.matches)document.body.dataset.mv="both";
