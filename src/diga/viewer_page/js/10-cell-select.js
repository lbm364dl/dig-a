function selectCell(key,pan){requestAnimationFrame(ctxUpdate);
  if(S.pv){const e=S.pv.elements.find(x=>x.ref===S.ref);if(e&&e.item&&!itemChain().includes(e.item.id)){S.itemSel=e.item.id;requestAnimationFrame(renderBoxes)}}if(S.focusOff!==key)S.focusOff=null;tipHide();requestAnimationFrame(crossPreview);
  S.selCell=key;document.querySelectorAll("#tw td.selcell").forEach(x=>x.classList.remove("selcell"));
  if(key&&S.selHead){S.selHead=null;document.querySelectorAll("#tw th.hsel").forEach(x=>x.classList.remove("hsel"))}
  if(key&&S.pv&&!treeAt(S.ref)){const rw=String(key).split("|")[0];if(treeToRef(S.ref)||treeToRef(S.ref,rw)){renderBoxes();renderCells();if(typeof renderPageTab==="function")renderPageTab();docSee(treeNode(S.treeOpen[S.treeOpen.length-1]))}}   /* a cell picked anywhere: the tree is at its part, and the document too */
  requestAnimationFrame(crumbNow);
  if(!(S.focus&&S.focus.ref===S.ref&&(S.focus.cells||[]).includes(key)))focusSet(cellFocus(key,{tag:false}),{scroll:false});
  const td=tdOf(key);if(td){td.classList.add("selcell");if(!pan.table)td.scrollIntoView({block:"center",inline:"nearest"})}
  markCross(key);
  renderCells();renderOcr();
  if(pan.scan&&S.cells){const c=S.cells.cells.find(x=>cellKey(x)===key);if(c){const b=c.box,w=b[2]-b[0],h=b[3]-b[1];
    const V=view.getBoundingClientRect(),R=stage.getBoundingClientRect(),fh=h/1000*R.height;
    const q=[R.left+b[0]/1000*R.width,R.top+b[1]/1000*R.height,R.left+b[2]/1000*R.width,R.top+b[3]/1000*R.height];
    if(pan.scan==="smart"&&fh>=30&&q[0]>=V.left&&q[2]<=V.right&&q[1]>=V.top+40&&q[3]<=V.bottom)return;   /* already close and in view */
    focusFigure(b)}}
}
$("#cellsBtn").onclick=()=>{S.showCells=!S.showCells;renderCells()};
$("#slotsBtn").onclick=()=>{S.showSlots=!S.showSlots;$("#slotsBtn").classList.toggle("on",S.showSlots);renderCells()};
$("#fillBtn").onclick=()=>{S.fill=!S.fill;$("#fillBtn").classList.toggle("on",S.fill);stage.classList.toggle("fill",S.fill)};
$("#layBtn").onclick=()=>{S.showLayout=!S.showLayout;renderLayout()};
async function reloadReading(id){S.readingSel=id;S.el=await api("/api/element",{slug:S.slug,ref:S.ref,reading:id});renderEl()}

const mk=(r,c)=>r+"|"+c;
const isText=v=>/[A-Za-z\u00c0-\u024f]{2}/.test(v||"");
function cellInfo(el,r,c){
  const k=mk(r,c),m={cls:[],tip:[]};
  const oc=S.cells&&S.cells.pinned&&el.ref===S.ref&&S.ocrMap&&S.ocrMap.get(k);
  if(oc){m.cls.push(oc.ok?"ocrok":"ocrx");const w=Object.values(oc.c.story.ocr||{})[0];
    m.tip.push(oc.ok?`<b>the OCR reads ‘${esc(w?w.text:oc.c.token)}’ here</b>, but this figure was checked against the print (${esc(oc.c.checked.how)})`
      :`<b>the OCR reads ‘${esc(w?w.text:oc.c.token)}’ here</b>: not yet checked against the print. Click for both readings`)}
  const rs=el.restored&&el.restored[k];   /* R92: the cell holds the value other print settles; what the print shows is the trace */
  if(rs){m.cls.push("restored");m.tip.push(rs.person   /* R122: a reviewer read the print and chose the value: it rests on their look, not on arithmetic */
    ?`<b>restored by a reviewer</b>: the print shows ‘${esc(rs.printed)}’; ${esc(rs.person.by)} read ${esc(rs.use)} at the print${rs.person.at?" ("+esc(rs.person.at)+")":""}`
    :`<b>restored</b>: the print shows ‘${esc(rs.printed)}’; ${esc(rs.rests.join("; "))}. Checked by dig-a`)}
  if(el.held.includes(k)){m.cls.push("held");m.tip.push("<b>held</b>: a digit the scan does not show clearly, kept as ?")}
  if(el.corrected[k]){m.cls.push("rep");for(const e of el.corrected[k])m.tip.push(`<b>corrected</b> '${esc(e.before)}' to '${esc(e.after)}' (n${e.n}, ${esc(e.by)})\n<span class=why>${esc(e.reason||"")}${e.seen?" | seen: "+esc(e.seen):""}</span>`)}
  if(el.doubts[k]){if(!rs||el.doubts[k].some(i=>i.id!==rs.issue))m.cls.push("doubt");for(const i of el.doubts[k]){const ch=(i.chips||[])[0],who=DOUBT_WHO[i.check]||(ch?`a check (${String(ch.label).toLowerCase()})`:i.found_by);
    m.tip.push(`<b>open doubt</b>, raised by ${esc(who)}${(i.why||[]).length?` (${esc((i.chips||[]).filter(c=>c.axis==="why").map(c=>c.label.toLowerCase()).join(", "))})`:""}: ${esc(i.reason)}${i.decision?`\n<b>meanwhile</b>: ${esc(i.decision)}${i.use?" (use "+esc(i.use)+")":""}`:""}`)}}
  if(el.misprints[k]){m.cls.push("mis");const i=el.misprints[k];m.tip.push(`<b>misprint kept</b>: ${esc(i.reason)}`);
    const s=el.suggestions[k];if(s)m.tip.push(`<b>suggestion</b>: ${esc(s.text)}${s.value?" (use "+esc(s.value)+")":""}`)}
  else if(el.settled[k])for(const i of el.settled[k])m.tip.push(`settled (${esc(i.outcome)}): ${esc(i.reason)}`);
  if(el.notes[k]){m.cls.push("note");for(const n of el.notes[k])m.tip.push(`<b>note n${n.n}</b>: ${esc(n.text)}`)}
  if(el.footnotes&&el.footnotes[k]){m.cls.push("fn");m.tip.push(...fnTips(el,k))}
  const xr=xrefsAt(el,r,c);if(xr.length){m.cls.push("fn");m.tip.push(...xr.map(xrTip))}
  return m;
}

/* a card closed with Esc or its ✕ stays closed while the page redraws, but a click on the figure opens it again */
document.addEventListener("pointerdown",e=>{if(S.focusOff&&e.target.closest&&e.target.closest("[data-cell]"))S.focusOff=null},true);
