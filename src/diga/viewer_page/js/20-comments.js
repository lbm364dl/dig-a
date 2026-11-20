/* ---------------- comments: a person points at a cell, a row, an element or a region, says what is wrong,
   and the brief goes to an agent (stored in comments.jsonl beside the book; `folio comments` lists them) ---------------- */
async function post(p,body){const r=await fetch(p,{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(body)});const j=await r.json();if(!r.ok)throw new Error(j.error||r.status);return j}
async function loadNotes(){const slug=S.slug;try{const j=await api("/api/comments",{slug});if(S.slug!==slug)return;S.notes=j.comments;S.worker=j.worker||{}}catch(e){S.notes=[]}
  S.nbp=null;renderNotes();if(S.book)renderPages();renderChips();notesPoll();if(S.att&&S.att.slug===slug)attSoon()}
/* R63: while a comment of the open page waits for an agent or is being worked on, ask the server again every few seconds */
function notesPoll(){clearTimeout(S.notesT);if(pageNotes().some(n=>n.state&&/^(waiting|working|approval)$/.test(n.state.kind)))S.notesT=setTimeout(()=>{if(!document.hidden)loadNotes();else notesPoll()},5000)}
function notesByPage(){if(S.nbp)return S.nbp;const m={};for(const n of S.notes)if(n.open)m[n.page]=(m[n.page]||0)+1;return S.nbp=m}
function pageNotes(){return S.notes.filter(n=>n.page===S.page)}
function pick(t){document.querySelectorAll("#tw .pick").forEach(x=>x.classList.remove("pick"));S.pick=null;if(!t)return;
  t.classList.add("pick");if(t.dataset.cell){const [row,col]=t.dataset.cell.split("|");S.pick={row,col};markCross(t.dataset.cell)}else if(t.dataset.row)S.pick={row:t.dataset.row}}
function markNotes(){const tw=$("#tw");if(!tw)return;
  for(const n of pageNotes()){if(!n.open||n.ref!==S.ref||!n.row)continue;
    const t=n.col?tdOf(n.row+"|"+n.col):tw.querySelector(`[data-row="${CSS.escape(n.row)}"]`);
    if(t){t.classList.add("cmt");const tipTxt=`<b>comment ${esc(n.id)}</b> (${esc(n.by)}): ${esc(n.text)}`;t.dataset.tip=t.dataset.tip?t.dataset.tip+"\n\n"+tipTxt:tipTxt}}}
/* what changed in the table while a comment was being answered: corrections and dropped lines on its element, made after the comment
   and up to its last answer (by anyone but the commenter) */
function noteChanges(n){if(!S.el||!n.ref||n.ref!==S.el.ref||!n.answers||!n.answers.length)return[];
  const m=t=>String(t||"").slice(0,16).replace("T"," "),from=m(n.at),last=n.answers[n.answers.length-1].at,to=m(new Date(Date.parse(last)+3*6e4).toISOString());
  return(S.el.history||[]).filter(e=>/^(correct|drop|decide)$/.test(e.event)&&m(e.at)>=from&&m(e.at)<=to&&e.by!==n.by&&(e.event!=="decide"||e.use!=null))}
function changeLine(e){const lab=lineName(e.row),col=e.col?colHead(e.col):"";
  if(e.event==="drop")return`<b>${esc(lab)}</b>: line dropped`;
  const b=e.event==="decide"?"?":e.before,a=e.event==="decide"?e.use:e.after;
  return`<b>${esc(lab)}</b>${col?`<span class="cc">${esc(col)}</span>`:""}<span class="fr">${esc(b||"blank")}</span><span class="ar">→</span><span class="to">${esc(a||"blank")}</span>`}
