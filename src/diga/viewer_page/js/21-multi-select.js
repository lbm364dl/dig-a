/* ---------------- R32: one comment on several things. Ctrl/Cmd/Shift-click adds or removes cells, lines, element boxes,
   header frames, regions and pink lines (scan or table, any element of the page); m or right-click comments on them all ---------------- */
S.multi=[];
/* a header cell is told apart by its key (text and columns): 'Quint¹ métr.' printed over four columns is four header cells */
const mKey=t=>[t.ref||"",t.row||"",t.col||"",t.head||"",t.ref?"":(t.box||[]).join(",")].join("|");
const mKind=t=>t.col?"cell":t.row?"line":t.head||(t.ref&&t.label)?"header":t.ref?"element":"region";
function headTarget(hk){ /* a header cell of the shown element as a selection item: its frame on the scan when pin found one */
  const h=S.cells&&(S.cells.header||[]).find(x=>headKey(x)===hk),cs=hk.split("␟")[1]||"";
  return{ref:S.ref,head:hk,box:h&&h.box?h.box:undefined,label:`${hk.split("␟")[0]} (over ${cs.split(",").length>1?"columns "+cs.split(",")[0]+" to "+cs.split(",").pop():"column "+cs})`}}
function mCount(ts){const n={};for(const t of ts){const k=mKind(t);n[k]=(n[k]||0)+1}
  return Object.entries(n).map(([k,v])=>`${v} ${k}${v===1?"":"s"}`).join(" and ")}
function mName(t){const el=S.el&&S.el.ref===t.ref?S.el:null,elN=t.ref?t.ref.split("/").pop():"";
  if(t.col){const r=el&&rowOf(el,t.row),v=r&&r.cells[t.col];return`${elN} · ${(t.label||lineWord(t.row)).slice(0,24)} · ${el?colName(el,t.col):t.col}${v!=null&&v!==""?` = ${v}`:""}`}
  if(t.row)return`${elN} · ${(t.label||lineWord(t.row)).slice(0,30)}`;
  if(t.ref)return t.label?`${elN} · ${t.label.slice(0,30)}`:`${elN} (whole element)`;
  return t.label?t.label.slice(0,36):"a region "+t.box.map(Math.round).join(" ")}
function pickedTarget(){ /* what a plain click picked before: the first item of a Ctrl/Shift-click selection, as in any multiselect */
  if(S.selHead&&S.ref&&!(S.pick&&(S.pick.row||S.pick.col)))return headTarget(S.selHead);   // a header cell picked in the table or on the scan
  const p=S.pick;if(!p||!S.el||!(p.row||p.col))return null;
  const t={ref:S.el.ref,row:p.row};if(p.col)t.col=p.col;
  const c=S.cells&&S.cells.cells&&S.cells.cells.find(x=>x.row===p.row&&x.col===p.col);if(c&&c.box)t.box=c.box;
  return t}
function multiToggle(t){if(!S.multi.length){const p=pickedTarget();if(p&&mKey(p)!==mKey(t))S.multi.push(p)}
  const k=mKey(t),i=S.multi.findIndex(x=>mKey(x)===k);if(i>=0)S.multi.splice(i,1);else S.multi.push(t);renderMulti()}
function multiClear(){if(!S.multi.length)return false;S.multi=[];renderMulti();return true}
function rowLabelOf(ref,row){const el=S.el&&S.el.ref===ref?S.el:null,r=el&&rowOf(el,row);return r&&r.label?String(r.label).replace(/(\s*[—–\-.·…_]\s*){3,}/g," ").trim():null}
/* a click on a line or paragraph of the print opens it in the result: the row whose place holds the point is picked and shown */
function rowFromScan(pt){const R=S.rows&&S.rows.rows;if(!pt||!R)return false;const [x,y]=pt,ar=b=>(b[2]-b[0])*(b[3]-b[1]);
  const hit=Object.entries(R).filter(([,v])=>v&&v.box&&x>=v.box[0]-2&&x<=v.box[2]+2&&y>=v.box[1]-2&&y<=v.box[3]+2).sort((a,b)=>ar(a[1].box)-ar(b[1].box))[0];
  if(!hit)return false;const [row,v]=hit;if(S.tab!=="el")setTab("el");const tw=$("#tw"),t=tw&&tw.querySelector(`[data-row="${CSS.escape(row)}"]`);
  if(t)pick(t);
  /* after the table has settled (a part just opened re-fits it): bring the line into view, the pinned label column kept clear */
  const go=()=>{const x=$("#tw")&&$("#tw").querySelector(`[data-row="${CSS.escape(row)}"]`);if(x)x.scrollIntoView({block:"center",inline:"nearest"})};go();setTimeout(go,300);setTimeout(go,800)
  focusSet(rowFocus(row,{tag:false,boxes:[v.box]}));return true}
