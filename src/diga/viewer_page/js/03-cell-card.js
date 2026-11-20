/* when the picked figure's headings or row label are off the scan view, a small piece of the print shows them at the edge */
/* the picked figure as a cross-section of the print: its row label on the left, its column heading on top, the figure where
   they cross (large), and the readings under it. Beside the figure on the scan, never over it. */
function focusLedger(c){const v=String(c.value??""),o=c.story||{},rd=(o.readings||[]).filter(r=>r.value!=null&&r.value!=="");
  const k=cellKey(c),dz=cellDoubts(c);
  const who=r=>r.reader==="vlm"?"the vision model":/^(import|agent|typed)$/.test(r.reader)?"an agent":String(r.says||r.reader||"a second reader");
  const g=new Map(),add=(val,w)=>{val=String(val);if(!g.has(val))g.set(val,[]);g.get(val).push(w)};
  for(const[e,w]of Object.entries(o.ocr||{}))add(w.text,ENGINE[e]||e);for(const[e,w]of cropReads(o))add(w,(ENGINE[e]||e)+" close-up");
  if(!g.size&&c.token)add(c.token,"OCR");
  const bare=x=>String(x).replace(/[\s.,]/g,""),same=x=>String(x).trim().replace(/[\s.,\u202f\u00a0]+/g,"|"),ocrSays=val=>[...g.keys()].some(x=>x===val||bare(x)===bare(val));
  const done=!!c.checked&&!dz.length;
  /* the readings to choose from: what the table holds now, what the other readings (vision model, agents) gave, a value suggested
     or kept meanwhile for a doubt. OCR text only places the boxes, so it is not offered; where it agrees with a reading it says so,
     and a figure the OCR read otherwise says what it read in one quiet line */
  const agree=[...new Set(rd.filter(r=>String(r.value)===v).map(who))];
  const opts=[{v,kind:"table",cap:S.el&&S.el.kind!=="table"?"in the text now":"in the table now",by:agree.length?"read so by "+agree.join(" and "):"",ocr:ocrSays(v)}];
  /* a reading that is the same figure written another way (609 420 for 609.420) is not another choice */
  for(const val of [...new Set(rd.filter(r=>String(r.value)!==v&&same(r.value)!==same(v)).map(r=>String(r.value)))]){const ws=[...new Set(rd.filter(r=>String(r.value)===val).map(who))];
    opts.push({v:val,kind:"alt",cap:ws.join(" and "),ocr:ocrSays(val)})}
  const sg=S.el&&S.el.suggestions&&(S.el.suggestions[k]||(c.col&&isLong(v)&&S.el.suggestions[c.row+"|"]));
  /* a long text (a line, a paragraph) doubted on one character or word: the spot is where the value kept meanwhile sits in it,
     when it sits there once; the readings are shown around it, and "something else" replaces it there */
  let loc=null;
  if(isLong(v))for(const u of [...dz.map(i=>i.use),sg&&sg.value].filter(x=>x!=null&&x!==""&&String(x).length<=12)){const s=String(u),i=v.indexOf(s);
    if(i>=0&&v.indexOf(s,i+1)<0){loc={i,n:s.length,s};break}}
  if(loc)opts[0].kept=true;
  else if(sg&&sg.value!=null&&String(sg.value)!==v&&same(sg.value)!==same(v)&&(/\?/.test(v)||dz.length)&&!opts.some(x=>x.v===String(sg.value)))
    opts.push({v:String(sg.value),kind:"sg",cap:`suggested${sg.by?` by ${whoOf(sg.by).t}`:""}, kept for now`});
  /* figures the agent names in the doubt's own words ("7% of the value gives 282$966"): each is a reading to choose from */
  for(const i of dz)for(const w of i.named||[])if(String(w)!==v&&!opts.some(x=>x.v===String(w)||same(x.v)===same(w)))opts.push({v:String(w),kind:"alt",cap:`named in ${i.by&&/agent|claude/i.test(i.by)?"the agent's":"the doubt's"} note`});
  /* a possible cause of a total that is being looked at (R90): the figure that would close the sum is one of the readings to choose
     from, so the one who sees it in the print picks it with its number */
  {const X=S.xpl&&S.xpl.ref===S.ref?S.xpl:null,si=sumIssue(k),own=si&&si.open&&((si.detail||{}).candidates||[]).find(x=>x.row+"|"+x.col===k&&x.value!=null);
    const w=own?own.value:X&&X.total!==k&&X.want[k];   /* the total itself may be the misread one: then its own closing figure, with or without the list open */
    if(w&&String(w)!==v&&!opts.some(x=>x.v===String(w))){const [tr,tc]=(own?k:X.total).split("|"),trow=S.el.rows.find(r=>r.id===tr);
      opts.push({v:String(w),kind:"alt",cap:own?"would agree with the sum of its lines":`would close the sum of ${trow?String(trow.cells[tc]||"the total"):"the total"}`})}}
  /* a figure: by its look, or because the placing took it for one in this book's own format (a cifrão in '37.867$304', R80) */
  const isFig=(/^[\s\d.,'’\-–—()?]+$/.test(v)||(!!c.status&&c.status!=="text"&&c.status!=="blank"))&&/\d/.test(v),ocrOther=[...g.keys()].filter(x=>!opts.some(p=>p.v===x||bare(p.v)===bare(x)));
  /* the OCR's reading is not offered as a choice (it is most often the wrong one); where it is the reason for the doubt, it marks on the
     figure the characters it reads otherwise, so the one value on the card shows what is in question */
  {const nd=x=>(String(x).match(/\d|\?/g)||[]).length;
   if(dz.length)opts[0].vs=ocrOther.filter(x=>nd(x)===nd(v))}
  const ocrLine=isFig&&OCR_OFF.test(c.status||"")&&ocrOther.length?`<p class="ocrq" data-tip="${esc("What the OCR read here. It only places the boxes; the value comes from the readings. A different OCR word is a reason to look at the print, not a value.")}">The OCR also saw ${ocrOther.slice(0,2).map(x=>`<b>${esc(x)}</b>`).join(" or ")}</p>`:"";
  const quiet=opts.length===1&&!dz.length&&!/\?/.test(v)&&!(S.ocrMap&&S.ocrMap.has(k));   /* a figure to check always asks */
  const fns=(S.el&&S.el.footnotes&&S.el.footnotes[cellKey(c)]||[]).filter(f=>!f.missing),hfs=(S.el&&S.el.header_footnotes||[]).filter(h=>h.cols.includes(c.col)).flatMap(h=>(h.marks||[]).filter(m=>!m.missing));
  const citedFn=new Set(((cellWhy(cellKey(c))||{}).cites||[]).filter(x=>x.kind==="footnote").map(x=>x.ref+"|"+x.row));
  const fnl=[...fns,...hfs].filter((f,i,a)=>a.findIndex(x=>x.ref===f.ref&&x.row===f.row)===i&&!citedFn.has(f.ref+"|"+f.row)).map(f=>`<button class="cite" data-cite="${esc(JSON.stringify({kind:"footnote",ref:f.ref,row:f.row,page:f.page,box:f.box,mark:f.mark,text:f.text}))}">${licon("file-text")}<span><b>Footnote (${esc(f.mark)})</b> ${esc(String(f.text||"").slice(0,160))}</span></button>`).join("");
  /* what this record covers (coverage notes, R55) and the questions answered about it */
  const k0=cellKey(c),rowAns=(S.el&&S.el.answers||[]).filter(a=>(a.cells||[]).includes(k0)||(a.rows||[]).includes(c.row));
  const cov=(S.el&&S.el.coverage&&(S.el.coverage[k0]||S.el.coverage[c.row+"|"+(S.el.columns[0]||{}).id])||[]);
  const covH=cov.length?`<div class="covn">${cov.map(n=>`<p>${licon("map")}<span>${esc(n.text||[n.includes&&"incl. "+n.includes,n.excludes&&"excl. "+n.excludes,n.frontiers&&"frontiers of "+n.frontiers].filter(Boolean).join("; "))}</span></p>`).join("")}</div>`:"";
  const ansH=rowAns.length?`<div class="ansl">${rowAns.map(a=>`<button class="ansb${a.stale?" stale":""}" data-ans="${esc(a.id)}">${licon("search")}<span><b>${esc(a.question)}</b><i>${esc(a.summary||"")}</i></span>${a.stale?`<em>out of date</em>`:""}</button>`).join("")}</div>`:"";
  const gN=c.guessed?`<p class="guessn">Position guessed: no printed words were found for it, so the box is where its row and column cross.</p>`:c.how==="ink"?`<p class="guessn">Boxed on the ink: printed there, but not read by the OCR.</p>`:"";
  /* the choice first (right under the crop), then why it is asked and what else is known about the figure */
  /* a mark or a way of printing with no note found: said on the figure's card, with why and what was looked at */
  const BEC={"not-found":"No explanation found","not-printed":"The book prints no note","not-a-mark":"Not a footnote mark"};
  const lost=(S.el&&S.el.footnotes&&S.el.footnotes[cellKey(c)]||[]).filter(f=>f.missing);
  const val=String(((S.el.rows.find(r=>r.id===c.row)||{}).cells||{})[c.col]||""),conv=((S.el&&S.el.xrefs&&S.el.xrefs[""])||[]).filter(x=>x.kind==="key"&&(x.text==="figures in parentheses"?/^\s*[*†‡§]?\s*\(.*\)\s*$/.test(val):false));
  const nf=(icon,head,why,looked,open)=>`<div class="nfn${open?" open":""}" data-tip="${esc(looked?`Looked at: ${looked}`:"")}">${licon(icon)}<span><b>${esc(head)}</b>${why?` ${esc(why)}`:""}${looked?`<i>${esc(String(looked).slice(0,220))}</i>`:""}</span></div>`;
  const lostH=lost.map(f=>nf("circle-help",`Mark ${f.mark}: ${f.none?(BEC[f.because]||"no note"):"not looked for yet"}`,f.why||"",f.looked||"",!f.none)).join("")
    +conv.map(x=>nf("circle-help",`Parentheses: ${x.status==="none"?(BEC[(x.target||{}).because]||"no explanation"):x.status==="unresolved"?"not looked for yet":"explained"}`,x.why&&x.status!=="unresolved"?x.why:"",(x.target||{}).looked||(x.target||{}).label||"",x.status==="unresolved")).join("");
  /* the card in three parts that keep their place: the decision (the readings to choose from), why it is asked (in a sentence or
     two), and the evidence, one piece at a time in tabs, so the card does not grow downward with every kind of fact about a figure */
  const cms=cmAt(S.ref,c.row,c.col),cids=new Set(cms.map(x=>x.id)),pns=pnAt(S.ref,c.row,c.col);
  const own=dz.filter(i=>{const m=/^comment (c\d+)\b/i.exec(String(i.reason||""));return!(m&&cids.has(m[1]))});
  /* where the value in the table comes from, and who reads it otherwise: a doubt on a figure is read against its origin (who put this
     figure there, how, and whether anyone has checked it on the print since) */
  const prov=(()=>{if(!dz.length&&!/\?/.test(v))return"";const st=o.settled||{},day=t=>t?new Date(t).toLocaleDateString(undefined,{day:"numeric",month:"short"}):"";
    const cor=((S.el&&S.el.corrected&&S.el.corrected[k])||[]).filter(x=>String(x.after)===v).slice(-1)[0];
    const typed=/typed|import|agent/.test((st.says||"")+(st.reader||""));
    const from=cor?`corrected by ${whoOf(cor.by||"").t||"an agent"} on ${day(cor.at)}${cor.seen?` (saw “${plainWords(cor.seen)}”)`:""}`
      :st.how?`${typed?"typed from the scan by an agent":`read by ${st.says||"a reader"}`} on ${day(st.at)}`:"";
    const chk=c.checked?`; checked against the print${c.checked.seen?` (“${plainWords(c.checked.seen)}”)`:""}`:cor?"":"; not checked against the print since";
    /* who reads it otherwise, one line a value: the vision model, an agent, the OCR (its engines and close-ups as one); a piece of the figure is left out */
    const nd=x=>(String(x).match(/\d|\?/g)||[]).length,by=new Map(),put=(val,w)=>{val=String(val);if(val===v||same(val)===same(v)||nd(val)<nd(v))return;if(!by.has(val))by.set(val,new Set());by.get(val).add(w)};
    for(const r of rd)if(r.value!=null&&r.value!=="")put(r.value,who(r));for(const [x] of g)put(x,"the OCR");
    const other=[...by].map(([val,ws])=>`${[...ws].join(" and ")} read${ws.size>1?"":"s"} ${val}`);
    return from?`<p class="cwo" data-tip="${esc(esc(st.reason?`How it was put there: ${plainWords(st.reason)}`:""))}">${licon("history")}<span><b>${esc(v)}</b>: ${esc(from+chk)}.${other.length?` ${esc(other.join("; ").replace(/^./,m=>m.toUpperCase()))}.`:""}</span></p>`:""})();
  const sh=sumHtml(c),why=(own.map(i=>cardWhy(i)).join("")||(sh?"":whyHtml(k)))+prov;
  const deliberation=dz.map(i=>meanwhileHtml(i,v)).join("")+dz.map(i=>{const m=/^comment (c\d+) from (.+?) in the viewer:\s*/i.exec(plainWords(i.reason));
    return m&&i.decision?`<div class="cmw"><p class="cmh">The comment it came from</p><p class="cmq">${esc(plainWords(i.reason).slice(m[0].length))}</p></div>`:""}).join("");
  const xpOn=!!(S.xpl&&S.xpl.ref===S.ref&&S.xpl.keys.includes(k));
  const details=[ocrLine,gN,deliberation,own.length&&!sh?whyHtml(k):"",covH,ansH,fnl?`<div class="cites fnc">${fnl}</div>`:"",lostH].filter(Boolean).join("");
  const talk=pns.map(pnBlock).join("")+cms.map(cmBlock).join("");
  /* the page's own digits stay in view on a figure (the evidence most often wanted); the rest of the evidence (the sum, the details,
     the comments) opens beside the card, in a panel of its own height, so the card never grows past its room (i opens and shuts it) */
  const isNum=isFig||/^[\s\d.,'’$?]*\?[\s\d.,'’$?]*$/.test(v),dg=isNum?dgHtml(c,true):"";
  const si=sh?sumIssue(k):null,sd=si&&si.detail||{},off=si&&sd.printed!=null&&sd.sum!=null?Math.round((sd.printed-sd.sum)*1000)/1000:null;
  const ev=[sh&&{id:"sum",icon:"sigma",word:off?`off ${off>0?"+":"−"}${window.fmtN(Math.abs(off))}`:"the sum",warn:!!off,body:sh},
    details&&{id:"details",icon:"file-text",word:"details",body:details},
    talk&&{id:"comments",icon:"messages-square",word:String(cms.length+pns.length),body:talk}].filter(Boolean);
  S.evid={key:k,secs:ev};
  /* the evidence's buttons sit in the card's head, beside its other buttons: they take no room of their own */
  S.evBar=ev.map(x=>`<button type="button" class="evb${x.warn?" warn":""}${S.evOpen&&S.evAt===x.id?" on":""}" data-ev="${x.id}" aria-label="${esc(x.id)}" data-tip="${esc(esc(x.id==="sum"?`The sum of its lines${off?`: off by ${off>0?"+":"−"}${window.fmtN(Math.abs(off))}`:""}`:x.id==="details"?"What is kept meanwhile, the agent's working, the OCR":"Comments")+"  <kbd>i</kbd>")}">${licon(x.icon)}${x.id==="comments"?`<i>${esc(x.word)}</i>`:""}</button>`).join("");
  const tabsH=dg?`<div class="cdg">${dg}</div>`:"";
  const checked=c.checked&&!done?`<p class="cok">${licon("circle-check")}<span>Checked against the print${c.checked.seen?`: ${esc(c.checked.seen)}`:""}</span></p>`:"";
  return`<div class="cdec">${xplHere(k)}${chooser(c,opts,done,quiet,loc,isFig)}${pendHtml(c)}${checked}</div>${why?`<div class="cwhy">${why}</div>`:""}${tabsH}`}
/* why a figure is asked, in its own words, short: the reason (two lines, the rest on a click), then who asked and the reason's codes
   as quiet words. What was decided meanwhile, and its arithmetic, is in the card's Details */
function cardWhy(i){const ch=i.chips||[],cm=/^comment (c\d+) from (.+?) in the viewer:\s*/i.exec(plainWords(i.reason));
  let who=DOUBT_WHO[i.check]||(ch[0]?`a check (${String(ch[0].label).toLowerCase()})`:"someone");if(cm)who="a comment"+(cm[2]&&cm[2]!=="viewer"?" by "+cm[2]:"");
  /* a doubt raised from a reviewer's comment: what the agent made of it is the sentence; the comment itself is under Details */
  const dec=plainWords(i.decision).trim();let r=cm&&dec?dec:plainWords(i.reason).trim().slice(cm?cm[0].length:0);
  /* the checks' own wording, said plainly: what was read where, against what the table holds */
  {const m=/^(?:two|both|the) engines? reads? '([^']+)' where '([^']+)' is (?:settled|stored|kept)/i.exec(r)||/^the OCR reads? '([^']+)' where '([^']+)'/i.exec(r);
    if(m)r=`The OCR reads ${m[1]} here; the table has ${m[2]}.`}
  const agent=!cm&&dec&&dec!==plainWords(i.reason).trim()?dec.replace(/^(?:meanwhile[:,]?\s*)/i,""):"";
  const wi=cm?"messages-square":i.check==="reviewer"?"user":i.check==="look"||/agent/.test(who)?"bot":/sum/.test(who)?"sigma":i.check==="pin"?"scan-text":"circle-help";
  const wy=ch.filter(c=>c.axis==="why"),ev=ch.filter(c=>c.axis==="evidence");
  const codes=wy.length||ev.length?`<div class="cwc">${wy.length?`<span class="g"></span><div class="cwp" data-tip="What is wrong on the print">${wy.map(c=>rchip(c,true)).join("")}</div>`:""}${ev.length?`<span class="g arr" aria-hidden="true">${licon("chevron-right")}</span><div class="cwe" data-tip="What the value rests on">${ev.map(c=>rchip(c,true)).join("")}</div>`:""}</div>`:"";
  return`<div class="cw">${codes}${r?`<p class="cws" data-tip="${esc("All of it  <kbd>y</kbd>")}">${esc(r.charAt(0).toUpperCase()+r.slice(1))}</p>`:""}${agent?`<p class="cwa">${licon("bot")}<span>${esc(agent.charAt(0).toUpperCase()+agent.slice(1))}</span></p>`:""}<p class="cwm"><span class="cwho">${licon(wi)}<span>${esc(who)}</span></span></p>`+
    (i.settles&&i.settles.length?`<p class="cwok">${licon("circle-check")}<span>Settled by evidence dig-a checked: ${esc(plainWords(i.settles.join("; ")))}</span></p>`:"")+`</div>`}
/* what an open doubt keeps or suggests meanwhile, and the agent's working: set out a clause a line, so arithmetic reads as steps */
function meanwhileHtml(i,v){const use=i.use!=null?plainWords(i.use):"",fromCm=/^comment c\d+ from .+? in the viewer:/i.test(plainWords(i.reason)),dec=fromCm?"":plainWords(i.decision).trim(),r=plainWords(i.reason).trim();
  const d=dec&&dec!==r?(r&&dec.startsWith(r)?dec.slice(r.length).replace(/^[\s;,.:]+/,""):dec):"";if(!use&&!d)return"";
  const steps=d.split(/;\s+|\.\s+(?=[A-Z(])/).map(x=>x.trim()).filter(Boolean);
  return`<div class="cmw"><p class="cmh">${use&&use===String(v)?`Kept meanwhile: <b>${esc(use)}</b>`:use?`Suggested meanwhile: <b>${esc(use)}</b>`:"The agent's working"}</p>${steps.length?`<ol>${steps.map((x,j)=>`<li${j>1?` class="more"`:""}>${esc(x)}</li>`).join("")}</ol>${steps.length>2?`<button type="button" class="lnk cmore" data-tip="All of it  <kbd>y</kbd>">${steps.length-2} more <kbd>y</kbd></button>`:""}`:""}</div>`}
document.addEventListener("click",e=>{const b=e.target.closest&&e.target.closest("#xpC .cmore");if(!b)return;e.preventDefault();e.stopPropagation();allW();requestAnimationFrame(crossPreview)},true);
/* y, or a click on the reason or on "more": all of it, on the card and beside it; again for the short card */
function allW(){const on=!$("#xpC").classList.contains("allw");$("#xpC").classList.toggle("allw",on);$("#xpE").classList.toggle("allw",on)}
/* the evidence beside the card: opened from its bar (on that piece) or with i, shut with i, ✕ or Esc; it stays open from figure to figure */
document.addEventListener("click",e=>{const b=e.target.closest&&e.target.closest("#xpC [data-ev]");if(!b)return;e.preventDefault();e.stopPropagation();
  S.evOpen=!(S.evOpen&&S.evAt===b.dataset.ev);S.evAt=b.dataset.ev;evMark();crossPreview()},true);
function evMark(){document.querySelectorAll("#xpC .xev .evb").forEach(x=>x.classList.toggle("on",!!S.evOpen&&x.dataset.ev===S.evAt))}
document.addEventListener("click",e=>{if(!(e.target.closest&&e.target.closest("#xpE .ex")))return;e.preventDefault();e.stopPropagation();S.evOpen=false;evMark();crossPreview()},true);
for(const ev of ["pointerdown","mousedown","touchstart","pointerup","mouseup","touchend","dblclick","wheel"])$("#xpE").addEventListener(ev,e=>e.stopPropagation());
function evPlace(C,PW,vh,pad){const E=$("#xpE");if(!E)return;const X=S.evid;
  if(!PW||C.hidden||!X||X.key!==S.selCell||!X.secs.length||C.classList.contains("sheet")){E.hidden=true;return}
  if(E._key!==X.key||E._rev!==S.chRev||E._at!==S.evAt){E._key=X.key;E._rev=S.chRev;E._at=S.evAt;
    E.querySelector(".eb").innerHTML=X.secs.map(x=>`<section class="es" data-es="${x.id}"><h4>${licon(x.icon)}<span>${x.id==="sum"?"The sum":x.id==="details"?"Details":"Comments"}</span></h4>${x.body}</section>`).join("");
    requestAnimationFrame(()=>{const t=E.querySelector(`[data-es="${S.evAt}"]`),b=E.querySelector(".eb");if(b)b.scrollTop=t&&t.previousElementSibling?t.offsetTop-b.offsetTop:0})}
  /* the card and its evidence were placed together as one (crossPreview counts both widths): the evidence is right of the card */
  const x=parseFloat(C.style.left),y=parseFloat(C.style.top);
  E.hidden=false;E.style.width=PW+"px";E.style.left=Math.round(x+C.offsetWidth+8)+"px";E.style.top=Math.round(y)+"px";E.style.maxHeight=Math.max(220,vh-y-pad)+"px"}
document.addEventListener("click",e=>{const p=e.target.closest&&e.target.closest("#xpC .cw .cws");if(p){allW();requestAnimationFrame(crossPreview)}});
/* the open comments on a figure or a line, shown on its card: who, where it stands (saved, sent, being worked on, answered), the words,
   and "Send to agents" while it is only saved */
const pnAt=(ref,row,col)=>attEntries().filter(x=>x.kind==="pnote"&&((x.ref===ref&&x.row===row&&(x.col||null)===(col||null))||(x.cells||[]).some(c=>c.ref===ref&&c.row===row&&(c.col||null)===(col||null))));
function pnBlock(x){const w=/agent|claude/i.test(x.by||"")?"an agent":(whoOf(x.by).t||x.by||"someone"),cs=[{ref:x.ref,row:x.row,col:x.col}].concat(x.cells||[]).filter(c=>c.row);
  const cell=c=>`<button type="button" class="pnc" data-pnc="${esc(JSON.stringify({ref:c.ref,row:c.row,col:c.col||null}))}">${esc(c.row+(c.col?" · "+(typeof colHead==="function"&&c.ref===S.ref?colHead(c.col):c.col):""))}</button>`;
  return`<div class="dbt pnb"><div class="dh"><b>In the print: noted by ${esc(w)}</b>${window.FOLIO_STATIC?"":`<button type="button" class="lnk pnx" data-pnx="${x.n}" data-pnr="${esc(x.ref)}" data-tip="Take this note back (it stays in the table's history)">take back</button>`}</div><p class="dr open">${esc(x.what||"")}</p>${cs.length>1?`<p class="pncs">It involves ${cs.map(cell).join(" ")}</p>`:""}</div>`}
document.addEventListener("click",async e=>{const c=e.target.closest&&e.target.closest("[data-pnc]"),x=e.target.closest&&e.target.closest("[data-pnx]");if(!c&&!x)return;e.preventDefault();e.stopPropagation();
  if(c){let t=null;try{t=JSON.parse(c.dataset.pnc)}catch(_){}if(t)showCited({kind:"cell",page:S.page,...t});return}
  x.disabled=true;try{await post("/api/note",{slug:S.slug,ref:x.dataset.pnr,withdraw:+x.dataset.pnx,by:noteBy()});toast("Note taken back");if(S.page)await attLoad(S.page);S.chRev=(S.chRev||0)+1;crossPreview();requestAnimationFrame(focusDraw)}catch(err){toast(err.message);x.disabled=false}},true);
const cmAt=(ref,row,col)=>attEntries().filter(x=>x.kind==="comment"&&x.ref===ref&&x.row===row&&(x.col||null)===(col||null));
function cmBlock(x){const w=whoOf(x.by).t||"someone";
  return`<div class="dbt cmb"><div class="dh"><b>Comment by ${esc(w)}</b><span class="cst">${esc(x.state_text||"")}</span></div><p class="dr">${esc(x.what||"")}</p>${(x.thread||[]).map(a=>`<div class="ans${a.reply?" rep":""}"><b data-tip="${esc(esc(a.by||""))}">${a.reply?"Reply":"Answer"}${a.by?` by ${/agent|claude/i.test(a.by)?"an agent":esc(whoOf(a.by).t||a.by)}`:""}</b><p>${esc(a.text)}</p></div>`).join("")}${window.FOLIO_STATIC?"":x.state==="saved"?`<p class="cma"><button type="button" class="lnk" data-cmsend="${esc(x.id)}">Send to agents</button></p>`:x.answer?`<p class="cma"><button type="button" class="lnk" data-cmclose="${esc(x.id)}" data-tip="You read the answer and it settles your comment  <kbd>q</kbd>">Close it <kbd>q</kbd></button><button type="button" class="lnk" data-cmreply="${esc(x.id)}" data-tip="The answer does not settle it: reply, and it goes back to the agents with the whole thread  <kbd>m</kbd>">Reply <kbd>m</kbd></button></p>`:""}</div>`}
/* an answered comment: closed from its card, or answered back with a new comment on the same place */
document.addEventListener("click",async e=>{const b=e.target.closest&&e.target.closest("[data-cmclose],[data-cmreply]");if(!b)return;e.preventDefault();e.stopPropagation();
  if(b.dataset.cmreply){const x=attEntries().find(y=>y.kind==="comment"&&y.id===b.dataset.cmreply);if(x)openNote({ref:x.ref,row:x.row||undefined,col:x.col||undefined,reply:x.id});return}
  const view=attV(),before=attViewList(view),at=Math.max(0,before.findIndex(y=>y.key===S.attCur));
  b.disabled=true;try{await post("/api/comment/answer",{slug:S.slug,id:b.dataset.cmclose,event:"close",by:noteBy()});await loadNotes();toast("Comment closed");if(S.page)await attLoad(S.page);S.chRev=(S.chRev||0)+1;
    /* on to the next one of the view it was in (the one that took its place in the strip); none left: the card shuts */
    const l=attViewList(attV()),nx=attV()===view?(l[Math.min(at,l.length-1)]||null):l[0]||null;
    if(nx&&nx.key!==S.attCur||nx&&!attShowing())attGo(nx.key).catch(er=>status(er.message,"new"));
    else if(!nx){S.attCur=null;if(S.selCell){S.focusOff=S.selCell;S.selCell=null}focusClear();renderCells();crossPreview();attRender();status("Nothing left to check on this page")}
    else{crossPreview();requestAnimationFrame(focusDraw)}}catch(err){toast(err.message);b.disabled=false}},true);
document.addEventListener("click",async e=>{const b=e.target.closest&&e.target.closest("[data-cmsend]");if(!b)return;e.preventDefault();e.stopPropagation();b.disabled=true;
  try{await post("/api/comment/answer",{slug:S.slug,id:b.dataset.cmsend,event:"send",by:noteBy()});await loadNotes();toast("Comment sent to agents");if(S.page)await attLoad(S.page);S.chRev=(S.chRev||0)+1;crossPreview();requestAnimationFrame(focusDraw)}catch(err){toast(err.message);b.disabled=false}},true);
/* the page's own digits (R84): well-printed samples of 0-9 (and the book's part mark) cut from figures of this page that are sure,
   in the same type, to hold a hard digit against. Shown open on a figure that is doubted, held or read otherwise by the OCR; one
   click away on the others. A sample leads to the figure it was cut from. */
S.dg=null;
function dgLoad(){const slug=S.slug,page=S.page;if(!slug||!page)return;if(S.dg&&S.dg.slug===slug&&S.dg.page===page)return;
  S.dg={slug,page,digits:null};api("/api/digits",{slug,page}).then(j=>{if(S.dg&&S.dg.slug===slug&&S.dg.page===page){S.dg.digits=j.digits||{};S.chRev=(S.chRev||0)+1;crossPreview()}}).catch(()=>{if(S.dg)S.dg.digits={}})}
function dgHtml(c,open){if(!S.pv)return"";dgLoad();const D=S.dg&&S.dg.slug===S.slug&&S.dg.page===S.page?S.dg.digits:null;
  if(D&&!Object.keys(D).length)return"";
  const show=open||S.dgOpen;
  if(!show)return`<p class="dgl"><button type="button" class="lnk" data-dg="open">Compare with this page's digits</button></p>`;
  if(!D)return`<div class="dgs"><p class="dgt">This page's own digits …</p></div>`;
  const pw=S.pv.width_pt,ph=S.pv.height_pt,H=30,chars=["0","1","2","3","4","5","6","7","8","9"].concat(Object.keys(D).filter(k=>!/\d/.test(k))).filter(k=>(D[k]||[]).length);
  const im=(s,ch)=>{const b=s.box,w=Math.max(8,Math.round(H*((b[2]-b[0])*pw)/((b[3]-b[1])*ph)));
    return`<button type="button" class="dgi" data-dgo="${esc(JSON.stringify({ref:s.ref,row:s.row,col:s.col}))}" data-tip="${esc(esc(`‘${ch}’ in ${s.value}, a figure of this page read without doubt. Click to go to it`))}"><img loading="lazy" alt="${esc(ch)}" width="${w}" height="${H}" src="/img?slug=${encodeURIComponent(S.slug)}&page=${S.page}&box=${b.join(",")}&dpi=300"></button>`};
  return`<div class="dgs"><p class="dgt"><span>This page's own digits, from figures read without doubt</span>${open?"":`<button type="button" class="lnk" data-dg="shut">hide</button>`}</p>
    <div class="dgg">${chars.map(ch=>`<div class="dgc"><b>${esc(ch)}</b>${(D[ch]||[]).slice(0,2).map(s=>im(s,ch)).join("")}</div>`).join("")}</div></div>`}
document.addEventListener("click",e=>{const b=e.target.closest&&e.target.closest("#xpC [data-dg],#xpC [data-dgo]");if(!b)return;e.preventDefault();e.stopPropagation();
  if(b.dataset.dg){S.dgOpen=b.dataset.dg==="open";S.chRev=(S.chRev||0)+1;crossPreview();return}
  let t=null;try{t=JSON.parse(b.dataset.dgo)}catch(_){}if(t)showCited({kind:"cell",page:S.page,...t})},true);
/* an open doubt in its own words on the figure's card: who raised it and why, and what is kept meanwhile (the reason text was a tooltip) */
const DOUBT_WHO={reviewer:"a reviewer",look:"an agent",readers:"another reading",sample:"a sample drawn to look at","book-script":"the book's own check",pin:"comparing with the OCR",unclaimed:"the unheld-line check"};
/* words recorded from a command line: a sign escaped for the shell ('14.081\$260') is shown as the sign */
const plainWords=t=>String(t||"").replace(/\\([$`"'!])/g,"$1");
function doubtWords(i,v){const ch=(i.chips||[])[0];let who=DOUBT_WHO[i.check]||(ch?`a check (${String(ch.label).toLowerCase()})`:"someone");
  const use=i.use!=null?plainWords(i.use):"",dec=plainWords(i.decision).trim();let r=plainWords(i.reason).trim();
  const d=dec&&dec!==r?(r&&dec.startsWith(r)?dec.slice(r.length).replace(/^[\s;,.:]+/,""):dec):"";
  const cm=/^comment (c\d+) from (.+?) in the viewer:\s*/i.exec(r);if(cm){who="a comment"+(cm[2]&&cm[2]!=="viewer"?" by "+cm[2]:"");r=r.slice(cm[0].length)}
  /* who, then its reason tags on lines of their own: when they do not fit on one line they break into even lines, never one tag alone */
  const chips=reasonChips(i,true);
  return`<div class="dbt"><div class="dh"><b>${esc(who.charAt(0).toUpperCase()+who.slice(1))}</b></div>${chips?`<p class="dc">${chips}</p>`:""}${r?`<p class="dr">${esc(r)}</p>`:""}`+
    (i.settles&&i.settles.length?`<p class="dm ok">${licon("circle-check")}Settled by evidence, checked by dig-a: ${esc(plainWords(i.settles.join("; ")))}. Not a question for a person.</p>`:"")+
    (use||d?`<p class="dm">Meanwhile ${use&&use===String(v)?`keeps <b>${esc(use)}</b>`:use?`suggested <b>${esc(use)}</b>`:""}${d?`${use?": ":""}${esc(d)}`:""}</p>`:"")+`</div>`}
document.addEventListener("click",e=>{const p=e.target.closest&&e.target.closest("#xpC .dbt .dr");if(p){p.parentElement.classList.toggle("open");requestAnimationFrame(crossPreview)}});
/* a sum check on this figure (a doubt, settled or kept as a misprint): the printed total against the sum of its lines, worked out,
   with the lines that make it marked in the table and on the scan */
/* the agent's own explanation of a figure: how its latest doubt was settled (in the settler's words, else the coded reason's text),
   and the latest note on the cell (a note that withdraws an earlier one is skipped) */
function cellWhy(k){const el=S.el;if(!el)return null;
  const st=[...(el.settled&&el.settled[k]||[])].filter(x=>x.outcome&&x.outcome!=="superseded").sort((a,b)=>String(b.settled_at||b.at||"").localeCompare(String(a.settled_at||a.at||"")))[0];
  const notes=(el.notes&&el.notes[k]||[]).filter(n=>!/^withdraws note/i.test(n.text||"")),note=notes[notes.length-1];
  /* the newest word on it wins: a reason recoded after the settlement replaces the settlement's own note, and its outcome reads from the code */
  const newer=st&&st.reason_text&&String(st.reason_at||"")>String(st.settled_at||"");
  const text=st&&(newer?st.reason_text:(st.settled_note||st.reason_text));
  if(!st&&!note)return null;
  const fa=newer&&(st.why||[]).includes("false-alarm");
  const sl=st&&st.settlements&&st.settlements[st.settlements.length-1];
  const cites=[...((sl&&sl.cites)||(st&&st.cites)||[]),...((note&&note.cites)||[])].filter((c,i,a)=>a.findIndex(x=>JSON.stringify(x)===JSON.stringify(c))===i);
  if(sl&&sl.event==="resettle"){return{outcome:sl.outcome,text:sl.note||st.reason_text||"",by:sl.by,note:note&&note.text,noteBy:note&&note.by,cites}}
  return{cites,outcome:st&&(fa?"not an error":st.outcome),recoded:fa&&st.outcome==="misprint kept",text:text||"",by:st&&(newer?st.reason_by:(st.settled_by||st.by)),note:note&&note.text,noteBy:note&&note.by}}
function whyHtml(k){const w=cellWhy(k);if(!w)return"";const who=b=>esc(whoOf(b||"").t||"an agent");
  const out=w.outcome==="not an error"?"Not an error":w.outcome==="misprint kept"?"Kept as printed: a slip in the book":w.outcome==="as printed"?"Checked: as printed":w.outcome?esc(String(w.outcome)):"";
  const same=w.note&&w.text&&w.text.slice(0,60)===w.note.slice(0,60);
  const cs=(w.cites||[]).filter(c=>!c.missing);
  const cite=c=>`<button class="cite" data-cite="${esc(JSON.stringify(c))}">${licon(c.kind==="footnote"?"file-text":c.kind==="header"?"table-2":"link")}<span>${c.kind==="footnote"?`<b>Footnote${c.mark?` (${esc(c.mark)})`:""}</b> ${esc(String(c.text||"").slice(0,160))}`:c.kind==="header"?`<b>Heading</b> ${esc(c.text||c.label||"")}`:`<b>${esc(c.label||c.kind)}</b>${c.text?` ${esc(String(c.text).slice(0,80))}`:""}${c.page&&c.page!==S.page?` <i>page ${c.page}</i>`:""}`}</span></button>`;
  return`<div class="why">${out?`<p class="o">${licon("circle-check")}${out}<span class="by">${who(w.by)}</span></p>`:""}${w.text?`<p class="t">${esc(plainWords(w.text))}</p>`:""}${w.note&&!same?`<p class="n"><b>Note</b> ${esc(w.note)}</p>`:""}${cs.length?`<div class="cites">${cs.map(cite).join("")}</div>`:""}</div>`}
function sumIssue(k){const el=S.el;if(!el)return null;const all=[...(el.doubts&&el.doubts[k]||[]),...(el.settled&&el.settled[k]||[]),...(el.misprints&&el.misprints[k]?[el.misprints[k]]:[])];
  const l=all.filter(i=>i&&i.detail&&i.detail.sum!=null&&i.detail.printed!=null);
  return l.find(i=>i.open)||l.sort((a,b)=>String(b.at||"").localeCompare(String(a.at||"")))[0]||null}
/* a printed figure as a number: "3 731", "1.020" (thousands), "18,8" (decimal); a dash or text is not one */
function numOf(v){let t=String(v??"").replace(/[\s\u00a0\u202f]/g,"");if(!/\d/.test(t)||/[a-z]/i.test(t))return null;
  /* a book that declares how it prints figures (R80; el.numbers): a part mark splits a figure into parts, each worth `radix` of the
     next ('14.081$260' = 14081 * 1000 + 260); a figure not fully read ('1?2') states no number */
  const F=S.el&&S.el.numbers;if(F){if(/\?/.test(t))return null;
    if((F.parts||[]).some(p=>t.includes(p[0]))){const th=new RegExp("["+(F.thousands||[]).map(x=>"\\"+x).join("")+"]","g");let segs=[t];
      for(const p of F.parts){const last=segs.pop(),i=last.indexOf(p[0]);if(i<0){segs.push(last);continue}segs.push(last.slice(0,i),last.slice(i+p[0].length))}
      const ns=segs.map(s=>(F.thousands||[]).length?s.replace(th,""):s);if(ns.some(s=>!/^-?\d*$/.test(s)))return null;
      let n=Number(ns[0]||0);F.parts.forEach((p,k)=>{if(k+1<ns.length)n=n*p[1]+Number(ns[k+1]||0)});return n}
    if(F.decimal===","){const n=Number(t.replace(/\./g,"").replace(",",".").replace(/[^\d.\-]/g,""));return isFinite(n)?n:null}}
  /* '3,312': thousands in a table that writes thousands with commas, a decimal in one that writes decimals with commas. The table
     says which: a figure with one or two digits after a comma ('12,5') makes the comma its decimal mark; otherwise groups of three are thousands */
  const el=S.el;if(el&&el._commaDec===undefined)el._commaDec=(el.rows||[]).some(r=>Object.values(r.cells||{}).some(x=>/\d,\d{1,2}(?!\d)/.test(String(x||""))));
  if(/^-?\d{1,3}(\.\d{3})+$/.test(t))t=t.replace(/\./g,"");else if(/^-?\d{1,3}(,\d{3})+(\.\d+)?$/.test(t)&&!(el&&el._commaDec))t=t.replace(/,/g,"");else t=t.replace(",",".");const n=Number(t.replace(/[^\d.\-]/g,""));return isFinite(n)?n:null}
const fmtN=window.fmtN=v=>{const F=S.el&&S.el.numbers;
  if(F&&(F.parts||[]).length&&isFinite(Number(v))&&Number.isInteger(Number(v))){   /* written as the book writes it: 14081260 -> 14.081$260 */
    let d=String(Math.abs(Number(v))),tail="";for(const p of [...F.parts].reverse()){const w=String(p[1]-1).length;d=d.padStart(w+1,"0");tail=p[0]+d.slice(-w)+tail;d=d.slice(0,-w).replace(/^0+(?=\d)/,"")}
    return(Number(v)<0?"−":"")+d.replace(/\B(?=(\d{3})+(?!\d))/g,(F.thousands||[" "])[0]||" ")+tail}
  const n=Number(v);if(!isFinite(n))return String(v);const [a,b]=String(Math.abs(n)).split(".");return(n<0?"−":"")+a.replace(/\B(?=(\d{3})+(?!\d))/g," ")+(b?","+b:"")};
function sumHtml(c){const k=cellKey(c);let i=sumIssue(k);markSum(i,c);if(!i)return"";const d0=i.detail,m=d0.members||[];
  /* the sum as the table reads now (a line corrected after the check changes it); the check's own numbers when a line is not a number */
  const cell=(r,col)=>{const row=S.el.rows.find(x=>x.id===r);return row?row.cells[col]:null};
  const across=d0.axis&&d0.axis!=="rows";
  /* a sum found from the recorded totals (checks.block_sums): its lines may stand in another column (member_col), and a quantity
     printed over two columns (sub_col, `radix` of it to one of the main column) adds as one, in the small unit */
  const mc=d0.member_col||c.col,R=d0.radix||0,sc=d0.sub_col,n0=v=>v==null?null:/\?/.test(String(v))?null:/^[\s—–\-.]*$/.test(String(v))?0:numOf(v);
  const two=r=>{const a=n0(cell(r,mc)??""),b=n0(cell(r,sc)??"");return a==null||b==null?null:a*R+b};
  const nums=R?m.map(two):m.map(x=>across?cell(c.row,x):cell(x,mc)).map(n0);
  const pNow=R?(()=>{const a=n0(cell(c.row,c.col)??""),b=n0(cell(c.row,sc)??"");return a==null||b==null?null:a*R+b})():numOf(c.value),live=nums.every(x=>x!=null)&&pNow!=null;
  const fmtN=R?v=>{const n=Math.abs(Math.round(Number(v)));return window.fmtN(Math.floor(n/R))+" + "+(n%R)+"/"+R}:window.fmtN;
  const d={...d0,printed:live?pNow:d0.printed,sum:live?Math.round(nums.reduce((a,b)=>a+b,0)*1000)/1000:d0.sum};
  const diff=Math.round((d.printed-d.sum)*1000)/1000,fixed=live&&!diff&&Math.round((d0.printed-d0.sum)*1000)/1000!==0;
  const lastSet=[...(S.el.settled&&S.el.settled[k]||[])].filter(x=>x.outcome&&x.outcome!=="superseded").sort((a,b)=>String(b.at||"").localeCompare(String(a.at||"")))[0];
  if(lastSet&&!i.open)i={...i,outcome:lastSet.outcome,seen:lastSet.seen};
  const lab=r=>{const row=S.el.rows.find(x=>x.id===r),c0=S.el.columns[0];const v=row&&c0&&row.cells[c0.id];return v?String(v).replace(/(\s*[—–\-.·…_]\s*){3,}/g," ").trim().slice(0,32):cellLabel(r)||r},span=m.length?(across?`${m.length} column${m.length===1?"":"s"}, ${esc(colHead(m[0]))} to ${esc(colHead(m[m.length-1]))}`:`${m.length} line${m.length===1?"":"s"}, ${esc(lab(m[0]))} to ${esc(lab(m[m.length-1]))}${d0.member_col?`, in ${esc(colHead(d0.member_col))}`:""}`):"its lines";
  const how=fixed?"":i.open?"Not settled yet":i.outcome==="misprint kept"?"Kept as printed: the book's own slip":i.outcome==="not an error"?`Settled: not an error${i.seen?` (${esc(String(i.seen).slice(0,140))})`:""}`:i.outcome?"Settled: "+esc(String(i.outcome)):"";
  return`<div class="sumc"><div class="sr"><span class="l">Printed total</span><b>${fmtN(d.printed)}</b></div>
    <div class="sr"><span class="l">Sum of ${span}</span><b>${fmtN(d.sum)}</b></div>
    <div class="sr df${diff?" off":""}"><span class="l">${diff?"Difference":"They agree"}</span><b>${diff?(diff>0?"+":"−")+fmtN(Math.abs(diff)):"0"}</b></div>
    ${fixed?`<p class="ok2s">${licon("circle-check")}It adds up now: a figure was corrected after the check (the sum was ${fmtN(d0.sum)} then)</p>`:diff?explainHtml(d0):""}
    ${i.open?`<p class="sh">Not settled yet</p>`:""}</div>${i.open?"":whyHtml(k)}`}
/* what folio tried to explain the difference (R50): the one likely cause, with a way to look at it; or the few possible ones; or what was tried */
function explainHtml(d){const nice=c=>{if(c.kind==="digit"||c.kind==="length"||c.kind==="swap")return`<b>${esc(lineName(c.row))}</b> as <span class="to">${esc(c.value)}</span> instead of <span class="fr">${esc(c.from)}</span>`;
    return esc(String(c.why||"").replace(/\s*\([a-z]{1,4}_[a-z_]+\)/gi,"").replace(/,\s*[a-z]{1,4}_[a-z_]+\s+as\b/gi," as"))};
  const go=c=>c.row&&c.col?`<button class="lnk xgo" data-cell="${esc(c.row+"|"+c.col)}">Look at it</button>`:"";
  if(d.explain)return`<div class="xpl"><p class="t">${licon("search")}Likely</p><p>${nice(d.explain)}${/^(digit|length|swap)$/.test(d.explain.kind)?` makes the sum agree.`:"."} ${go(d.explain)}</p>${d.explain.kind==="digit"?`<p class="sh">If the print shows <span class="to">${esc(d.explain.value)}</span>, the table misread it; if it shows <span class="fr">${esc(d.explain.from)}</span>, the book itself is off.</p>`:""}</div>`;
  if((d.candidates||[]).length>1)return`<div class="xpl"><p class="t" data-tip="Each line with its own print: the one that shows the other figure is the cause. Step through them on the scan  <kbd>j</kbd> <kbd>J</kbd> · back to this total  <kbd>u</kbd>">${licon("search")}${d.candidates.length} possible causes</p>${d.candidates.map(c=>xplRow(c,nice,go)).join("")}</div>`;
  if((d.tried||[]).length)return`<div class="xpl none"><p class="t">${licon("search")}Nothing explains it</p><p class="sh">Tried: ${d.tried.map(t=>esc(t.label.replace(/\s*\(.*?\)/,""))).join("; ")}.</p></div>`;
  return""}
/* the possible causes of a sum that is off (R90): each line with its own print beside it and the figure that would close the sum,
   its changed characters marked, so the eye picks the one without leaving the total. A click, or j / J, goes to a cause on the scan
   (its card says which total it comes from); u comes back to the total. */
S.xpl=null;   /* {ref, total: key, keys: [row|col], want: {key: value}} while a cause of a total is being looked at */
const xplMark=(a,b)=>{a=String(a);b=String(b);return a.length===b.length?[...b].map((ch,i)=>ch===a[i]?esc(ch):`<mark>${esc(ch)}</mark>`).join(""):esc(b)};
function xplCrop(key){const b=cellBoxOf(key);if(!b||!S.pv)return"";
  const px=Math.max(2,(b[2]-b[0])*.05),py=Math.max(.6,(b[3]-b[1])*.06),bb=[b[0]-px,b[1]-py,b[2]+px,b[3]+py].map(v=>Math.max(0,Math.min(1000,v)).toFixed(1));
  const Hh=26,w=Math.max(20,Math.min(190,Math.round(Hh*((bb[2]-bb[0])*S.pv.width_pt)/((bb[3]-bb[1])*S.pv.height_pt))));
  return`<img loading="lazy" alt="" width="${w}" height="${Hh}" src="/img?slug=${encodeURIComponent(S.slug)}&page=${S.page}&box=${bb.join(",")}&dpi=300">`}
function xplRow(c,nice,go){if(!(c.row&&c.col))return`<p>${nice(c)}</p>`;const k=c.row+"|"+c.col,dig=c.kind==="digit"||c.kind==="length"||c.kind==="swap";
  return`<button type="button" class="xc1 xgo" data-cell="${esc(k)}"${dig?` data-want="${esc(c.value)}"`:""} data-tip="${esc(esc(dig?`If the print shows ${c.value} here, this line is the cause (the table reads ${c.from}). Click to look at it`:"Look at it"))}">
    <span class="n">${k===S.selCell?"This total itself":esc(lineName(c.row))}</span>${xplCrop(k)||`<span class="fr fig">${esc(dig?c.from:"")}</span>`}<span class="to fig">${dig?xplMark(c.from,c.value):nice(c)}</span></button>`}
function xplFrom(b){const all=[...b.closest(".xpl").querySelectorAll(".xgo")],want={};for(const x of all)if(x.dataset.want)want[x.dataset.cell]=x.dataset.want;
  S.xpl={ref:S.ref,total:S.selCell,keys:all.map(x=>x.dataset.cell),want}}
function xplStep(d){const X=S.xpl&&S.xpl.ref===S.ref?S.xpl:null;
  if(!X||(S.selCell!==X.total&&!X.keys.includes(S.selCell))){const f=document.querySelector("#xpC:not([hidden]) .xpl .xgo");if(!f){status("No possible causes are open");return}xplFrom(f)}
  const Y=S.xpl,i=Y.keys.indexOf(S.selCell),n=Y.keys.length,to=i<0?(d>0?0:n-1):i+d;
  if(to<0||to>=n){xplBack();return}selectCell(Y.keys[to],{table:true,scan:true})}
function xplBack(){const X=S.xpl;if(!X||X.ref!==S.ref||S.selCell===X.total){status("Not on a possible cause");return}selectCell(X.total,{table:true,scan:true})}
/* on the card of a cell that is one of the causes being looked at: which total, which place in the list, and the way back */
function xplHere(k){const X=S.xpl;if(!X||X.ref!==S.ref||!X.keys.includes(k)||k===X.total||!S.el)return"";const [tr,tc]=X.total.split("|"),row=S.el.rows.find(r=>r.id===tr),tv=row?row.cells[tc]:"",i=X.keys.indexOf(k);
  return`<div class="xbk"><button type="button" class="lnk" data-xback data-tip="Back to the total  <kbd>u</kbd>">${licon("chevron-left")}Total ${esc(String(tv||""))}</button>
    <span class="w">cause ${i+1} of ${X.keys.length}${X.want[k]?`: <b class="fig">${esc(X.want[k])}</b> here would close the sum`:""}</span>
    <span class="xs"><button type="button" data-xstep="-1" aria-label="previous possible cause" data-tip="Previous possible cause  <kbd>J</kbd>">${licon("chevron-left")}</button><button type="button" data-xstep="1" aria-label="next possible cause" data-tip="Next possible cause  <kbd>j</kbd>">${licon("chevron-right")}</button></span></div>`}
document.addEventListener("click",e=>{const b=e.target.closest&&e.target.closest("#xpC [data-xback],#xpC [data-xstep]");if(!b)return;e.preventDefault();e.stopPropagation();if(b.dataset.xstep)xplStep(+b.dataset.xstep);else xplBack()},true);
const lineName=r=>{const row=S.el&&S.el.rows.find(x=>x.id===r),c0=S.el&&S.el.columns[0];const v=row&&c0&&row.cells[c0.id];return v?String(v).replace(/(\s*[—–\-.·…_]\s*){3,}/g," ").trim().slice(0,40):(cellLabel(r)||r)};
document.addEventListener("click",e=>{const b=e.target.closest&&e.target.closest(".xgo");if(!b)return;e.preventDefault();e.stopPropagation();if(b.closest(".xpl")&&b.classList.contains("xc1"))xplFrom(b);selectCell(b.dataset.cell,{table:true,scan:true})},true);
function markSum(i,c){document.querySelectorAll(".sumx").forEach(x=>x.classList.remove("sumx"));if(!i)return;const d=i.detail;
  for(const m of d.members||[]){const k=d.axis&&d.axis!=="rows"?c.row+"|"+m:m+"|"+c.col;const t=tdOf(k);if(t)t.classList.add("sumx");
    const b=document.querySelector(`#cells .cb[data-cell="${CSS.escape(k)}"]`);if(b)b.classList.add("sumx")}}
/* R48: a reviewer says which value the print shows. One action: a reading clicked (or its number pressed) is confirmed and the next
   figure comes; "something else" is typed and Enter confirms it. The write waits a few seconds so Undo (or z) can take it back */
const isLong=v=>[...String(v??"")].length>18;
/* the doubts on a figure: its own, and on a text (one column) those raised on its line */
function cellDoubts(c){const k=cellKey(c),own=(S.cells&&S.cells.doubts[k])||[];
  const row=S.el&&S.el.columns&&S.el.columns.length===1&&S.el.rowdoubts&&S.el.rowdoubts[c.row]||[];
  return[...own,...row.filter(i=>!own.some(x=>x.id===i.id))]}
/* where a reading differs from the others: those characters marked, the rest plain; a long text shown around them */
function diffHtml(a,others,loc){const A=[...String(a)],m=A.map(()=>false);let gap=-1;
  for(const o of others){const B=[...String(o)];
    if(A.length===B.length){A.forEach((ch,i)=>{if(ch!==B[i])m[i]=true});continue}
    let i=0;while(i<A.length&&i<B.length&&A[i]===B[i])i++;
    let j=0;while(j<A.length-i&&j<B.length-i&&A[A.length-1-j]===B[B.length-1-j])j++;
    if(i<A.length-j)for(let x=i;x<A.length-j;x++)m[x]=true;else gap=i}
  if(loc&&!m.some(Boolean))for(let x=loc.i;x<loc.i+loc.n;x++)m[x]=true;
  let s=0,e=A.length;
  if(A.length>18){const f=m.indexOf(true),l=m.lastIndexOf(true),c0=f>=0?f:gap>=0?gap:0,c1=f>=0?l:c0;s=Math.max(0,c0-7);e=Math.min(A.length,c1+8)}
  let h=s>0?"…":"";for(let x=s;x<e;x++){if(x===gap)h+=`<mark class="gap"></mark>`;h+=m[x]?`<mark>${esc(A[x])}</mark>`:esc(A[x])}
  if(gap===A.length)h+=`<mark class="gap"></mark>`;
  return h+(e<A.length?"…":"")||`<i class="emp">empty</i>`}
function chooser(c,opts,done,quiet,loc,isFig){const k=cellKey(c);if(S.chOpen===k)quiet=false;
  /* online too (R48, R107): a signed-in reviewer's choice is written under their name and comes into the book at the next pull */
  const pend=S.pend&&S.pend.key===k&&S.pend.ref===S.ref?S.pend:null;
  S.chOpts={key:k,ref:S.ref,v:String(c.value??""),opts,loc};
  const act=!quiet,long=opts.some(o=>isLong(o.v));
  const cand=(o,i)=>{let others=opts.filter(x=>x!==o).map(x=>x.v);if(!others.length&&o.vs&&o.vs.length)others=o.vs;
    const meta=[o.cap,o.by,o.kept?"kept for now":"",o.ocr?"the OCR too":""].filter(Boolean).join(" · ");
    const agr=o.kind==="table"&&o.by?o.by:"";
    const one=opts.length===1;
    const word=o.kind==="table"&&one?"as printed":o.kind==="ocr"?"OCR":o.kind==="table"?"current":/sum/.test(o.cap||"")?"sum":/note/.test(o.cap||"")?"note":/vision/.test(o.cap||"")?"vision":/agent|sonnet|opus|claude|haiku/i.test((o.cap||"")+(o.by||""))?"agent":o.kind==="sg"?"suggested":"reading";
    const src=o.kind==="table"&&one?"circle-check":o.kind==="ocr"?"scan-text":o.kind==="table"?(/vision/.test(agr)?"eye":/agent/.test(agr)?"bot":"table-2"):/sum/.test(o.cap||"")?"sigma":/note/.test(o.cap||"")?"file-text":/vision/.test(o.cap||"")?"eye":/agent|sonnet|opus|claude|haiku/i.test((o.cap||"")+(o.by||""))?"bot":o.kind==="sg"?"bookmark":"copy";
    const tag=act?"button":"div",picked=pend&&pend.i===i;
    return`<${tag} class="cand${o.kind==="table"?" now":""}${picked?" picked":""}"${act?` type="button" data-i="${i}" aria-keyshortcuts="${i+1}"`:""} data-tip="${esc(esc(o.kind==="table"?(one?`The print shows this: record it as checked${o.vs&&o.vs.length?`. The marked characters are where the OCR reads otherwise (${o.vs.join(", ")})`:""}`:`The value the table holds now${agr?`, ${agr}`:""}`):`A different reading: ${meta}`))}">
      <span class="v${isFig?" fig":""}">${diffHtml(o.v,others.length?others:[],o.kind==="table"?loc:null)}</span>
      <span class="w">${act&&i<9?`<kbd>${i+1}</kbd>`:""}${licon(src)}<span>${esc(word)}</span>${o.ocr?`<span class="oc" data-tip="The OCR read the same">${licon("scan-text")}</span>`:""}</span></${tag}>`};
  const other=act?`<form class="oth" autocomplete="off"><input class="oin" type="text"${isFig?` inputmode="decimal"`:""} spellcheck="false"
      placeholder="${loc?`Something else for ${esc(loc.s)}…`:"…"}" aria-label="${loc?`what the print shows instead of ${esc(loc.s)}`:"another value, as printed"}"><span class="w" aria-hidden="true"><kbd>e</kbd>${licon("pen-tool")}<span>type it</span></span><button type="submit" class="go" aria-label="confirm what you typed" data-tip="Confirm  <kbd>Enter</kbd>">${licon("chevron-right")}</button></form>`:"";
  const W=402,L=Math.max(1,...opts.map(o=>[...String(o.v)].length)),need=L*12.6+26,n=opts.length;
  const oneRow=act&&!long&&n<=2&&(W-6*n)/(n+1)>=need,cols=long?1:oneRow?n+1:Math.max(1,Math.min(n,Math.floor((W+6)/(need+6))));
  return`<div class="chooser${quiet?" quiet":""}${long?" long":""}${oneRow?" one":""}" data-key="${esc(k)}" style="--cols:${cols}">
    ${act&&pend?`<p class="q">Recorded as <b>${esc(pend.shown)}</b> <button type="button" class="lnk undo">Undo</button> <kbd>z</kbd></p>`:""}
    <div class="cands">${opts.map(cand).join("")}${other}</div>
    ${done&&!pend?`<p class="okd">${licon("circle-check")}Checked against the print</p>`:""}
    ${quiet?`<button class="lnk open">Correct it…</button>`:""}</div>`}
document.addEventListener("click",e=>{const b=e.target.closest&&e.target.closest(".chooser .open");if(!b)return;e.preventDefault();e.stopPropagation();
  S.chOpen=S.selCell;S.chRev=(S.chRev||0)+1;crossPreview()},true);
document.addEventListener("click",e=>{const b=e.target.closest&&e.target.closest(".chooser .cand[data-i]");if(!b)return;e.preventDefault();e.stopPropagation();pickCand(+b.dataset.i)},true);
document.addEventListener("click",e=>{const b=e.target.closest&&e.target.closest(".chooser .undo");if(!b)return;e.preventDefault();e.stopPropagation();undoPend()},true);
document.addEventListener("submit",e=>{const f=e.target.closest&&e.target.closest(".chooser .oth");if(!f)return;e.preventDefault();
  const t=f.querySelector(".oin").value.trim(),O=S.chOpts;if(!t||!O||O.key!==S.selCell)return;
  const full=O.loc?O.v.slice(0,O.loc.i)+t+O.v.slice(O.loc.i+O.loc.n):t;
  if(full===O.v)confirmPick("as_printed",O.v,t);else confirmPick("fix",full,t)});
/* a card is moved by dragging its head (not its buttons); a double click on the head puts it back where dig-a placed it.
   The move and the release are listened for on the window, so a drag always ends, wherever the pointer is let go; the click that
   follows a drag is swallowed (it is not a click on the card); a card moved by hand lies over everything else on the scan */
function cardDrag(C,head,get,set,redraw,ok){let d=null;
  const mv=e=>{if(!d)return;const mx=e.clientX-d.x,my=e.clientY-d.y;if(!d.on&&Math.abs(mx)+Math.abs(my)<4)return;d.on=true;C.classList.add("drag");set({dx:d.dx+mx,dy:d.dy+my});redraw();e.preventDefault()};
  const end=()=>{if(!d)return;const was=d.on;d=null;C.classList.remove("drag");removeEventListener("pointermove",mv,true);removeEventListener("pointerup",end,true);removeEventListener("pointercancel",end,true);
    if(was){const stop=ev=>{ev.stopPropagation();ev.preventDefault()};addEventListener("click",stop,{capture:true,once:true});setTimeout(()=>removeEventListener("click",stop,true),80);redraw()}};
  C.addEventListener("pointerdown",e=>{if(e.button||!e.target.closest(head)||e.target.closest("button,input,a,textarea,select")||(ok&&!ok()))return;
    const o=get()||{dx:0,dy:0};d={x:e.clientX,y:e.clientY,dx:o.dx,dy:o.dy,on:false};e.stopPropagation();   /* not the start of a drag of the scan */
    addEventListener("pointermove",mv,true);addEventListener("pointerup",end,true);addEventListener("pointercancel",end,true)});
  C.addEventListener("dblclick",e=>{if(e.target.closest(head)&&!e.target.closest("button,input,a")&&get()){set(null);redraw()}})}
cardDrag($("#xpC"),".xcap",()=>S.xpDrag&&S.xpDrag.key===S.selCell?S.xpDrag:null,o=>{S.xpDrag=o&&{key:S.selCell,...o}},()=>crossPreview(),()=>!$("#xpC").classList.contains("sheet")&&!!S.selCell);
/* left and right arrows: the previous and next thing to check on the page (as , and .), going to its place */
document.addEventListener("keydown",e=>{if(e.key!=="ArrowLeft"&&e.key!=="ArrowRight")return;const t=e.target||{};
  if(e.ctrlKey||e.metaKey||e.altKey||e.shiftKey||/INPUT|SELECT|TEXTAREA/.test(t.tagName||"")||t.isContentEditable||document.querySelector("dialog[open]"))return;
  if(!S.att||S.att.page!==S.page||!attList().length)return;e.preventDefault();attStep(e.key==="ArrowRight"?1:-1)});
/* up and down arrows, Page Up and Page Down: the open card scrolls when it is longer than its room */
document.addEventListener("keydown",e=>{const d={ArrowDown:70,ArrowUp:-70,PageDown:260,PageUp:-260}[e.key];if(!d)return;const t=e.target||{};
  if(e.ctrlKey||e.metaKey||e.altKey||/INPUT|SELECT|TEXTAREA/.test(t.tagName||"")||t.isContentEditable||document.querySelector("dialog[open]"))return;
  const C=$("#xpC");if(!C||C.hidden||C.scrollHeight<=C.clientHeight+1)return;e.preventDefault();C.scrollBy({top:d,behavior:"smooth"})});
/* the card from the keyboard: e writes what you see (Esc leaves the box), i and I go through the evidence tabs, y shows the whole reason */
document.addEventListener("keydown",e=>{if(e.ctrlKey||e.metaKey||e.altKey||document.querySelector("dialog[open]"))return;const C=$("#xpC");if(!C||C.hidden)return;
  if(e.target.classList&&e.target.classList.contains("oin")){if(e.key==="Escape"){e.preventDefault();e.stopImmediatePropagation();e.target.blur()}return}
  if(/INPUT|SELECT|TEXTAREA/.test(e.target.tagName))return;
  if(e.key==="e"){const f=C.querySelector(".chooser .oin");if(f){e.preventDefault();f.focus();f.select()}return}
  if(e.key==="i"||e.key==="I"){if(S.evid&&S.evid.key===S.selCell&&S.evid.secs.length){e.preventDefault();S.evOpen=!S.evOpen;if(!S.evAt||!S.evid.secs.some(x=>x.id===S.evAt))S.evAt=S.evid.secs[0].id;evMark();crossPreview()}return}
  if(e.key==="y"){e.preventDefault();allW();requestAnimationFrame(crossPreview);return}
  if(e.key==="z"&&!S.pend){const b=C.querySelector("[data-unsettle]");if(b){e.preventDefault();b.click()}}},true);
/* 1, 2, …: confirm that reading; z: take back the last confirmation while it is not written yet */
document.addEventListener("keydown",e=>{if(e.ctrlKey||e.metaKey||e.altKey||/INPUT|SELECT|TEXTAREA/.test(e.target.tagName)||document.querySelector("dialog[open]"))return;
  if(e.key==="z"&&S.pend){e.preventDefault();undoPend();return}
  if(e.key==="1"&&$("#xpC").hidden&&S.focus&&S.focus.card&&S.focus.card.issue){e.preventDefault();lineSettle();return}
  if(!/^[1-9]$/.test(e.key)||$("#xpC").hidden)return;const b=document.querySelector(`#xpC .chooser:not(.quiet) .cand[data-i="${+e.key-1}"]`);if(!b)return;
  e.preventDefault();pickCand(+e.key-1)});
function pickCand(i){const O=S.chOpts;if(!O||O.key!==S.selCell||O.ref!==S.ref)return;const o=O.opts[i];if(!o)return;
  const shown=O.loc&&o.kind==="table"?O.loc.s:isLong(o.v)?o.v.slice(0,24)+"…":o.v;
  confirmPick(o.kind==="table"?"as_printed":o.kind==="sg"?"use":"fix",o.v,shown)}
const UNDO_MS=6000;
/* an answer given on the online site and not yet in the book (R48, R107): said on the figure's card, and its author can take it back */
function pendHtml(c){const P=((S.cells&&S.cells.pending)||[]).filter(x=>x.ref===S.ref&&x.row===c.row&&x.col===c.col);
  return P.map(x=>`<p class="ok pnd">${x.stale?"The book changed since this answer was given: it will be kept as a comment":`${x.mine?"Your answer":`An answer by ${esc(whoOf(x.by).t||x.by||"a reviewer")}`} comes into the book at the next publish`}${x.mine?` <button type="button" class="lnk" data-unsettle="${esc(x.wid)}" data-tip="Take it back  <kbd>z</kbd>">Take it back <kbd>z</kbd></button>`:""}</p>`).join("")}
async function unsettle(wid,ref){try{await post("/api/settle/cancel",{slug:S.slug,wid});toast("Taken back");reloadAfterWrite(ref||S.ref);if(S.page)attLoad(S.page).then(attRender).catch(()=>{})}catch(err){toast(`Not taken back: ${err.message}`)}}
document.addEventListener("click",e=>{const b=e.target.closest&&e.target.closest("[data-unsettle]");if(!b)return;e.preventDefault();e.stopPropagation();unsettle(b.dataset.unsettle)},true);
function confirmPick(action,value,shown){const key=S.selCell;if(!key||!S.ref)return;const [row,col]=key.split("|");
  const c=S.cells&&S.cells.cells.find(x=>cellKey(x)===key),i=action==="as_printed"?0:(S.chOpts.opts.findIndex(o=>o.v===value));
  flushPend();
  const p={key,ref:S.ref,i,shown,action,body:{slug:S.slug,ref:S.ref,row,col,action,value,by:noteBy(),ocr_differs:!!(c&&OCR_OFF.test(c.status))}};
  p.t=setTimeout(flushPend,UNDO_MS);S.pend=p;S.chRev=(S.chRev||0)+1;
  toast(`${action==="fix"?"Corrected to":action==="use"?"Taking":"Confirmed"} ${shown}`,{label:"Undo",run:async()=>undoPend()});
  ocrBuild();renderOcr();attRender();
  markTd(key,true);attDecided(S.ref,key)}
function undoPend(){const p=S.pend;if(!p)return;clearTimeout(p.t);S.pend=null;S.chRev=(S.chRev||0)+1;attUndecide(p.ref,p.key);
  clearTimeout(S.toastTm);$("#toast").classList.remove("on");status(`Taken back: ${p.shown} was not recorded`);attRender();
  ocrBuild();if(S.ref===p.ref){markTd(p.key,false);selectCell(p.key,{scan:"smart"});cellIntoView(p.key)}else renderOcr()}
/* the confirmation written with the endpoint the viewer always used (R48): who, what was seen, the evidence, as before */
async function flushPend(keep){const p=S.pend;if(!p)return;clearTimeout(p.t);S.pend=null;
  try{if(keep){fetch("/api/settle",{method:"POST",keepalive:true,headers:{"content-type":"application/json"},body:JSON.stringify(p.body)});return}
    const res=await post("/api/settle",p.body);(S.wrote=S.wrote||new Set()).add(p.ref+"#"+p.key);
    /* what the correction did to the sums (R90): a total that closes with it is settled by itself, and one still off is said */
    if(res&&(res.against||[]).length){const a=res.against[0],n=Math.abs(a.off);   /* the value entered and a rate the table prints */
      toast(`Recorded, but look: ${a.printed} is ${window.fmtN(n)} ${a.off>0?"more":"less"} than ${a.rate} % of ${a.base} (${window.fmtN(a.expected)}); the rate holds on ${a.holds} of ${a.of} lines of this table`,{label:"Undo",run:async()=>{try{await post("/api/settle",{...p.body,action:"fix",value:res.before,expect:res.value});reloadAfterWrite(p.ref)}catch(e){toast(e.message)}}})}
    else if(res&&res.pending)toast("Recorded under your name. It comes into the book at the next publish",{label:"Take back",run:async()=>unsettle(res.wid,p.ref)});
    else if(res&&((res.closed||[]).length||(res.still_off||[]).length)){const nm=x=>String(x.value||"the total");
      toast((res.closed||[]).length?`The sum of ${res.closed.map(nm).join(", ")} closes now: settled`+((res.still_off||[]).length?`; still off: ${res.still_off.map(nm).join(", ")}`:"")
        :`Recorded. The sum of ${res.still_off.map(nm).join(", ")} is still off: another line, or the total itself`)}}
  catch(err){toast(`Not recorded (${p.shown}): ${err.message}`);S.chRev=(S.chRev||0)+1;attUndecide(p.ref,p.key);ocrBuild();renderOcr();attRender();return}
  if(S.ref!==p.ref)return;
  /* the table and its boxes again, as recorded now; the figure the reviewer is on stays picked (a value being typed is not lost) */
  const a=document.activeElement;if(a&&a.classList&&a.classList.contains("oin")&&a.value){S.reloadDue=p.ref;return}
  reloadAfterWrite(p.ref)}
async function reloadAfterWrite(ref){S.reloadDue=null;attSoon();
  api("/api/sig",{slug:S.slug||""}).then(j=>{if(j&&j.sig)S.sig=j.sig}).catch(()=>{});   /* this change is ours: the poll does not reload everything for it */
  /* fetched in the background and swapped in, without the "loading" in between: the reviewer may be on the next figure already */
  let el,cells;try{[el,cells]=await Promise.all([api("/api/element",{slug:S.slug,ref}),api("/api/cells",{slug:S.slug,ref})])}catch(e){return}
  if(S.ref!==ref)return;
  if(S.tl){cells.ref=ref;S.cells=cells;renderCells();await tlRefresh(el);return}   /* the history is open: it takes the new step */
  const a=document.activeElement;if(a&&a.classList&&a.classList.contains("oin")&&a.value){S.reloadDue=ref;return}
  const tw=$("#tw"),sx=tw?tw.scrollLeft:0,sy=tw?tw.scrollTop:0,keep=S.selCell;
  cells.ref=ref;S.el=el;S.cells=cells;renderEl();renderHist();renderCells();
  const t2=$("#tw");if(t2){t2.scrollLeft=sx;t2.scrollTop=sy}
  if(keep){selectCell(keep,{table:true});cellIntoView(keep)}}
addEventListener("pagehide",()=>flushPend(true));
document.addEventListener("focusout",e=>{if(S.reloadDue&&e.target.classList&&e.target.classList.contains("oin"))setTimeout(()=>{if(S.reloadDue===S.ref)reloadAfterWrite(S.ref)},0)});
/* the picked cell's row in the middle of the table when it is out of view (the table's own fit may have scrolled it away) */
document.addEventListener("click",e=>{const b=e.target.closest&&e.target.closest("#xpC [data-xs]");if(!b)return;e.preventDefault();e.stopPropagation();attStep(+b.dataset.xs)},true);
function cellIntoView(key){requestAnimationFrame(()=>requestAnimationFrame(()=>{const tw=$("#tw"),td=tdOf(key);if(!tw||!td)return;
  const a=tw.getBoundingClientRect(),b=td.getBoundingClientRect(),head=(tw.querySelector("thead")||{}).offsetHeight||0;
  const dy=b.top<a.top+head+8||b.bottom>a.bottom-8?b.top+b.height/2-(a.top+head+(a.height-head)/2):0;
  const lw=(tw.querySelector("tbody td.l")||{}).offsetWidth||0,dx=b.left<a.left+lw?b.left-a.left-lw-12:b.right>a.right?b.right-a.right+12:0;
  if(dx||dy)tw.scrollBy({left:dx,top:dy,behavior:matchMedia("(prefers-reduced-motion:reduce)").matches?"auto":"smooth"})}))}
function crossPreview(){const C=$("#xpC");if(!C)return;requestAnimationFrame(focusDraw);const off=()=>{C.hidden=true;$("#xpE").hidden=true;if(!S.selCell)markSum(null)};
  if(!S.selCell||!S.cells||!S.pv)return off();const c=S.cells.cells.find(x=>cellKey(x)===S.selCell);if(!c||!c.box)return off();
  const V=view.getBoundingClientRect(),R=stage.getBoundingClientRect(),k=R.width/1000,kh=R.height/1000;
  const scr=b=>[R.left+b[0]*k,R.top+b[1]*kh,R.left+b[2]*k,R.top+b[3]*kh];
  const cs=scr(c.box);if(cs[2]<V.left||cs[0]>V.right||cs[3]<V.top||cs[1]>V.bottom)return off();
  /* the figure itself is ringed on the scan by the focus (focusDraw), in screen space so it reads at any zoom */
  if(S.focusOff===S.selCell){C.hidden=true;$("#xpE").hidden=true;return}   /* closed (✕ or Esc): the card goes, and the focus with it */
  if(typeof FLY!=="undefined"&&FLY){C.hidden=true;$("#xpE").hidden=true;return}   /* the view is still moving: the ring alone */
  const sheet=matchMedia("(max-width:720px)").matches;
  /* the card is as wide as it needs for a large crop (wider for a line of text), never wider than the scan allows */
  const wide=isLong(c.value),cw=sheet?innerWidth:Math.max(300,Math.min(wide?580:430,V.width-24)),iw=cw-24;C.style.width=sheet?"":cw+"px";
  /* the excerpt: the figure at reading size, a printed line about 56px tall (sized by the table's usual line, not this box, which
     may span lines), with the print around it as far as the card is wide and a line or so above and below, so the neighbours show.
     A figure wider than the card at that size (a line of text, a paragraph) keeps its size and the excerpt scrolls */
  const bw=c.box[2]-c.box[0],bh=c.box[3]-c.box[1];
  if(!S.cells._lineH){const all=S.cells.cells.filter(x=>x.box).map(x=>x.box[3]-x.box[1]),tab=S.cells.cells.filter(x=>x.box&&/^(traced|near|wider|differs)$/.test(x.status)).map(x=>x.box[3]-x.box[1]);
    const hs=(tab.length?tab:all).sort((a,b)=>a-b);S.cells._lineH=hs.length?hs[tab.length?hs.length>>1:hs.length>>2]:Math.max(4,bh)}
  const lineH=S.cells._lineH,pw=S.pv.width_pt,ph=S.pv.height_pt;
  let ky=(sheet?44:56)/lineH;                                  /* px per permille of the page's height */
  const kx0=ky*pw/ph;if(bw*kx0>(iw-24)*1.6)ky=(sheet?30:34)/lineH;          /* a line of text: smaller (a glyph still large enough to read), and the excerpt scrolls */
  else if(bw*kx0>iw-24)ky*=(iw-24)/(bw*kx0);                                 /* a little too wide: a little smaller, still whole */
  const kx=ky*pw/ph,maxH=sheet?150:230;
  const ew=Math.max(bw+2*14/kx,iw/kx),eh=Math.max(bh+2*lineH*1.15,Math.min(maxH,bh*ky+80)/ky);
  const clampBox=(x0,x1,lo,hi)=>{const w=x1-x0;if(w>=hi-lo)return[lo,hi];if(x0<lo)return[lo,lo+w];if(x1>hi)return[hi-w,hi];return[x0,x1]};
  const [fx0,fx1]=clampBox((c.box[0]+c.box[2])/2-ew/2,(c.box[0]+c.box[2])/2+ew/2,0,1000),[fy0,fy1]=clampBox((c.box[1]+c.box[3])/2-eh/2,(c.box[1]+c.box[3])/2+eh/2,0,1000);
  const fb=[fx0,fy0,fx1,fy1].map(v=>Math.round(v*10)/10),Wf=(fb[2]-fb[0])*kx,Hf=(fb[3]-fb[1])*ky;
  const im=C.querySelector(".f"),dpi=Math.min(600,Math.max(300,Math.ceil(1.5*72*Wf*(devicePixelRatio||1)/((fb[2]-fb[0])/1000*pw)/50)*50));   /* finer than the screen needs: sharp when scaled down */
  const u=`/img?slug=${encodeURIComponent(S.slug)}&page=${S.page}&box=${fb.join(",")}&dpi=${dpi}`;
  if(im.dataset.u!==u){im.src=u;im.dataset.u=u}Object.assign(im.style,{display:"block",width:Wf+"px",height:Hf+"px"});
  C.querySelector(".h").style.display="none";C.querySelector(".l").style.display="none";
  const G=C.querySelector(".xg");G.style.gridTemplateColumns=`0px ${Wf}px`;G.style.gridTemplateRows=`0px ${Hf}px`;
  Object.assign(C.querySelector(".fh").style,{left:(c.box[0]-fb[0])*kx+"px",top:(c.box[1]-fb[1])*ky+"px",width:bw*kx+"px",height:bh*ky+"px"});
  const P=C.querySelector(".xpp");P.classList.toggle("scroll",Wf>iw+1||Hf>maxH+1);P.style.maxHeight=maxH+24+"px";
  /* the card's words are written again only when the figure or what is known about it changed: panning and zooming move it, and a
     value being typed in it stays */
  const fresh=C._key!==S.selCell||C._el!==S.el||C._cells!==S.cells||C._rev!==S.chRev;
  if(fresh&&C._key!==S.selCell){C.classList.remove("allw");$("#xpE").classList.remove("allw")}
  if(fresh){C._key=S.selCell;C._el=S.el;C._cells=S.cells;C._rev=S.chRev;
    C.querySelector(".xr").innerHTML=focusLedger(c);
    const tw=$("#tw"),clean=t=>String(t||"").replace(/(\s*[.·…_]\s*){3,}/g," ").replace(/\s+/g," ").trim();
    const labT=tw?[...new Set([...tw.querySelectorAll(".xl")].map(x=>clean(x.innerText)).filter(Boolean))].join(" › "):"";
    const hdT=tw?[...new Set([...tw.querySelectorAll("th.xh")].map(x=>clean(x.innerText)).filter(Boolean))].join(" › "):"";
    /* previous and next on the card too (a phone's sheet hides the bar over the table) */
    const l=attList(),at=l.findIndex(x=>x.ref===S.ref&&x.row+"|"+x.col===S.selCell);
    C.querySelector(".xcap .xs").innerHTML=at<0?"":`<button type="button" data-xs="-1" aria-label="previous to check on this page" data-tip="Previous to check  <kbd>,</kbd>">${licon("chevron-left")}</button><span>${at+1} of ${l.length}</span><button type="button" data-xs="1" aria-label="next to check on this page" data-tip="Next to check  <kbd>.</kbd>">${licon("chevron-right")}</button>`;
    /* where the figure is, in full: its line (with the group it stands in) on the first line, its column under it */
    C.querySelector(".xcap .t").innerHTML=labT||hdT?`${labT?`<span class="tr">${esc(labT)}</span>`:""}${hdT?`<span class="tc">${esc(hdT)}</span>`:""}`:(S.el&&S.el.kind!=="table"?"this passage":"this figure");
    C.querySelector(".xcap .t").dataset.tip=[labT,hdT].filter(Boolean).join("  ·  ");
    let xe=C.querySelector(".xcap .xev");if(!xe){xe=document.createElement("span");xe.className="xev";C.querySelector(".xcap .xs").before(xe)}
    xe.innerHTML=S.evid&&S.evid.key===S.selCell?S.evBar||"":"";
    /* a figure larger than the excerpt: start where the doubted spot is likely to be (its place in the text), else at the figure */
    if(P.classList.contains("scroll"))requestAnimationFrame(()=>{const L=S.chOpts&&S.chOpts.key===S.selCell&&S.chOpts.loc,n=[...String(c.value||"")].length||1;
      const lines=Math.max(1,Math.round(bh/lineH)),f=L?L.i/n:0,li=Math.min(lines-1,Math.floor(f*lines)),fx=L?(f*lines-li):0;
      P.scrollTop=(c.box[1]-fb[1])*ky+li*lineH*ky-P.clientHeight/2+lineH*ky/2;P.scrollLeft=(c.box[0]-fb[0])*kx+fx*bw*kx-P.clientWidth/2})}
  else markSum(sumIssue(cellKey(c)),c);
  C.hidden=false;C.classList.toggle("sheet",sheet);
  if(sheet){Object.assign(C.style,{left:"",top:"",bottom:"",maxHeight:""});$("#xpE").hidden=true;return}
  /* beside the figure, on the side with room (right, else left, else below or above), never over it; it follows the scan as it moves */
  const tray=document.querySelector("#right.ondoc #tabPg .pgv>.s-att"),trT=tray&&tray.offsetHeight?tray.getBoundingClientRect().top:0,trH=trT>V.top+260?Math.max(0,V.bottom-trT+4):0;   /* the strip of things to check lies over the foot of the scan */
  const evOn=!!(S.evOpen&&S.evid&&S.evid.key===S.selCell&&S.evid.secs.length),PW=evOn?Math.min(380,Math.max(260,V.width-C.offsetWidth-36)):0,
    W=C.offsetWidth+(evOn?8+PW:0),gap=18,pad=10,vw=V.width,vh=V.height-trH,f=[cs[0]-V.left,cs[1]-V.top,cs[2]-V.left,cs[3]-V.top];
  C.style.maxHeight=vh-2*pad+"px";const H=Math.min(C.offsetHeight,vh-2*pad);
  /* right of the figure when there is room; else under or over it (scrolling inside when it is too tall), so the figure's own line stays
     in view on both sides: what stands left of a figure is what tells a lost first digit. Left of it only when nothing else has room */
  const mid=()=>Math.max(pad,Math.min(vw-pad-W,(f[0]+f[2])/2-W/2)),mx=mid();
  /* the panels lying over the top of the scan (the nest of the page's parts, the toolbar): a card over the figure starts under them */
  const top=[$("#crumb"),$("#zo")&&$("#zo").parentElement].filter(o=>o&&o.offsetHeight).map(o=>o.getBoundingClientRect()).filter(o=>o.right-V.left>mx-4&&o.left-V.left<mx+W+4)
    .reduce((t,o)=>Math.max(t,o.bottom-V.top+6),pad);
  let x,y,side;const below=vh-pad-(f[3]+gap),above=f[1]-gap-top;
  if(f[2]+gap+W<=vw-pad){x=f[2]+gap;side="r";y=Math.max(pad,Math.min(vh-pad-H,(f[1]+f[3])/2-Math.min(H/2,90)))}
  else if(H<=below){x=mx;y=f[3]+gap;side="b"}
  else if(H<=above){x=mx;y=f[1]-gap-H;side="t"}
  else if(Math.max(below,above)>=200){x=mx;if(below>=above){y=f[3]+gap;C.style.maxHeight=below+"px";side="b"}else{C.style.maxHeight=above+"px";y=f[1]-gap-Math.min(H,above);side="t"}}
  else if(f[0]-gap-W>=pad){x=f[0]-gap-W;side="l";y=Math.max(pad,Math.min(vh-pad-H,(f[1]+f[3])/2-Math.min(H/2,90)))}
  else{x=mx;y=vh-pad-H;side="o"}
  const dg=S.xpDrag&&S.xpDrag.key===S.selCell?S.xpDrag:(S.xpDrag=null);
  if(dg){x=Math.max(pad-W+60,Math.min(vw-60,x+dg.dx));y=Math.max(pad,Math.min(V.height-40,y+dg.dy));C.style.maxHeight=Math.max(160,V.height-y-pad)+"px"}   /* moved by hand: where it was put, kept in the pane */
  Object.assign(C.style,{left:Math.round(x)+"px",top:Math.round(y)+"px",bottom:""});C.dataset.side=side;C.classList.toggle("moved",!!dg);
  evPlace(C,PW,vh,pad);
}
document.addEventListener("click",e=>{const C=e.target.closest&&e.target.closest("#xpC");if(!C)return;e.stopPropagation();
  if(e.target.closest(".xx,.chooser,button,input,label"))return;
  const c=S.cells&&S.cells.cells.find(x=>cellKey(x)===S.selCell),u=c&&crossUnion(c);if(u)showBox([Math.max(0,u[0]-15),Math.max(0,u[1]-15),Math.min(1000,u[2]+15),Math.min(1000,u[3]+15)],.02)},true);
for(const ev of ["pointerdown","mousedown","touchstart","pointerup","mouseup","touchend","dblclick","wheel"])$("#xpC").addEventListener(ev,e=>e.stopPropagation());   /* the scan's own handlers would act on what lies under the card */
$("#xpC").addEventListener("click",e=>{if(e.target.closest(".xc")){e.stopPropagation();noteHere()}});
$("#xpC").addEventListener("pointerup",e=>{if(e.target.closest(".xx")){S.focusOff=S.selCell;focusClear();crossPreview()}});
/* Esc: first the focus (and the figure's card with it), then whatever Esc did before (back to Review, …) */
document.addEventListener("keydown",e=>{if(e.key!=="Escape"||document.querySelector("dialog[open]")||document.body.classList.contains("review")||/INPUT|SELECT|TEXTAREA/.test(e.target.tagName))return;
  if(S.evOpen&&!$("#xpE").hidden){S.evOpen=false;evMark();crossPreview();e.stopImmediatePropagation();e.preventDefault();return}
  const card=S.selCell&&!$("#xpC").hidden;if(!card&&!S.focus)return;
  if(S.selCell)S.focusOff=S.selCell;focusClear();crossPreview();e.stopImmediatePropagation();e.preventDefault()},true);