function renderNotes(){
  let lay=$("#notes");if(!lay){lay=document.createElement("div");lay.id="notes";stage.appendChild(lay)}lay.innerHTML="";
  const pn=pageNotes(),open=pn.filter(n=>n.open).length;$("#cmN").textContent=open||"";
  for(const n of pn)for(const t of n.targets||[n]){if(!t.box)continue;const d=document.createElement("div");d.className="nbox"+(n.open?"":" closed")+(S.noteHi===n.id?" hi":"");d.dataset.id=n.id;
    Object.assign(d.style,{left:t.box[0]/10+"%",top:t.box[1]/10+"%",width:(t.box[2]-t.box[0])/10+"%",height:(t.box[3]-t.box[1])/10+"%"});
    d.dataset.tip=`<b>comment ${esc(n.id)}</b> (${esc(n.by)})${n.targets?`, on ${esc(mCount(n.targets))}`:""}\n${esc(n.text)}`;lay.appendChild(d)}
  /* the comment being looked at is the focus (noteFocus); what changed while it was answered keeps its green frame */
  const hn=S.noteHi&&pn.find(n=>n.id===S.noteHi);
  if(hn){const chb=noteChanges(hn).filter(e=>e.row&&e.col).map(e=>noteCellBox({ref:hn.ref,row:e.row,col:e.col})).filter(Boolean);
    for(const b of chb)lay.insertAdjacentHTML("beforeend",`<div class="nspot chg" style="left:${(b[0]-4)/10}%;top:${(b[1]-3)/10}%;width:${(b[2]-b[0]+8)/10}%;height:${(b[3]-b[1]+6)/10}%" data-tip="Changed while answering this comment"></div>`)}
  const box=$("#tabCm");if(!box)return;
  box.innerHTML=`<div class="sect">${pn.length?pn.slice().reverse().map(n=>{const s=cmStatus(n),tk=n.targets?"layers":n.col?"cell":n.row?"row":n.ref?"table":n.box?"region":"page";
     const tgt=n.targets?`on ${esc(mCount(n.targets))}: ${esc(n.targets.map(x=>x.target?x.target.split("/").slice(2).join("/"):x.label||"a region").join(", ").slice(0,60))}`:n.target?`${esc(n.target.split("/").slice(2).join("/"))}${n.label?` · ${esc(String(n.label).replace(/(\s*[—–\-.·…_]\s*){3,}/g," ").trim().slice(0,32))}`:""}${n.column?` · ${esc(n.column)}`:""}`:n.box?"a region of the scan":"this page";
     if(S.cmX!==n.id)return`<div class="cm cm1${n.open?"":" closed"}" data-id="${esc(n.id)}" data-tip="${esc(whoOf(n.by).t)} · ${esc(ago(n.at))} ago · ${esc(CM_WORD[s](n))}">${avatar(n.by,22)}
       <span class="st s-${s}">${ic(CM_ICON[s])}</span><span class="tk" data-tip="${tgt}">${ic(tk)}</span><span class="t1">${esc(n.text)}</span>${n.answers.length?`<span class="na" data-tip="${n.answers.length} answer${n.answers.length>1?"s":""}">${ic("robot")}${n.answers.length}</span>`:""}</div>`;
     return`<div class="cm x${n.open?"":" closed"}" data-id="${esc(n.id)}">${avatar(n.by)}
     <div class="hd"><b>${esc(whoOf(n.by).t)}</b><span data-tip="${esc((n.at||"").slice(0,16).replace("T"," "))}">${esc(ago(n.at))} ago</span>
       <span class="pill s-${s}">${ic(CM_ICON[s])}${esc(CM_WORD[s](n))}</span>
       <span class="cl${n.ref||n.box?"":" gone"}" data-a="show" data-tip="Show it on the scan">${ic(tk)}<span>${tgt}</span></span>${n.value!=null&&!n.targets?vch(n.value):""}
       ${n.doubt?`<span class="tag open" data-tip="raised as a doubt on the cell">${ic("flag")}${esc(n.doubt)}</span>`:""}<span class="sp" style="flex:1"></span><button class="ic fold" data-a="fold" data-tip="Fold (${esc(n.id)})" aria-label="fold">${ic("fold")}</button></div>
     <div class="tx">${esc(n.text)}</div>${stateLine(n)}${(()=>{const ch=noteChanges(n);return ch.length?`<div class="chg"><p class="h">${licon("pen-tool")}Changed in the table while answering</p>${ch.map(e=>`<button class="ln" ${e.row&&e.col?`data-cell="${esc(e.row+"|"+e.col)}"`:""}>${changeLine(e)}</button>`).join("")}</div>`:""})()}${n.answers.length?`<div class="ans">${n.answers.length>1?`<button class="sm more2" data-a="allans">${ic("bubble")}+${n.answers.length-1}</button>`:""}${n.answers.slice(S.cmAll===n.id?0:-1).map(a=>`<div class="an2">${avatar(a.by,20)}<div><b>${esc(whoOf(a.by).t)}</b>${a.event==="close"?' <span class="tag f">closed it</span>':a.event==="reopen"?' <span class="tag f">reopened</span>':""}<span class="w">${esc(ago(a.at))} ago</span><div class="t2">${esc(a.text)}</div></div></div>`).join("")}</div>`:""}
     <div class="act"><button class="sm" data-a="show">${ic("target")}Show</button>${n.open?(()=>{const k=n.state&&n.state.kind,busy=n.queued||k==="working";return`<button data-a="send" class="sm ${busy?"":"primary"}"${busy?" disabled":""} data-tip="${busy?"Already sent: it waits for an agent, or one is on it":"Send it to agents: an agent worker takes this book's waiting comments in one run and answers here"}">${ic("send")}${busy?"Sent":n.answers.length||k==="coordinator"?"Send to agents again":"Send to agents"}</button>`})():""}<span class="sp"></span>
       <span class="more"><button class="ic" data-a="more" data-tip="More" aria-label="more actions" aria-haspopup="true">&hellip;</button><span class="menu" hidden><button class="sm" data-a="copy">${ic("copy")}Copy brief for an agent</button></span></span><button class="ic" data-a="edit" data-tip="Edit the text" aria-label="edit">${ic("pencil")}</button><button class="ic" data-a="${n.open?"close":"reopen"}" data-tip="${n.open?"Close: done with it":"Reopen"}" aria-label="${n.open?"close":"reopen"}">${ic(n.open?"check":"reopen")}</button><button class="ic danger" data-a="delete" data-tip="Delete" aria-label="delete">${ic("trash")}</button></div></div>`}).join("")
    :`<div class="empty2">${ic("bubble")} No comment on this page yet. Right-click a cell in the table, or a spot on the scan, to leave one.</div>`}</div>`;
  if(S.focus)requestAnimationFrame(()=>focusRight(false));
}
$("#tabCm").onclick=async e=>{const ln=e.target.closest(".chg .ln[data-cell]");if(ln){selectCell(ln.dataset.cell,{table:true,scan:true});return}const t2=e.target.closest(".t2");if(t2&&!getSelection().toString()){t2.classList.toggle("full");return}
  const mi=e.target.closest(".cm.cm1");if(mi){S.cmX=mi.dataset.id;showNote(mi.dataset.id);return}   /* a row opens: that one only */
  const fb=e.target.closest("button[data-a=fold]");if(fb){S.cmX=null;renderNotes();return}
  const ab=e.target.closest("button[data-a=allans]");if(ab){S.cmAll=ab.closest(".cm").dataset.id;renderNotes();return}
  const b=e.target.closest("button[data-a],.cl[data-a]");if(!b)return;const n=S.notes.find(x=>x.id===b.closest(".cm").dataset.id);if(!n)return;
  if(b.dataset.a==="more"){const m=b.nextElementSibling;const was=m.hidden;document.querySelectorAll("#tabCm .menu").forEach(x=>x.hidden=true);m.hidden=!was;return}
  if(b.dataset.a==="copy"){b.closest(".menu").hidden=true;copyText(n.brief);toast("Brief copied")}
  else if(b.dataset.a==="show")showNote(n.id);
  else if(b.dataset.a==="edit"){const cm=b.closest(".cm"),tx=cm.querySelector(".tx");if(cm.querySelector("textarea"))return;
    tx.innerHTML=`<textarea rows="3" style="width:100%;box-sizing:border-box;font:inherit">${esc(n.text)}</textarea><div class="act"><button data-a="editsave">Save</button><button data-a="editcancel">Cancel</button></div>`;tx.querySelector("textarea").focus()}
  else if(b.dataset.a==="editcancel")await loadNotes();
  else if(b.dataset.a==="editsave"){const t=b.closest(".cm").querySelector("textarea").value.trim();if(!t)return;
    try{await post("/api/comment/answer",{slug:S.slug,id:n.id,event:"edit",text:t,by:noteBy()});await loadNotes()}catch(err){status(err.message,"new")}}
  else if(b.dataset.a==="delete"){b.outerHTML=`<span class="dim">Delete this comment${n.doubt?` (the doubt ${esc(n.doubt)} it raised stays)`:""}?</span><button data-a="delyes">Delete</button><button data-a="delno">Keep</button>`}
  else if(b.dataset.a==="delno")await loadNotes();
  else if(b.dataset.a==="delyes"){try{await post("/api/comment/answer",{slug:S.slug,id:n.id,event:"delete",by:noteBy()});await loadNotes()}catch(err){status(err.message,"new")}}
  else{try{await post("/api/comment/answer",{slug:S.slug,id:n.id,event:b.dataset.a,by:noteBy()});await loadNotes()}catch(err){status(err.message,"new")}}};