/* the point is not in the open part: try the page's other parts, those whose box holds it first, then the ones with no box (running text) */
async function rowFromPage(pt){if(!S.pv||!pt)return;const [x,y]=pt,inb=b=>b&&x>=b[0]&&x<=b[2]&&y>=b[1]&&y<=b[3];
  const els=S.pv.elements.filter(e=>!e.scratch&&e.ref!==S.ref),cand=[...els.filter(e=>inb(e.box)),...els.filter(e=>!e.box)];
  const was=S.ref;for(const e of cand){await selectEl(e.ref,{pan:false});try{await S.rowsP}catch(_){}if(rowFromScan(pt))return}
  if(was&&S.ref!==was)await selectEl(was,{pan:false})}   /* nothing there: leave the open part as it was */
function cellAt(pt){if(!pt||!S.ref||!S.cells||!S.cells.cells)return null;const [x,y]=pt,inn=b=>b&&x>=b[0]-.5&&x<=b[2]+.5&&y>=b[1]-.5&&y<=b[3]+.5,ar=b=>(b[2]-b[0])*(b[3]-b[1]);
  const hit=S.cells.cells.filter(c=>inn(c.box)).sort((a,b)=>ar(a.box)-ar(b.box))[0];if(hit)return hit;
  return S.cells.cells.filter(c=>inn(c.slot)).sort((a,b)=>ar(a.slot)-ar(b.slot))[0]||null}
function cellTarget(key){const [row,col]=key.split("|"),c=S.cells&&S.cells.pinned&&S.cells.cells.find(x=>cellKey(x)===key);
  return{ref:S.ref,row,col,box:c?(c.box||c.slot):undefined,label:rowLabelOf(S.ref,row)||undefined}}
function rowTarget(row){const p=S.rows&&S.rows.rows&&S.rows.rows[row];return{ref:S.ref,row,box:p?p.box:undefined,label:rowLabelOf(S.ref,row)||undefined}}
const tipText=d=>tipPlain(d.dataset.tip).split("\n")[0].trim();
function multiFromScan(tg,at){if(!tg||!tg.closest)return;
  const cb=tg.closest(".cb");if(cb&&S.ref){multiToggle(cellTarget(cb.dataset.cell));return}
  /* the cell boxes may be hidden: the figure under the pointer still counts (the smallest cell box that holds the point) */
  if(at&&S.ref&&S.cells&&S.cells.cells){const [x,y]=at,hit=S.cells.cells.filter(c=>c.box&&x>=c.box[0]-1&&x<=c.box[2]+1&&y>=c.box[1]-1&&y<=c.box[3]+1&&c.status!=="blank")
      .sort((a,b)=>(a.box[2]-a.box[0])*(a.box[3]-a.box[1])-(b.box[2]-b.box[0])*(b.box[3]-b.box[1]))[0];
    if(hit&&!tg.closest(".hb,.lr,.ub,.nbox")){multiToggle(cellTarget(cellKey(hit)));return}}
  const hb=tg.closest(".hb");if(hb&&S.ref){multiToggle(headTarget(hb.dataset.hk));return}
  const lr=tg.closest(".lr,.ub");if(lr){multiToggle({box:rectOf(lr),label:tipText(lr)});return}
  const b=tg.closest(".box[data-refs]");if(b){const ref=b.dataset.refs.split(" ")[0],e=S.pv.elements.find(x=>x.ref===ref);multiToggle({ref,box:e&&e.box||undefined});return}
  status("Ctrl-click a box, a cell, a header or a pink line to add it to the selection")}
