/* ---------------- the page's "Needs attention" list (viewer.attention): every thing on the open page that waits for a person, by kind,
   each with a crop of its place, where it is in words and one line on what is in doubt. The same mark per kind is drawn on the scan
   (#attl), so the list is the scan's legend. Hover one side, the other lights; click an entry (or a mark) to go there and open what
   acts on it: the figure's card, the comment, the line, the boxes. Box faults come in a second call (they read the page's words). */
const AK={doubt:{name:"Open doubts",one:"open doubt",means:"someone questioned this value and said why; nobody has settled it"},
  figure:{name:"Figures to check",one:"figure to check",means:"the OCR reads it otherwise; nobody has looked at the print yet"},
  held:{name:"Unclear digits",one:"unclear digit",means:"a digit the print does not show, kept as ?"},
  line:{name:"Lines not captured",one:"line not captured",means:"printed on the page, held by no table or text"},
  comment:{name:"Comments",one:"open comment",means:"left in the viewer and still open"},
  cwait:{name:"Your comments, waiting",one:"comment waiting",mark:"comment",means:"comments saved or sent that have no answer yet: nothing for you to decide; one comes back to the things to check when it is answered",info:true},
  unexplained:{name:"Unexplained marks",one:"unexplained mark",means:"a footnote mark or a way of printing figures (an asterisk, parentheses) whose explanation is not in this copy of the book, or was never looked for; one entry a table, not one a figure",info:true},
  pnote:{name:"Notes on the print",one:"note on the print",means:"where the print does not agree with itself, noted by a person or an agent: part of the table's record",info:true},
  misprint:{name:"Misprints kept",one:"misprint kept",means:"the book prints it wrong; kept as printed, with a note",info:true},
  placement:{name:"Box faults",one:"box fault",means:"boxes missing, off the page, suspect or not reviewed: for the agents who place them",info:true}};
const AK_MAIN=["doubt","figure","held","line","comment"],AK_INFO=["unexplained","misprint","pnote","placement"];
const amark=k=>`<i class="am k-${k}" aria-hidden="true"></i>`;
S.att=null;S.attPl=null;S.attShut=new Set(["misprint","placement"]);S.attMore=new Set();
function attLoad(n){const slug=S.slug;n=n||S.page;
  const p=api("/api/attention",{slug,page:n}).then(a=>{if(S.slug!==slug||S.page!==n)return a;S.att=a;document.body.classList.add("atton");attRender();renderChips();stripDraw();
      if(S.attLand){const o=attList().filter(attOpen),e=S.attLand==="last"?o[o.length-1]:o[0];S.attLand=null;if(e)attGo(e.key).catch(()=>{})}   /* arrived from the page before: its first thing to check opens */
      return a})
    .catch(()=>{if(S.page===n){S.att=null;document.body.classList.remove("atton");attRender()}return null});
  if(!S.att||S.att.page!==n||S.att.slug!==slug){S.att=null;S.attPl=null;attRender()}
  p.then(a=>{if(!a||!a.placement||S.page!==n||S.slug!==slug)return;
    api("/api/attention",{slug,page:n,part:"placement"}).then(x=>{if(S.page===n&&S.slug===slug){S.attPl=x;attRender()}}).catch(()=>{if(S.page===n){S.attPl={entries:[],failed:true};attRender()}})});
  return S.attP=p}
let attT=0;function attSoon(){clearTimeout(attT);attT=setTimeout(()=>{if(S.page&&S.att)attLoad(S.page)},400)}
/* a doubt that a comment raised is that comment's: one thing to check, shown once, as the comment */
function attEntries(){const a=S.att;if(!a||a.page!==S.page)return[];const all=a.entries.concat(S.attPl&&S.attPl.entries||[]),cs=new Set(all.filter(e=>e.kind==="comment").map(e=>e.id));
  for(const e of all)if(e.kind==="comment")e._wait=e.state!=="answered";   /* saved, sent or being worked on: nothing for the reader to do yet */
  /* a doubt the reader commented on is handed over with that comment: it waits for the answer, as the comment does */
  const cw=new Set(all.filter(e=>e.kind==="comment"&&e._wait&&e.ref).map(e=>e.ref+"|"+(e.row||"")+"|"+(e.col||"")));
  for(const e of all)if(e.kind==="doubt")e._wait=!!e.for_agent||cw.has(e.ref+"|"+(e.row||"")+"|"+(e.col||""));   /* raised by a check and not looked at by an agent yet: an agent's first */
  /* R153: the server says who each entry waits on. To check is ONE list: what nobody has answered and what an agent proposes a value for;
     what waits on an agent is with the waiting ones; what waits on nobody is for information */
  for(const e of all){if(!e.waits_on)continue;if(e.waits_on==="agent")e._wait=true;e._conf=e.waits_on==="person"&&e.group==="unproved";e._info=e.waits_on==="nobody"}
  return all.filter(e=>{if(e.kind!=="doubt")return true;const m=/^comment (c\d+)\b/i.exec(e.what||"");return!(m&&cs.has(m[1]))})}
/* confirmed here a moment ago (the write follows after the undo window, or has just landed): shown as done until the list comes again */
function attPending(e){const p=S.pend;if(!p||!e.ref||p.ref!==e.ref||!e.row||!e.col)return false;return p.key===e.row+"|"+e.col&&/^(doubt|figure|held)$/.test(e.kind)}
const attWhere=e=>{const lab=e.label?String(e.label).replace(/(\s*[—–\-.·…_]\s*){3,}/g," ").trim():"";
  if(e.kind==="line")return`‘${esc(String(e.text||"").slice(0,80))}’`;
  if(e.kind==="comment")return lab?esc(lab)+(e.column?` <span class="c">· ${esc(e.column)}</span>`:""):e.at==="region"?"a region of the scan":e.ref?"the whole table or text":"the page";
  if(e.kind==="placement"||e.kind==="unexplained")return esc(e.what);
  return(lab?esc(lab):e.row?"a line":"the whole table or text")+(e.column?` <span class="c">· ${esc(e.column)}</span>`:"")}