/* show a spot with the print around it: the view spans at least a quarter of the page, so a small box sits in its surroundings */
function showSpot(b){const w=b[2]-b[0],h=b[3]-b[1],cx=(b[0]+b[2])/2,cy=(b[1]+b[3])/2,W=Math.max(w*2.6,250),H=Math.max(h*2.6,250);
  showBox([Math.max(0,cx-W/2),Math.max(0,cy-H/2),Math.min(1000,cx+W/2),Math.min(1000,cy+H/2)],.04)}
/* a comment's spots: its regions, else its cells or rows from the pinned boxes, else the whole table or text it is on */
function noteCellBox(t){if(!S.cells||!S.cells.cells||(t.ref&&t.ref!==S.ref))return null;const cs=S.cells.cells.filter(c=>c.box&&c.row===t.row&&(!t.col||c.col===t.col));
  return cs.length?uniBox(cs.map(c=>c.box)):t.col?null:rowBox(t.row)}
function noteFocus(n){const ts=n.targets||[n],refOf=t=>t.ref||n.ref,elBox=r=>{const e=S.pv&&S.pv.elements.find(x=>x.ref===r);return e&&e.box||null};
  const boxes=ts.map(t=>t.box||(t.row?noteCellBox({ref:refOf(t),row:t.row,col:t.col}):null)||(refOf(t)&&!t.row?elBox(refOf(t)):null)).filter(Boolean);
  const here=ts.filter(t=>refOf(t)===S.ref&&t.row);
  const cells=here.filter(t=>t.col).map(t=>t.row+"|"+t.col),rows=here.filter(t=>!t.col).map(t=>t.row);
  const onTable=!!here.length;
  return{id:"cm:"+n.id,note:n.id,ref:S.ref,page:n.page,boxes,cells,rows,icon:"messages-square",
    els:()=>onTable&&S.tab==="el"?[]:[document.querySelector(`#tabCm .cm[data-id="${CSS.escape(n.id)}"]`)],
    label:`comment ${n.targets?"on "+mCount(n.targets)+": ":""}${String(n.text||"").slice(0,60)}`,long:n.text,
    onTag:()=>{setTab("cm");hlComment(n.id)},tag:()=>onTable&&S.tab==="el"}}