function renderMulti(){
  let lay=$("#msel");if(!lay){lay=document.createElement("div");lay.id="msel";stage.appendChild(lay)}
  /* every item numbered by its place in the selection; a cell or row with no box of its own takes its box from the pinned cells */
  const boxOf=t=>{if(t.box)return t.box;if(!t.row||!S.cells||!S.cells.cells||(t.ref&&t.ref!==S.ref))return null;
    const cs=S.cells.cells.filter(c=>c.box&&c.row===t.row&&(!t.col||c.col===t.col));
    return cs.length?[Math.min(...cs.map(c=>c.box[0])),Math.min(...cs.map(c=>c.box[1])),Math.max(...cs.map(c=>c.box[2])),Math.max(...cs.map(c=>c.box[3]))]:null};
  lay.innerHTML=S.multi.map((t,i)=>[boxOf(t),i]).filter(x=>x[0]).map(([b,i])=>`<div class="msb" style="left:${b[0]/10}%;top:${b[1]/10}%;width:${(b[2]-b[0])/10}%;height:${(b[3]-b[1])/10}%"><span>${i+1}</span></div>`).join("");
  document.querySelectorAll("#tw .msel").forEach(x=>x.classList.remove("msel"));
  for(const t of S.multi){if(t.ref!==S.ref||!t.head)continue;const th=[...document.querySelectorAll("#tw th[data-hk]")].find(x=>x.dataset.hk===t.head);if(th)th.classList.add("msel")}
  for(const t of S.multi){if(t.ref!==S.ref||!t.row)continue;const tw=$("#tw");if(!tw)break;
    const d=t.col?tdOf(t.row+"|"+t.col):tw.querySelector(`tr[data-row="${CSS.escape(t.row)}"]`)||tw.querySelector(`[data-row="${CSS.escape(t.row)}"]`);if(d)d.classList.add("msel")}
  const bar=$("#mbar"),n=S.multi.length;bar.style.display=n?"flex":"none";
  if(n)$("#mbarN").innerHTML=`<b>${n}</b> selected <span class="dim">(${esc(mCount(S.multi))})</span>`}
function multiNote(){if(!S.multi.length)return;openNote({targets:S.multi.slice()})}
$("#mbarC").onclick=multiNote;$("#mbarX").onclick=multiClear;
function openNote(t){if(!S.page)return;S.noteT=t;setMode(null);
  $("#noteT").textContent=t.reply?"Reply to the answer":t.print?"Note on the print":"Comment";$("#noteSave").hidden=!!t.reply;$("#noteDoubtL").hidden=!!t.reply;
  $("#notePrint").checked=!!t.print;$("#notePrintL").style.display=t.reply||!((t.ref)||(t.targets||[]).some(x=>x.ref))?"none":"flex";notePrintMode();
  $("#noteSend").firstElementChild.textContent=t.reply?"Send the reply to agents":"Save and send to agents";
  $("#noteText").placeholder=t.reply?"What the answer leaves open, or what is still wrong. It goes back to the agents with the whole thread.":"What is wrong, or what you want an agent to find out. For example: the scan shows 158, the table says 185. Why?";
  if(t.targets){noteTargets();$("#noteText").value="";$("#noteErr").textContent="";$("#noteBy").value=noteBy();
    S.noteSendIt=false;
    $("#noteDlg").showModal();setTimeout(()=>$("#noteText").focus(),20);return}
  const el=S.el&&t.ref===S.el.ref?S.el:null;let h;
  if(t.row&&el){const r=el.rows.find(x=>x.id===t.row);const c=t.col&&el.columns.find(x=>x.id===t.col);
    h=`Cell in <b>${esc(el.ref.split("/").pop())}</b>: line <b>${esc(r?String(Object.values(r.cells).find(v=>v&&String(v).trim())||t.row).slice(0,50):t.row)}</b>${c?`, column <b>${esc(c.name)}</b>, holds <b>${esc(r&&r.cells[t.col]!=null?r.cells[t.col]:"(blank)")}</b>`:" (the whole row)"}`}
  else if(t.map)h=`<b>${esc(t.label.replace(/^./,c=>c.toUpperCase()))}</b>, pdf page ${S.page}`;
  else if(t.label)h=`<b>${esc(t.label)}</b>${t.ref?` in <b>${esc(t.ref.split("/").pop())}</b>`:""}, on pdf page ${S.page}`;
  else if(t.ref)h=`The element <b>${esc(t.ref.split("/").pop())}</b> as a whole`;
  else if(t.box)h=`A region of the scan, pdf page ${S.page}: ${t.box.map(Math.round).join(" ")} (permille)`;
  else h=`Pdf page ${S.page}`;
  $("#noteTgt").innerHTML=h;$("#noteText").value=t.text||"";$("#noteErr").textContent="";$("#noteBy").value=noteBy();
  $("#noteDoubtL").style.display=t.ref&&!t.reply?"flex":"none";$("#noteDoubt").checked=false;   /* a comment is a comment; a doubt is raised with it only on asking */
  $("#noteDoubtL span").textContent="Also raise it as a doubt on this cell, so the agents working this book's doubts pick it up";
  S.noteSendIt=false;
  $("#noteDlg").showModal();setTimeout(()=>$("#noteText").focus(),20)}