function attWhy(e){const by=e.who?` <span class="by">· raised by ${esc(e.who)}</span>`:"";
  switch(e.kind){
    case"doubt":return`<span class="na">${esc(e.nature?e.nature.charAt(0).toUpperCase()+e.nature.slice(1):"Doubted")}</span>${by}`;
    case"figure":return`<span class="na">${esc(e.what.charAt(0).toUpperCase()+e.what.slice(1))}</span>${e.ocr!=null?` <span class="by">· it reads ‘${esc(e.ocr)}’</span>`:""}${e.skip?`<br><span class="by">Not asked of you: ${esc(e.skip)}</span>`:""}`;
    case"held":return`<span class="na">A digit is unclear in the print</span>${e.use!=null?` <span class="by">· suggested ${esc(e.use)}</span>`:""}`;
    case"line":return`<span class="na">${esc(e.what.charAt(0).toUpperCase()+e.what.slice(1))}</span>`;
    case"comment":return`<span class="na">${esc(whoOf(e.by).t||"someone")}</span> <span class="by">· ${esc(e.state_text||"")}</span>`;
    case"unexplained":return`<span class="na">${e.state==="not-found"?"Looked for, not in this copy":"Not looked for yet"}</span>${e.why?` <span class="by">· ${esc(String(e.why).slice(0,160))}</span>`:""}`;
    case"pnote":return`<span class="na">Note on the print</span>${e.by?` <span class="by">· ${esc(whoOf(e.by).t||e.by)}</span>`:""}`;
    case"misprint":return`<span class="na">Misprint kept as printed</span>${e.use!=null&&e.use!==e.value?` <span class="by">· the right figure would be ${esc(e.use)}</span>`:""}`;
    case"placement":return`<span class="na">${esc({missing:"No box",off_page:"Box off the page",suspect:"Box looks wrong",pictures_missing:"Pictures not boxed",pictures_off:"Picture boxes off the ink",unreviewed:"Not reviewed"}[e.fault]||e.fault)}</span>${e.detail&&e.detail.length?` <span class="by">· ${esc(e.detail.slice(0,2).join("; "))}${e.n>2?" …":""}</span>`:""}`}
  return""}
function attReason(e){if(e.kind==="pnote")return e.what;if(e.kind==="unexplained")return e.looked?`Looked at: ${e.looked}`:(e.why||"");if(e.kind==="doubt")return e.what+(e.looked?` · An agent looked first: ${e.looked}`:"");if(e.kind==="comment")return`“${e.what}”`;if(e.kind==="held"||e.kind==="misprint")return e.what;return""}
function attMeanwhile(e){if(e.kind!=="doubt"||(e.use==null&&!e.decision))return"";
  const now=e.held_now!=null?String(e.held_now):"",use=e.use!=null?String(e.use):"";
  const say=now&&(e.kept||use===now)?`keeps <b>${esc(now)}</b>`:now?`holds <b>${esc(now)}</b>${use?`, suggested <b>${esc(use)}</b>`:""}`:use?`suggested <b>${esc(use)}</b>`:"";
  return`<div class="mw">Meanwhile ${say}${e.decision?`: ${esc(e.decision)}`:""}</div>`}
/* a crop of the place on the scan (the /img?box= crops the figure's card uses), the place outlined, the kind's mark in its corner */
/* beside the tag: where one is in the strip, previous and next still to check, and the ones decided here (shown on asking) */
function attNav(){const v=attV(),all=attList();if(!attEntries().length&&!attDoneHere().length&&!attForInfo().length)return"";
  const l=v==="check"?all.filter(e=>attOpen(e)||e.key===S.attCur):attViewList(v),open=v==="check"?all.filter(attOpen):l,at=l.findIndex(e=>e.key===S.attCur);
  const b=(d,ic,lab,k)=>`<button type="button" data-an="${d}" aria-label="${lab}" data-tip="${lab}  <kbd>${k}</kbd>"${open.length?"":" disabled"}>${licon(ic)}</button>`;
  return`<span class="anav"><span class="pos"><i style="min-width:${String(l.length).length}ch">${at>=0?at+1:"–"}</i> of ${l.length}</span>${b(-1,"chevron-left","Previous",",")}${b(1,"chevron-right","Next",".")}</span>`}
/* the views as tabs in the tag: the one shown, and the others when they hold something */
function attTabs(){const v=attV();return`<span class="atabs" role="tablist">${ATTV.map(([k,n,tip])=>{const c=attViewList(k).length;if(k!=="check"&&!c)return"";
  return`<button type="button" role="tab" class="${k===v?"on":""}" aria-selected="${k===v}" data-av="${k}" data-tip="${esc(tip)}  <kbd>d</kbd> <kbd>D</kbd>">${n}<b>${c}</b></button>`}).join("")}</span>`}