async function showNote(id){const n=S.notes.find(x=>x.id===id);if(!n)return;
  S.noteHi=id;renderNotes();S.multi=[];renderMulti();
  const r=n.targets?n.targets.find(x=>x.ref):n;
  if(r&&r.ref&&r.ref!==S.ref)await selectEl(r.ref,{pan:false});
  const go=()=>{const f=noteFocus(n);if(!f.cells.length&&!f.rows.length&&!n.box&&!n.targets)setTab("cm");
    focusSet(f,{pan:true});if(f.cells.length===1&&!n.targets&&S.cells&&S.cells.pinned&&S.cells.cells.some(c=>cellKey(c)===f.cells[0]))selectCell(f.cells[0],{table:true,scan:false})};
  go();
  if(n.targets)status(`comment ${n.id}: on ${mCount(n.targets)}`);
  try{await S.cellsP}catch(e){}if(S.noteHi===id&&S.focus&&S.focus.id==="cm:"+id){renderNotes();const f=noteFocus(n),had=S.focus.boxes.length;S.focus.boxes=f.boxes;if(!had&&f.boxes.length)showSpot(uniBox(f.boxes));focusRight(false)}}   /* the cells' boxes may come after */
/* a comment sent to agents ("send" in comments.jsonl): waiting until an answer comes; sending an answered one again means "look again" */
function sentTxt(n){return n.queued?` · <b style="color:var(--amber)">sent ${esc(ago(n.sent))} ago, waiting for an agent</b>`:n.sent&&n.open?` · sent, answered`:""}
/* R63: the state the server gives (commentwork.state): saved, approval, waiting, working, answered, coordinator, closed */
const cmStatus=n=>{const k=n.state&&n.state.kind;
  if(!k)return!n.open?"closed":n.queued?"sent":n.answers.length?"answered":"open";
  return{saved:"open",waiting:"sent",approval:"approval",working:"working",coordinator:"needs",answered:"answered",closed:"closed"}[k]||"open"};