function noteTargets(){const t=S.noteT,ts=t.targets;
  $("#noteTgt").innerHTML=`<div style="margin-bottom:4px">One comment on <b>${esc(mCount(ts))}</b>, pdf page ${S.page}:</div><div class="tchips">${ts.map((x,i)=>`<span class="tchip">${ic(mKind(x)==="cell"?"cell":mKind(x)==="line"?"row":mKind(x)==="region"?"region":mKind(x)==="header"?"header":"table")}<span>${esc(mName(x))}</span><button type="button" class="ic" data-rm="${i}" aria-label="remove" data-tip="Leave this one out">&times;</button></span>`).join("")}</div>`;
  const any=ts.some(x=>x.ref);$("#noteDoubtL").style.display=any?"flex":"none";$("#noteDoubtL span").textContent="Also raise a doubt on each cell, line or element, so the agents working this book's doubts pick them up";
  $("#noteDoubt").checked=false}
$("#noteTgt").addEventListener("click",e=>{const b=e.target.closest("[data-rm]");if(!b||!S.noteT||!S.noteT.targets)return;
  S.noteT.targets.splice(+b.dataset.rm,1);if(!S.noteT.targets.length){$("#noteDlg").close();return}noteTargets()});
$("#noteForm").onsubmit=async e=>{e.preventDefault();const t=S.noteT||{};const text=$("#noteText").value.trim();if(!text){$("#noteErr").textContent="Write what you want looked at.";return}
  const by=$("#noteBy").value.trim()||"viewer";try{localStorage.setItem("fv-by",by)}catch(_){}
  if($("#notePrint").checked){S.noteSendIt=false;   /* a note on the print: into the table's record, on the first place picked, naming the others */
    const ts=(t.targets||[t]).filter(x=>x.ref&&!x.box||x.ref&&x.row||x.ref),a=ts[0];if(!a){$("#noteErr").textContent="Pick a cell, a line or a table for the note.";return}
    const short=x=>{const p=String(x.ref).split("/");return(x.ref===a.ref?"":p[1]+"/"+p[2]+"/")+x.row+(x.col?"/"+x.col:"")};
    $("#noteSend").disabled=true;
    try{await post("/api/note",{slug:S.slug,ref:a.ref,row:a.row||null,col:a.col||null,text,by,cells:ts.slice(1).filter(x=>x.row).map(short)});$("#noteDlg").close();toast("Noted on the print");
      if(t.targets)multiClear();if(S.page)await attLoad(S.page);S.chRev=(S.chRev||0)+1;crossPreview();requestAnimationFrame(focusDraw)}
    catch(err){$("#noteErr").textContent=err.message}finally{$("#noteSend").disabled=false}return}
  if(t.reply){S.noteSendIt=false;$("#noteSend").disabled=true;   /* a reply: into the comment's thread, and back to the agents */
    try{await post("/api/comment/answer",{slug:S.slug,id:t.reply,event:"answer",text,by,reply:true});$("#noteDlg").close();toast("Reply sent to agents");await loadNotes();if(S.page)await attLoad(S.page);S.chRev=(S.chRev||0)+1;crossPreview();requestAnimationFrame(focusDraw)}
    catch(err){$("#noteErr").textContent=err.message}finally{$("#noteSend").disabled=false}return}
  const body={slug:S.slug,page:S.page,text:(t.label?`[${t.label}] `:"")+text,by,doubt:$("#noteDoubt").checked&&!!t.ref,send:!!S.noteSendIt};S.noteSendIt=false;
  if(t.targets){body.text=text;body.doubt=$("#noteDoubt").checked&&t.targets.some(x=>x.ref);
    body.targets=t.targets.map(x=>{const o={};for(const k of["ref","row","col","box","label"])if(x[k]!=null&&!(k==="label"&&x.row))o[k]=x[k];return o})}
  else{if(t.ref)body.ref=t.ref;if(t.row)body.row=t.row;if(t.col)body.col=t.col;if(t.box)body.box=t.box;if(t.map)body.map=t.map}
  $("#noteSave").disabled=true;
  try{const c=await post("/api/comment",body);$("#noteDlg").close();
    const noW=()=>S.worker&&S.worker.alive===false?": no agent worker is running yet, it waits until one starts":"";
    toast(c.queued?"Comment saved and sent to agents"+noW():"Comment saved, not sent",c.queued?null:{label:"Send to agents",run:async()=>{
      await post("/api/comment/answer",{slug:body.slug,id:c.id,event:"send",by});await loadNotes();toast("Comment sent to agents"+noW());if(RV.data)reviewLoad(true).catch(()=>{})}});await loadNotes();if(RV.data)reviewLoad(true).catch(()=>{});
    if(t.targets)multiClear();
    if(c.doubt&&(c.targets||[c]).some(x=>x.ref===S.ref)){S.el=await api("/api/element",{slug:S.slug,ref:S.ref});renderEl()}}
  catch(err){$("#noteErr").textContent=err.message}finally{$("#noteSave").disabled=false}};