function attCrop(e){const b=e.box;if(!b||!S.pv)return`<span class="cr nobox">${amark(e.kind)}no place</span>`;
  const W=132,H=54,pw=S.pv.width_pt,ph=S.pv.height_pt;
  let bw=Math.max(b[2]-b[0],4),bh=Math.max(b[3]-b[1],3),cx=(b[0]+b[2])/2,cy=(b[1]+b[3])/2;
  if(e.kind==="line"||bw*pw/(bh*ph)>6){cx=b[0]+Math.min(bw,bh*ph/pw*5)/2;bw=Math.min(bw,bh*ph/pw*5)}   /* a long line: its start */
  /* the crop: the place with some print around it, in the crop's proportions */
  let cw=Math.max(bw*1.8,bw+30),chh=cw*(H/W)*(pw/ph);if(chh<bh*2.2){chh=bh*2.2;cw=chh*(W/H)*(ph/pw)}
  const x0=Math.max(0,Math.min(1000-cw,cx-cw/2)),y0=Math.max(0,Math.min(1000-chh,cy-chh/2)),cb=[x0,y0,Math.min(1000,x0+cw),Math.min(1000,y0+chh)].map(v=>Math.round(v*10)/10);
  const k=W/(cb[2]-cb[0]),dpi=Math.min(300,Math.max(100,Math.round(W*(devicePixelRatio||1)*1.3/((cb[2]-cb[0])/1000*pw/72)/25)*25));
  const u=`/img?slug=${encodeURIComponent(S.slug)}&page=${S.page}&box=${cb.join(",")}&dpi=${dpi}`;
  const fx=(b[0]-cb[0])*k,fy=(b[1]-cb[1])*k*ph/pw*(1),fw=(b[2]-b[0])*k,fh=(b[3]-b[1])*k*ph/pw;
  return`<span class="cr"><img loading="lazy" alt="" src="${u}" style="left:0;top:0;width:${W}px;height:${Math.round((cb[3]-cb[1])*k*ph/pw)}px">${e.kind==="line"?"":`<i style="left:${fx.toFixed(1)}px;top:${fy.toFixed(1)}px;width:${Math.max(3,fw).toFixed(1)}px;height:${Math.max(3,fh).toFixed(1)}px"></i>`}${amark(e.kind)}</span>`}
/* compact: the entry is its crop, the value and two or three words; who raised it, why and what is kept meanwhile are in its hover
   card (and in the figure's card when it is opened) */