const CM_ICON={open:"bubble",sent:"send",approval:"send",working:"robot",needs:"flag",answered:"check",closed:"archive"};
const CM_WORD={open:()=>"saved, not sent",sent:n=>`waiting for an agent${S.worker&&S.worker.alive===false?" · no worker running":""}`,approval:()=>"waiting for the maintainer's OK",
  working:()=>"being worked on",needs:()=>"needs the coordinator",answered:()=>"answered",closed:()=>"closed"};
function stateLine(n){const st=n.state;if(!st)return"";const s=cmStatus(n);let t="";
  if(st.kind==="waiting")t=`<span class="w0">Sent ${esc(ago(st.sent))} ago, waiting for an agent.</span>${st.worker?"":" No agent worker is running, so nothing will pick it up until one is started."}`;
  else if(st.kind==="approval")t=`Sent by ${esc(st.sent_by)}: waits for the maintainer's OK before an agent takes it.`;
  else if(st.kind==="working")t=`An agent is working on it since ${esc(ago(st.since))} ago (run ${esc(st.run)}).`;
  else if(st.kind==="coordinator")t=`Needs the coordinator: ${esc(st.why||"a run on it failed")}${st.run?` (run ${esc(st.run)})`:""}. It is not sent again by itself.`;
  else if(st.kind==="answered"){const ch=st.chain;t=`Answered by ${esc(whoOf(st.by).t)}${st.closed?" and closed":""}.`;
    if(ch&&ch.text&&(ch.reach==="book"||ch.reach==="project"))t+=`<span class="chain">${ic(ch.waits_for?"clock":"check")} ${esc(ch.reach==="book"?"Beyond this page: ":"Beyond this book: ")}${esc(ch.text)}${ch.complaints&&ch.complaints.length?` <span class="dim">(${esc(ch.complaints.map(c=>c.id).join(", "))})</span>`:""}</span>`}
  else return"";
  return`<div class="stl s-${s}">${ic(CM_ICON[s])}<span>${t}</span></div>`}
function avatar(by,sz){const w=whoOf(by),s=String(w.t||"?");let h=0;for(const ch of String(by||""))h=(h*31+ch.charCodeAt(0))>>>0;
  return`<span class="av2" style="--c:${w.agent?"var(--k-life)":PAL[h%PAL.length]}${sz?`;width:${sz}px;height:${sz}px`:""}" data-tip="${esc(esc(w.full))}">${w.agent?ic("robot"):esc(s.trim().slice(0,1).toUpperCase())}</span>`}
function copyText(t){(navigator.clipboard?navigator.clipboard.writeText(t):Promise.reject()).catch(()=>{const a=document.createElement("textarea");a.value=t;document.body.appendChild(a);a.select();document.execCommand("copy");a.remove()})}
function noteBy(){try{return localStorage.getItem("fv-by")||"viewer"}catch(e){return "viewer"}}
function noteHere(){ /* the selection (R32), else the picked cell or row of the shown element, else the element itself */
  if(S.multi.length){multiNote();return}
  {const rb=document.querySelector("#xpC:not([hidden]) [data-cmreply],#fxTag:not([hidden]) [data-cmreply]");if(rb){rb.click();return}}   /* an answered comment on the open card: the reply to it */
  if(S.focus&&S.focus.card&&S.focus.card.note&&!S.selCell){openNote(S.focus.card.note);return}   /* the doubt on a line or a table whose card is open: the comment is on it */
  if(!S.el){openNote({});return}
  /* the picked cell, wherever it was picked (table or scan); a cell with no box of its own still gets its place: the grid slot */
  /* the figure whose card is open first; else what was picked in the table, only if it is a place of this element (a pick made
     on another table must not carry over: tabgencom pdf 62, a comment refused with "has no column c07") */
  const here=q=>!!q&&!!q.row&&(S.el.rows||[]).some(r=>r.id===q.row)&&(!q.col||(S.el.columns||[]).some(c=>c.id===q.col));
  let p={};if(S.selCell){const [row,col]=S.selCell.split("|");p={row,col}}else if(here(S.pick))p=S.pick;
  if(!here(p))p={};
  const c=p.row&&p.col&&S.cells&&S.cells.cells&&S.cells.cells.find(x=>x.row===p.row&&x.col===p.col);
  openNote({ref:S.el.ref,row:p.row,col:p.col,...(c&&(c.box||c.slot)?{box:(c.box||c.slot).map(v=>Math.round(v*10)/10)}:{})})}