$("#noteSend").onclick=()=>{S.noteSendIt=true;$("#noteForm").requestSubmit()};
$("#noteSave").onclick=()=>{S.noteSendIt=false};
/* the box as a note on the print: one way to save, no doubt, its own words */
function notePrintMode(){const on=$("#notePrint").checked,t=S.noteT||{};if(t.reply)return;
  $("#noteT").textContent=on?"Note on the print":"Comment";$("#noteSave").hidden=on;$("#noteDoubtL").style.display=on||!(t.ref||(t.targets||[]).some(x=>x.ref))?"none":"flex";
  $("#noteSend").firstElementChild.textContent=on?"Save the note":"Save and send to agents";
  $("#noteText").placeholder=on?"What the print shows here and why it does not agree with itself. For example: the block total is 1.000$000 more than its lines; the page total agrees with the lines.":"What is wrong, or what you want an agent to find out. For example: the scan shows 158, the table says 185. Why?"}
$("#notePrint").onchange=notePrintMode;   /* a send that the empty box refused must not turn the next plain save into a send */
/* in the comment box: Ctrl or ⌘ with Enter saves and sends, with S saves without sending; Esc cancels (the dialog's own) */
$("#noteDlg").addEventListener("keydown",e=>{if(!(e.ctrlKey||e.metaKey)||e.altKey)return;
  if(e.key==="Enter"){e.preventDefault();$("#noteSend").click()}else if(e.key==="s"||e.key==="S"){e.preventDefault();S.noteSendIt=false;$("#noteForm").requestSubmit()}});
if(/Mac|iPhone|iPad/.test(navigator.platform||""))document.querySelectorAll("#noteDlg kbd.mk").forEach(k=>k.textContent="⌘");
/* a short note after an action, with at most one follow-up action; it goes by itself */
function toast(text,act){const t=$("#toast"),a=$("#toastA");clearTimeout(S.toastTm);$("#toastT").textContent=text;
  a.style.display=act?"":"none";a.disabled=false;a.textContent=act?act.label:"";a.onclick=act?async()=>{a.disabled=true;try{await act.run()}catch(err){toast(err.message)}}:null;
  t.classList.add("on");S.toastTm=setTimeout(()=>t.classList.remove("on"),act?9000:3500)}
document.addEventListener("click",e=>{if(!e.target.closest(".more"))document.querySelectorAll(".more .menu:not([hidden])").forEach(m=>m.hidden=true)});
$("#toastX").onclick=()=>{clearTimeout(S.toastTm);$("#toast").classList.remove("on")};
$("#toast").addEventListener("mouseenter",()=>clearTimeout(S.toastTm));
$("#toast").addEventListener("mouseleave",()=>{if($("#toast").classList.contains("on"))S.toastTm=setTimeout(()=>$("#toast").classList.remove("on"),2500)});