/* why a figure the OCR reads otherwise is not asked of you (refresh.py's reasons), in a few words */
const backed=e=>e.skip?(/^the sums hold/.test(e.skip)?"sums hold":/^an engine/.test(e.skip)?"another OCR agrees":/^the readers/.test(e.skip)?"readers agree":/^an agent looks first/.test(e.skip)?"agent looks first":String(e.skip).slice(0,22)):"";
function attShort(e){const cap=x=>x?x.charAt(0).toUpperCase()+x.slice(1):"";
  if(e._conf&&e.working!=null&&e.working!=="")return`agent: ${e.working}`;   /* to confirm: the value the agent gives, first */
  switch(e.kind){
    case"doubt":return cap(String(e.nature||"doubted").split(/[;(]/)[0].replace(/^a /i,"").replace(/ (in the book|on the scan|in the print)$/i,"").trim());
    case"figure":return backed(e)||(e.ocr!=null?`OCR: ${e.ocr}`:"OCR differs");
    case"held":return e.use!=null?`maybe ${e.use}`:"unclear digit";
    case"line":return tipPlain(attWhere(e)).replace(/[.…·_\s]{3,}/g," ").replace(/^[‘'"]|[’'"]$/g,"").slice(0,24);
    case"comment":return String(e.what||"").slice(0,28);
    case"misprint":return e.use!=null&&e.use!==e.value?`should be ${e.use}`:"kept as printed";
    case"pnote":return String(e.what||"").slice(0,28);
    case"placement":return({missing:"no box",off_page:"off the page",suspect:"box looks wrong",pictures_missing:"picture not boxed",pictures_off:"picture box off",unreviewed:"not reviewed"})[e.fault]||e.fault}
  return""}
function attTip(e){const r=attReason(e);
  return`<div class="atip"><div class="w">${attWhere(e)}</div>${e.element?`<div class="e">${esc(attElName(e))}</div>`:""}<div class="y">${attWhy(e)}</div>${e.waits_why?`<div class="r"><b>${e.waits_on==="person"?(e._conf?"An agent proposes a value":"Waits for you"):e.waits_on==="agent"?"Waits on an agent":"Nobody is asked"}</b>: ${esc(e.waits_why)}</div>`:""}${r?`<div class="r">${esc(r)}</div>`:""}${attMeanwhile(e)}</div>`}
function attEnt(e,i){const pend=attPending(e),v=e.value!=null&&e.value!==""&&e.kind!=="comment"&&e.kind!=="line"&&String(e.value).length<=14?String(e.value):"";
  return`<button type="button" class="ent${pend||e._done?" pend":""}${e.key===S.attCur?" cur":""}" data-ak="${esc(e.key)}" data-tip="${esc(attTip(e))}" aria-label="${esc(AK[e.kind].one)}: ${esc(tipPlain(attWhere(e)))}">${attCrop(e)}
    <span class="cap">${v?`<b class="v">${esc(v)}</b>`:""}<span class="sh">${esc(attShort(e))}</span>${(e._also||[]).length?`<span class="also">${e._also.map(x=>`<span data-tip="${esc(attTip(x))}">${amark(x.kind)}</span>`).join("")}</span>`:""}</span></button>`}
function attElName(e){const el=S.pv&&e.ref&&S.pv.elements.find(x=>x.ref===e.ref);return el?elName(el):e.element||""}
function attGroup(k,list){const shut=S.attShut.has(k),more=S.attMore.has(k),cap=8,shown=more?list:list.slice(0,cap);
  return`<div class="grp${shut?" shut":""}" data-g="${k}"><button type="button" class="gh" data-ag="${k}" data-tip="${esc(AK[k].means)}" aria-expanded="${!shut}">${amark(AK[k].mark||k)}<b>${esc(AK[k].name)}</b><span class="n">${list.length}</span><span class="m"></span><span class="chev">${licon("chevron-down")}</span></button>
    <div class="ents">${shown.map(attEnt).join("")}${list.length>cap?`<button type="button" class="amore" data-amore="${k}">${more?"Show fewer":`Show all ${list.length}`}</button>`:""}</div></div>`}
/* the carousel's entries in its order: one a place, the kinds that are switched on; `done`: also those decided here in this sitting */
function attList(done){const es=attEntries(),first=new Map();
  for(const e of es){e._also=null;e._dup=false;const p=e.ref&&e.row&&e.col?e.ref+"|"+e.row+"|"+e.col:null;if(!p)continue;const f=first.get(p);if(!f){first.set(p,e);e._also=[]}else{f._also.push(e);e._dup=true}}
  const l=AK_MAIN.filter(k=>!S.attShut.has(k)).flatMap(k=>es.filter(e=>e.kind===k)).filter(e=>!e._dup&&!e._wait&&!e._info);   /* one list for the reviewer: an entry an agent proposes a value for is in it, with that value on it */
  if(!done)return l;const have=new Set(l.map(e=>e.key));return l.concat(attDoneHere().filter(e=>!have.has(e.key)))}
/* the strip has three views: what is to check, what waits for an agent (handed over with a comment), what was decided */
const ATTV=[["check","To check","What waits for you on this page. Where an agent looked and proposes a value, the entry shows it with its reason: accept it or change it"],["print","In the print","What the book itself prints wrong or against itself, kept as printed with a note: a total that is not the sum of its lines, a figure that contradicts another. Nothing to decide: it is the record of where the print disagrees with itself"],["rest","Restored","What the print does not show and other print settles (a sum that closes one way, the same words printed elsewhere): restored by an agent, checked by dig-a; or read at the print by a reviewer who chose the value. For information: nothing to decide"],["info","OCR differs","Figures the OCR reads otherwise. Never asked of you by themselves: an agent looks first (the readers on a close crop, the sums), and what it cannot settle comes to you as a doubt. Each entry says where it stands: the sums hold with the table's value, another OCR engine or the readers on a close crop read it, or an agent has not looked yet. Listed so that nothing is hidden; open one to look anyway"],["wait","Waiting","Handed to an agent with a comment, or a comment with no answer yet: nothing for you to do until it is answered; it comes back to the things to check then"],["done","Decided","What a person already decided on this page"]];
function attWaitList(){const seen=new Set(),es=attEntries().filter(e=>e._wait);
  return es.filter(e=>e.kind==="comment").concat(es.filter(e=>e.kind!=="comment")).filter(e=>{const p=e.ref+"|"+(e.row||"")+"|"+(e.col||"");if(seen.has(p))return false;seen.add(p);return true})}
const attRestored=()=>{const a=S.att&&S.att.page===S.page?S.att:null,seen=new Set();   /* one a cell: its doubts were restored together */
  return(a&&a.restored||[]).filter(e=>{const p=e.ref+"|"+e.row+"|"+e.col;if(seen.has(p))return false;seen.add(p);return true})};
const attInformed=()=>{const a=S.att&&S.att.page===S.page?S.att:null;return a&&a.for_information||[]};
const attForInfo=()=>attRestored().concat(attInformed());   /* for information: nothing waits in them, and they can be opened like any entry */
const attInPrint=()=>attEntries().filter(e=>e.kind==="misprint"||e.kind==="pnote");
const attConfList=()=>{const seen=new Set();return attEntries().filter(e=>e._conf&&!e._wait&&!S.attShut.has(e.kind)&&attOpen(e)).filter(e=>{const p=e.ref+"|"+(e.row||"")+"|"+(e.col||"");if(seen.has(p))return false;seen.add(p);return true})};
const attViewList=v=>v==="conf"?attConfList():v==="done"?attDoneHere():v==="wait"?attWaitList():v==="rest"?attRestored():v==="info"?attInformed():v==="print"?attInPrint():attList().filter(attOpen);
const attV=()=>S.attV&&S.attV!=="check"&&S.attV!=="conf"&&attViewList(S.attV).length?S.attV:"check";
/* the list a decision is taken in and stepped through */
const attWorkList=()=>attList();
/* the pages of the book that hold something to check, in page order: stepping past the last thing on a page goes on to the next of them */
function attOtherPage(d){const ps=(S.book&&S.book.pages||[]).filter(p=>p.chk>0&&p.pdf!==S.page),nx=d>0?ps.find(p=>p.pdf>S.page):ps.slice().reverse().find(p=>p.pdf<S.page);
  if(!nx){status(S.book&&(!S.book.chk||!S.book.chk.done)?"Still counting what is to check in this book: try again in a moment":d>0?"Nothing more to check after this page":"Nothing to check before this page");return false}
  S.attLand=d>0?"first":"last";openPage(nx.pdf);status(`On to pdf ${nx.pdf}: ${nx.chk} to check`);return true}
const attDoneHere=()=>{const a=S.att&&S.att.page===S.page?S.att:null,seen=new Set(),srv=(a&&a.decided||[]).map(e=>({...e,_done:true})).filter(e=>{const p=e.ref+"|"+e.row+"|"+e.col;if(seen.has(p))return false;seen.add(p);return true}),have=new Set(srv.map(e=>e.key));   /* one a figure: its doubts were decided together */
  return srv.concat([...(S.attDoneE||new Map()).values()].filter(e=>e._slug===S.slug&&e._page===S.page&&!have.has(e.key)))};
const attOpen=e=>!attPending(e)&&!e._done&&!(S.attDoneE&&S.attDoneE.has(e.key));
/* a decision taken back, or one the server refused: the figure is to check again */
function attUndecide(ref,key){if(!S.attDoneE)return;for(const[k,e]of S.attDoneE)if(e.ref===ref&&e.row+"|"+e.col===key)S.attDoneE.delete(k)}
/* previous / next still to check on the page, from the one in hand; it does not go round: at an end it says so */
/* is the entry in hand showing (its card open)? Closed with Esc or ✕, a step first opens it again: with one thing left to check, the
   keys would otherwise do nothing */
function attShowing(){const k=S.attCur,e=k&&(attEntries().find(x=>x.key===k)||attDoneHere().find(x=>x.key===k)||attForInfo().find(x=>x.key===k));if(!e)return true;
  if(performance.now()-(S.attGoAt||0)<1500)return true;        /* on its way there (the scan is still moving, the card not up yet): a quick second press moves on */
  if(S.focus&&S.focus.id==="att:"+k)return true;
  return!!(e.row&&e.col&&S.selCell===e.row+"|"+e.col&&S.focusOff!==S.selCell)}   /* picked and not closed (its card is hidden only while the scan moves) */
/* a doubt on a line or a whole table, settled by the reader: looked at the print, right as it stands. Written at once (no figure
   changes, so there is nothing to take back but the doubt itself, which an agent or a comment can raise again) */
async function lineAnswer(answer){const f=S.focus,c=f&&f.card;if(!c||!c.line)return;
  try{await post("/api/settle",{slug:S.slug,page:S.page,line:c.line,answer,by:noteBy()})}catch(err){toast(`Not recorded: ${err.message}`);return}
  toast(answer==="held"?"Recorded: the table holds it already":"Recorded: not part of a table");
  const l=attWorkList(),at=l.findIndex(e=>e.key===c.key),e=l[at];if(e)(S.attDoneE=S.attDoneE||new Map()).set(e.key,{...e,_done:true,_slug:S.slug,_page:S.page});
  focusClear();attSoon();const nx=at>=0&&(l.slice(at+1).find(attOpen)||l.slice(0,at).find(attOpen));
  if(nx){S.attCur=nx.key;attRender();attGo(nx.key).catch(err=>status(err.message,"new"))}else{S.attCur=null;attRender();status("Everything on this page is decided")}}
async function lineSettle(){const f=S.focus,c=f&&f.card;if(!c||!c.issue)return;
  let res=null;try{res=await post("/api/settle",{slug:S.slug,ref:c.ref,issue:c.issue,action:"as_printed",by:noteBy()})}catch(err){toast(`Not recorded: ${err.message}`);return}
  const l=attWorkList(),at=l.findIndex(e=>e.key===c.key),e=l[at];if(e)(S.attDoneE=S.attDoneE||new Map()).set(e.key,{...e,_done:true,_slug:S.slug,_page:S.page});
  if(res&&res.pending)toast("Recorded under your name. It comes into the book at the next publish",{label:"Take back",run:async()=>unsettle(res.wid,c.ref)});else toast("Settled: right as printed");focusClear();if(S.ref===c.ref)reloadAfterWrite(c.ref);else attSoon();
  const nx=at>=0&&(l.slice(at+1).find(attOpen)||l.slice(0,at).find(attOpen));
  if(nx){S.attCur=nx.key;attRender();attGo(nx.key).catch(err=>status(err.message,"new"))}else{S.attCur=null;attRender();status("Everything on this page is decided")}}
/* between what is still to check, what waits and what was decided (the tabs in the tag, and the key d) */
function attSwitch(to,back){const ks=ATTV.map(x=>x[0]).filter(k=>k==="check"||attViewList(k).length),v=attV();
  if(!to){if(ks.length<2){status("Nothing is waiting or decided on this page yet");return}to=ks[(ks.indexOf(v)+(back?ks.length-1:1))%ks.length]}
  if(to===v)return;S.attV=to;S.attCur=null;attRender();const en=document.querySelector("#att .car .ents");if(en)en.scrollLeft=0;
  status({check:"Showing what is still to check",conf:"Showing an agent's working values: confirm or change each",wait:"Showing what waits for an agent",done:"Showing what was decided on this page",rest:"Showing what was restored from evidence",info:"Showing figures the OCR reads otherwise that something backs",print:"Showing where the print disagrees with itself"}[to])}
function attStep(d){if(!attShowing()){attGo(S.attCur).catch(err=>status(err.message,"new"));return}
  if(attV()!=="check"){const l=attViewList(attV());if(!l.length)return;const at=l.findIndex(e=>e.key===S.attCur),nx=at<0?(d>0?l[0]:l[l.length-1]):l[(at+d+l.length)%l.length];   /* these go round: they are for looking at, in any order */
    attGo(nx.key).catch(err=>status(err.message,"new"));return}
  const l=attList(),open=l.filter(attOpen);
  if(!open.length){attOtherPage(d);return}
  const at=l.findIndex(e=>e.key===S.attCur);let nx=null;
  if(at<0)nx=d>0?open[0]:open[open.length-1];
  else for(let i=at+d;i>=0&&i<l.length&&!nx;i+=d)if(attOpen(l[i]))nx=l[i];
  if(!nx){   /* past the last (or before the first): it goes round, as the other views of the strip do, and says so */
    if(attOtherPage(d))return;
    nx=d>0?open[0]:open[open.length-1];
    if(nx.key===S.attCur){status("This is the only thing to check on this page");return}
    status(d>0?"Back at the first thing to check on this page":"On to the last thing to check on this page")}
  attGo(nx.key).catch(err=>status(err.message,"new"))}
/* a figure was decided: it leaves the strip (kept for "done" while the page is open), and the next one still to check opens:
   the next after it, else the first before it; when none is left the card shuts and nothing else opens */
function attDecided(ref,key){const l=attWorkList(),at=l.findIndex(e=>e.ref===ref&&e.row+"|"+e.col===key);
  if(at<0){renderCells();crossPreview();return}
  const e=l[at];(S.attDoneE=S.attDoneE||new Map()).set(e.key,{...e,_done:true,_slug:S.slug,_page:S.page});
  const nx=l.slice(at+1).find(attOpen)||l.slice(0,at).find(attOpen);
  if(nx){S.attCur=nx.key;attRender();attGo(nx.key).catch(err=>status(err.message,"new"));return}   /* the strip and its counts at once, then the next one */
  S.attCur=null;if(S.selCell){S.focusOff=S.selCell;S.selCell=null}renderCells();crossPreview();attRender();
  if(!attOtherPage(1))status("Everything on this page is decided, and nothing is left to check after it")}
function attCurMark(){const en=document.querySelector("#att .car .ents");document.querySelectorAll("#att .ent.cur").forEach(x=>x.classList.remove("cur"));
  const b=S.attCur&&en&&en.querySelector(`.ent[data-ak="${CSS.escape(S.attCur)}"]`);if(!b)return;b.classList.add("cur");
  const l=b.offsetLeft-en.offsetLeft;if(l<en.scrollLeft+30||l+b.offsetWidth>en.scrollLeft+en.clientWidth-30)en.scrollTo({left:Math.max(0,l-en.clientWidth/2+b.offsetWidth/2),behavior:"smooth"})}
function attRender(){const box=$("#att");attMarks();if(!box)return;box.classList.toggle("shut",!!S.attTrayShut);scanEdge();const a=S.att;
  if(!a||a.page!==S.page){box.innerHTML=S.attP&&!a?`<div class="att"><div class="pl"><i></i>looking for what needs attention …</div></div>`:"";return}
  const es=attEntries(),by=k=>es.filter(e=>e.kind===k&&!(AK_MAIN.includes(k)&&(e._wait||e._info)));   /* the kind buttons count what To check counts */
  const main=AK_MAIN.filter(k=>by(k).length),info=AK_INFO.filter(k=>by(k).length),tot=attList().filter(attOpen).length;   /* what waits for the reader now */
  const d=a.done||{},dn=(d.doubt||0)+(d.figure||0)+(d.comment||0);
  const dtip=[d.doubt?`${d.doubt} doubt${d.doubt===1?"":"s"} settled`:"",d.figure?`${d.figure} figure${d.figure===1?"":"s"} checked against the print`:"",d.comment?`${d.comment} comment${d.comment===1?"":"s"} closed`:""].filter(Boolean).join(", ");
  let h=`<div class="att" role="region" aria-label="needs attention on this page"><div class="shd">${attTabs()}${attNav()}</div>`;
  const cv=a.coverage||{};
  if(!tot&&!attWaitList().length&&!attDoneHere().length&&!attForInfo().length)h+=`<div class="none">${licon("circle-check")}<span>No open doubt, figure to check, unclear digit${cv.available===false?"":", line left out"} or open comment.${cv.available===false?` <span class="dim">Lines left out cannot be told here: ${esc(cv.why||"no coverage for this page")}.</span>`:""}</span></div>`;
  /* everything to check as tiles in balanced rows (never a row with one tile under a full one), three rows at most, then the rest on asking */
  /* one tile a place: a figure that is doubted, commented on and a kept misprint is one figure, shown once with a mark for each */
  const place=e=>e.ref&&e.row&&e.col?e.ref+"|"+e.row+"|"+e.col:null,first=new Map();
  for(const e of es){e._also=null;e._dup=false;const p=place(e);if(!p)continue;const f=first.get(p);if(!f){first.set(p,e);e._also=[]}else{f._also.push(e);e._dup=true}}
  if(attEntries().length||attDoneHere().length||attForInfo().length){const list=attViewList(attV());
    h+=`<div class="kinds">${main.map(k=>`<button type="button" class="kd${S.attShut.has(k)?" off":""}" data-ag="${k}" aria-pressed="${!S.attShut.has(k)}" data-tip="${esc(AK[k].means)}">${amark(k)}<span>${by(k).length} ${esc(by(k).length===1?AK[k].one:AK[k].name.toLowerCase())}</span></button>`).join("")}</div>
      <div class="car"><button type="button" class="cv prev" data-car="-1" aria-label="earlier">${licon("chevron-left")}</button><div class="ents">${list.map(attEnt).join("")}</div><button type="button" class="cv next" data-car="1" aria-label="more">${licon("chevron-right")}</button></div>`}
  const plWait=a.placement&&!S.attPl;
  const infoK=info.filter(k=>by(k).some(e=>!e._dup)),cw=es.filter(e=>e.kind==="comment"&&e._wait);
  if(infoK.length||plWait||cw.length)h+=`<div class="quiet"><div class="qh">For information</div>${cw.length?attGroup("cwait",cw):""}${infoK.map(k=>attGroup(k,by(k).filter(e=>!e._dup))).join("")}${plWait?`<div class="pl"><i></i>checking the boxes …</div>`:""}</div>`;
  const keep=box.querySelector(".car .ents"),sl=keep?keep.scrollLeft:0;
  box.innerHTML=h+`</div>`;box.querySelectorAll(".cr img").forEach(im=>im.onerror=()=>im.remove());
  if(window.DIGA_STATIC)box.querySelectorAll(".cr img").forEach(im=>{const u=im.getAttribute("src");im.removeAttribute("src");im.src=u});   /* the published site cuts a crop from the page image when src is set */
  const car=box.querySelector(".car");if(car){const en=car.querySelector(".ents"),upd=()=>{car.classList.toggle("atstart",en.scrollLeft<4);car.classList.toggle("atend",en.scrollLeft+en.clientWidth>en.scrollWidth-4)};
    en.scrollLeft=sl;en.addEventListener("scroll",upd,{passive:true});requestAnimationFrame(upd);setTimeout(upd,400);
    en.addEventListener("wheel",ev=>{if(Math.abs(ev.deltaY)>Math.abs(ev.deltaX)&&en.scrollWidth>en.clientWidth){en.scrollLeft+=ev.deltaY;ev.preventDefault()}},{passive:false});   /* the wheel moves the strip along */
    car.querySelectorAll(".cv").forEach(b=>b.onclick=ev=>{ev.stopPropagation();en.scrollBy({left:+b.dataset.car*Math.max(140,en.clientWidth*.8),behavior:"smooth"})})}
  attCurMark();
  const pmw=()=>{const pm=document.querySelector("#tabPg .s-parts .pmap svg");if(pm&&pm.getBoundingClientRect().width)document.documentElement.style.setProperty("--pmapW",Math.round(pm.getBoundingClientRect().width)+"px")};pmw();setTimeout(pmw,600)}
/* the marks on the scan: one per entry at its place (top-right corner; a line's at its start), several at one place side by side */
function attMarks(){let L=$("#attl");if(!L){L=document.createElement("div");L.id="attl";stage.appendChild(L)}L.innerHTML="";
  if(!S.att||S.att.page!==S.page)return;const seen=new Map();
  for(const e of attEntries()){if(!e.box||attPending(e))continue;if(AK[e.kind].info&&S.attShut.has(e.kind))continue;   /* a shut quiet group: no marks */
    const b=e.box,line=e.kind==="line",k=(line?"l":"")+Math.round(b[2])+","+Math.round(b[1]),n=seen.get(k)||0;seen.set(k,n+1);
    if(e._info&&e.kind!=="misprint"&&e.kind!=="pnote")continue;   /* waits on nobody and is not a note on the print: no mark */
    const m=document.createElement("i");m.className=`am k-${e.kind}${e._conf?" conf":e._wait?" wait":e._info?" info":""}`;m.dataset.ak=e.key;
    Object.assign(m.style,line?{left:b[0]/10+"%",top:(b[1]+b[3])/20+"%",marginTop:n*8+"px"}:{left:b[2]/10+"%",top:b[1]/10+"%",marginLeft:n*15+"px"});
    m.dataset.tip=attTip(e);L.appendChild(m)}}
function attTip(e){const lab=tipPlain(attWhere(e));
  const rows=[];if(e.kind==="doubt"){if(e.who)rows.push(["","raised by",esc(e.who)]);if(e.use!=null||e.decision)rows.push(["","meanwhile",esc(tipPlain(attMeanwhile(e)).replace(/^Meanwhile /,""))])}
  return(tcard({v:esc(AK[e.kind].one.charAt(0).toUpperCase()+AK[e.kind].one.slice(1)),mono:false,sub:esc(lab+(e.element?" · "+attElName(e):"")),
    rows:[["",tipPlain(attWhy(e)).split(" · ")[0],esc(attReason(e)||"")]].filter(r=>r[2]).concat(rows),foot:"Click to go there"}))}
function attHi(key,on,onScan){document.querySelectorAll("#attl .am.hi,#att .ent.hi").forEach(x=>x.classList.remove("hi"));
  if(!on||!key){if(S.focus&&S.focus.hover&&String(S.focus.id).startsWith("hov:att:"))hoverEnd();return}   /* only its own hover ends here */const e=attEntries().find(x=>x.key===key);if(!e)return;
  document.querySelectorAll(`#attl .am[data-ak="${CSS.escape(key)}"],#att .ent[data-ak="${CSS.escape(key)}"]`).forEach(x=>x.classList.add("hi"));
  /* a mark on the scan is already under the pointer: it is lit, the view does not move (moving it took the mark from under the pointer,
     which ended the hover and moved it back, for ever) */
  if(e.box&&!onScan)hoverFocus("hov:att:"+key,[e.box])}
/* go to an entry's place and open what acts on it */
async function attGo(key){let e=attEntries().find(x=>x.key===key)||attDoneHere().find(x=>x.key===key)||attForInfo().find(x=>x.key===key);if(!e)return;S.attCur=key;S.attGoAt=performance.now();attCurMark();S.focusOff=null;   /* going to an entry opens its card, also on a figure whose card was closed a moment ago */const nv=document.querySelector("#att .anav");if(nv)nv.outerHTML=attNav();hoverEnd({back:false});attHi(null);
  const noCell=()=>{if(S.selCell){S.focusOff=S.selCell;S.selCell=null;renderCells();crossPreview()}};   /* not a figure: its card goes */
  if(e.kind==="comment"&&e.ref&&e.row&&!e.col){const d2=attEntries().find(x=>x.kind==="doubt"&&x.ref===e.ref&&x.row===e.row&&!x.col);if(d2)e=d2}   /* the line's doubt carries the comment */
  const say={id:"att:"+key,label:`${AK[e.kind].one}: ${tipPlain(attWhere(e)).slice(0,60)}`,icon:"flag",long:attReason(e)};
  if(e.kind==="comment"&&!(e.ref&&e.row)){if(!S.notes.some(n=>n.id===e.id))await loadNotes();const n=S.notes.find(x=>x.id===e.id);if(!n)return;
    noCell();const onT=(n.targets||[n]).some(t=>(t.ref||n.ref)&&t.row);if(onT)setTab("el");try{await showNote(e.id)}catch(err){}if(!onT){setTab("cm");hlComment(e.id)}return}
  /* a printed line nothing holds: the reviewer says what it is (R123: it had no answer, so it could not be closed) */
  if(e.kind==="line"&&!e.ref){noCell();focusSet({id:"pgline:"+S.page+"/"+e.y,page:S.page,boxes:[e.box],icon:"text-select",label:`printed, not held: ${String(e.text||"").slice(0,60)}`,
    long:e.what||"",...(e.item?{card:{line:e.item,key:e.key}}:{tag:false})});showBox([0,Math.max(0,e.y-60),1000,Math.min(1000,e.y+60)],.02);return}
  if(!e.ref)return;
  if(S.ref!==e.ref)await selectEl(e.ref,{user:true,pan:false});else if(S.pv){const el=S.pv.elements.find(x=>x.ref===e.ref);if(el&&el.item&&S.itemSel!==el.item.id){S.itemSel=el.item.id;renderBoxes()}}
  try{await S.cellsP}catch(err){}if(S.ref!==e.ref)return;setTab("el");
  const C=S.cells&&S.cells.pinned?S.cells:null;
  if(e.kind==="unexplained"){noCell();if(!S.showCells){S.showCells=true}renderCells();
    const bs=(e.cells||[]).map(k=>C&&C.cells.find(c=>cellKey(c)===k)).filter(c=>c&&c.box).map(c=>c.box);
    focusSet({...say,icon:"circle-help",ref:S.ref,page:S.page,cells:e.cells||[],boxes:bs.length?bs:[e.box].filter(Boolean),none:e.what},{pan:false});
    status(`${e.what}${e.why?": "+e.why:""}`);return}
  if(e.kind==="placement"){noCell();if(!S.showCells){S.showCells=true}renderCells();
    const bs=(e.cells||[]).map(k=>C&&C.cells.find(c=>cellKey(c)===k)).filter(c=>c&&c.box).map(c=>c.box);
    focusSet({...say,icon:"square-dashed",ref:S.ref,page:S.page,cells:e.cells||[],boxes:bs.length?bs:[e.box].filter(Boolean),none:e.what},{pan:true});
    status(`${attElName(e)}: ${e.what}${e.detail&&e.detail.length?" ("+e.detail.slice(0,3).join("; ")+")":""}`);return}
  if(e.kind==="line"){noCell();const us=(C&&C.unclaimed)||[],u=us.find(x=>x.key&&x.key===e.lkey)||{boxes:e.box?[e.box]:[],text:e.text,after:e.after};focusSet(lineFocus(u,{id:say.id}),{pan:true});return}
  let col=e.col;if(e.row&&!col&&S.el&&S.el.columns&&S.el.columns.length===1)col=S.el.columns[0].id;   /* a text's line is its one cell */
  const k=e.row&&col?e.row+"|"+col:null;
  if(k&&C&&C.cells.some(c=>cellKey(c)===k&&c.box)){selectCell(k,{scan:true});cellIntoView(k);return}   /* the figure's card */
  /* an entry about one figure opens that figure exactly as a click on it does: the same card, the same label. A mark on a cell and
     the cell are one thing */
  if(k&&C&&C.cells.some(c=>cellKey(c)===k)){selectCell(k,{table:true,scan:true});cellIntoView(k);return}
  noCell();if(k){const t=tdOf(k);if(t)pick(t)}
  if(e.kind==="comment"&&e.ref&&e.row&&!e.col)say.card={ref:e.ref,key:e.key,by:"",meanwhile:"",cms:cmAt(e.ref,e.row,null),note:{ref:e.ref,row:e.row}};   /* a comment on a line with no doubt of its own */
  if(e.kind==="pnote"&&!(e.row&&e.col))say.card={ref:e.ref,key:e.key,by:"",meanwhile:"",pns:[e],cms:[],note:{ref:e.ref,row:e.row||undefined}};   /* a note on a line or the whole table: its own card */
  if(e.kind==="doubt")say.card={pns:col?[]:pnAt(e.ref,e.row,null),waits:e.for_agent?`${e.waits_why?e.waits_why.charAt(0).toUpperCase()+e.waits_why.slice(1):"Raised by a check; no agent has looked at it yet"}. It waits for an agent, and you can settle it too.`:"",cms:col?[]:cmAt(e.ref,e.row,null),issue:!e._done&&!e.done&&!col?e.id:null,ref:e.ref,key:e.key,by:e.who||"",meanwhile:!col&&/^a reviewer takes /.test(e.decision||"")?"":tipPlain(attMeanwhile(e)),   /* a figure's choice once stamped on its line's doubt (fixed): not shown */note:{ref:e.ref,row:e.row||undefined,col:col||undefined}};
  if(e.row){try{await S.rowsP}catch(err){}const f=k?cellFocus(k,say):rowFocus(e.row,say);if(!f.boxes.length&&e.box)f.boxes=[e.box];focusSet(f,{pan:true});return}
  focusSet({...say,ref:S.ref,page:S.page,boxes:[e.box].filter(Boolean),none:"about the whole table or text"},{pan:true})}
document.addEventListener("click",e=>{const t=e.target.closest&&e.target.closest("#att [data-ag],#att [data-amore],#att .ent[data-ak],#attl .am[data-ak]");if(!t)return;
  if(t.dataset.ag){const k=t.dataset.ag;S.attShut.has(k)?S.attShut.delete(k):S.attShut.add(k);attRender();return}
  if(t.dataset.amore){const k=t.dataset.amore;S.attMore.has(k)?S.attMore.delete(k):S.attMore.add(k);attRender();return}
  e.preventDefault();e.stopPropagation();tipHide();attGo(t.dataset.ak).catch(err=>status(err.message,"new"))},true);
for(const ev of ["pointerdown","mousedown"])document.addEventListener(ev,e=>{if(e.target.closest&&e.target.closest("#attl .am"))e.stopPropagation()},true);   /* a mark is not the start of a drag on the scan */
document.addEventListener("mouseover",e=>{const t=e.target.closest&&e.target.closest("#att .ent[data-ak],#attl .am[data-ak]");
  if(t){if(S.attHov!==t.dataset.ak){S.attHov=t.dataset.ak;attHi(t.dataset.ak,true,!!t.closest("#attl"))}}else if(S.attHov){S.attHov=null;attHi(null)}});
$("#tabPg").onclick=e=>{if(e.target.closest("[data-back]")){itemClose();return}
  const tg=e.target.closest(".tgrp[data-go]");if(tg){const id=tg.dataset.go;if((S.treeOpen||[]).includes(id)){const ch=treeChainOf(x=>x.id===id).slice(0,-1);treeGo(ch[ch.length-1]||null)}else treeGo(id);return}
  if(e.target.closest(".items.tree"))hoverEnd({back:false});   /* picked: the view stays where the hover took it */
  const ob=e.target.closest(".topen[data-open]");if(ob){selectEl(ob.dataset.open,{pan:true,user:true});setTab("el");return}   /* the arrow: its table or text opens */
  const ic2=e.target.closest(".itc[data-item]:not(.open)");if(ic2){if(S.itemSel===ic2.dataset.item)itemClose();else itemOpen(ic2.dataset.item);return}   /* picked again: closed */
  const tp=e.target.closest(".items.tree .itpart[data-ref]");if(tp){selectEl(tp.dataset.ref,{pan:true,user:true}).then(()=>{renderPageTab()});return}   /* a part picked: shown on the scan, the tree stays */
  const c=e.target.closest(".ec[data-ref]");if(c&&c.dataset.row){const keep=S.itemSel;selectEl(c.dataset.ref,{pan:true}).then(()=>{S.itemSel=keep;itemToRow(c.dataset.row)});setTab("el");return}   /* rows picked: the table at the first */
  if(c){selectEl(c.dataset.ref,{pan:true,user:true});setTab("el");return}   /* a part picked: its table or text opens */
  const x=e.target.closest(".lo .tx2");if(x)x.classList.toggle("full")};
