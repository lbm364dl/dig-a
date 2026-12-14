/* R36: a footnote mark and the footnote it points to (viewer.py footnote_links: this page, the next, the one before) */
function fnBody(f){return String(f.text||"").replace(/^\s*\(?\s*[^\s)]{1,2}\s*\)\s*\|?\s*/,"").replace(/^\s*[^\s.]{1,2}[.]\s+/,"")}
/* a printed header cell's footnote marks, linked to their footnotes (header_footnotes from the record) */
function headMarks(h,cs,html){const hf=(S.el&&S.el.header_footnotes||[]).find(x=>x.text===h.text&&x.cols.join(" ")===cs.join(" "));if(!hf)return html;
  for(const m of hf.marks||[]){const re=new RegExp(`\\(\\s*${m.mark.replace(/[.*+?^${}()|[\]\\]/g,"\\$&")}\\s*\\)`);
    html=html.replace(re,s=>`<span class="fnk${m.missing?" miss":""}"${m.missing?"":fnAt(m)} data-tip="${esc(fnTip(m,S.el.page))}">${s}</span>`)}
  return html}
/* R69: where a mark leads, wherever in the book: its note (and the pdf page it is printed on), or what is recorded about it */
function fnTip(f,page){const m=esc(f.mark);
  if(f.none)return`<b>footnote (${m})</b>: ${f.because==="not-a-mark"?"not a note mark":f.because==="not-printed"?"the book prints no note for it":"no note found"}${f.why?": "+esc(f.why):""}${f.looked?`\n<span class=why>looked at: ${esc(f.looked)}</span>`:""}`;
  if(f.external)return`<b>footnote (${m})</b>: in another work, ${esc(f.external)}`;
  if(f.missing)return`<b>footnote (${m})</b> not found yet: ${esc(f.why||"no footnote with this mark on this page, the next or the one before, and nothing recorded about where this table's notes are")}`;
  return`<b>footnote (${m})</b>${f.page!==page?`, printed on pdf ${f.page}`:""}: ${esc(fnBody(f))}${(f.also||[]).map(x=>"\n"+esc(fnBody({...f,...x}))).join("")}\n<span class=why>click the mark to ${f.page!==page?"go to pdf "+f.page:"show the footnote on the scan"}</span>`}
function fnTips(el,k){return (el.footnotes[k]||[]).map(f=>fnTip(f,el.page))}
/* R69: references recorded by hand ("see Table 12", "(continued)") on a cell or line: their target, a link to go there */
const xrefsAt=(el,r,c)=>[...(el.xrefs&&el.xrefs[mk(r,c)]||[]),...(c&&el.xrefs&&el.xrefs[r+"|"]||[])];
function xrTip(x){const t=x.target||{};return`<b>${esc(x.kind)}</b> ‘${esc(x.text||"")}’: ${esc(t.label||"no target yet")}${t.text&&t.type==="element"?" "+esc(String(t.text).slice(0,90)):""}${x.why?`\n<span class=why>${esc(x.why)}</span>`:""}`}
function xrWrap(el,h,r,c){for(const x of xrefsAt(el,r,c)){const t=x.target||{},w=esc(x.text||"");if(!w||!h.includes(w))continue;
    const go=t.page?{kind:"cell",ref:t.ref||`${el.ref.split("/")[0]}/p${t.page}`,row:t.row,page:t.page,box:t.box,text:t.label}:null;
    h=h.replace(w,`<span class="xref${go?"":" miss"}"${go?` data-cite="${esc(JSON.stringify(go))}"`:""}>${w}</span>`)}return h}
const fnAt=f=>f?` data-fn="${esc(f.ref)}/${esc(f.row)}" data-fnj="${esc(JSON.stringify({ref:f.ref,row:f.row,page:f.page,box:f.box,places:f.places,mark:f.mark,text:f.text,also:f.also}))}"`:"";   /* also: the same note printed again (in another language) */
function fnWrap(el,k,h){ /* each mark the cell's text carries, made a link to its footnote: whatever way the print writes it
     ('(1)' alone, '6) 5.4', 'Kenya 13)', '63*', '*18.2', '12.4†', a raised ¹): the list says which marks the cell has; here each is found where it stands */
  const SUP={"1":"¹","2":"²","3":"³","4":"⁴","5":"⁵","6":"⁶","7":"⁷","8":"⁸","9":"⁹"},rx=x=>x.replace(/[.*+?^${}()|[\]\\]/g,"\\$&");
  for(const f of (el.footnotes&&el.footnotes[k]||[])){const m=String(f.mark||"");if(!m)continue;const miss=!!f.missing,at=miss?"":fnAt(f);
    const alt=[rx(m)].concat(/^\d+$/.test(m)?[rx([...m].map(d=>SUP[d]||d).join(""))]:[]).join("|");
    const wrap=t=>`<span class="fnk${miss?" miss":""}"${at}>${t}</span>`;
    h=h.replace(new RegExp(`<sup>(${alt})</sup>`,"g"),(s0,a)=>`<sup>${wrap(a)}</sup>`);             /* a mark the text carries raised */
    const tries=[[new RegExp(`^\\(\\s*(${alt})\\s*\\)$`),(s0,a)=>wrap(a)],
      [new RegExp(`^((?:\\d{1,2}\\s*,\\s*)*(?:${alt})(?:\\s*,\\s*\\d{1,2})*)\\)(?=\\s)`),(s0,a)=>wrap(a)],
      [new RegExp(`(?<=\\s)((?:\\d{1,2}\\s*,\\s*)*(?:${alt})(?:\\s*,\\s*\\d{1,2})*)\\)$`),(s0,a)=>wrap(a)],
      [new RegExp(`^(${alt})(?=\\s*\\(?-?\\d)`),(s0,a)=>wrap(a)],
      [new RegExp(`(?<=\\d\\)?)\\s*(${alt})$`),(s0,a)=>wrap(a)],
      [new RegExp(`(?<=\\S\\s?)\\((${alt})\\)`),(s0,a)=>wrap("("+a+")")],          /* in running text: 'nationaliteit (1).' */
      [new RegExp(`(?<=[^\\s*†‡§>])(${alt})(?=[\\s.,;:)]|$)`),(s0,a)=>wrap(a)]];   /* a sign set against a word: 'countries*' */
    /* every printing of the mark in the cell's words is the link (a title in two languages prints it twice); only words are
       searched, never the markup already there (a link's own data holds the note's text) */
    for(const [re,fn] of tries){const g=new RegExp(re.source,"g");let hit=false;
      const parts=h.split(/(<[^>]*>)/);let inLink=0;
      for(let i=0;i<parts.length;i++){const p=parts[i];
        if(p.startsWith("<")){if(/^<span class="fnk/.test(p))inLink++;else if(inLink&&p==="</span>")inLink--;continue}
        if(inLink||!p)continue;
        /* the forms tied to the start or the end of the cell are tried on the cell as a whole only when it is one run of words */
        if((re.source.startsWith("^")||re.source.endsWith("$"))&&parts.length>1&&!(i===0&&re.source.startsWith("^")&&!re.source.endsWith("$"))&&!(i===parts.length-1&&re.source.endsWith("$")&&!re.source.startsWith("^")))continue;
        const q=p.replace(g,fn);if(q!==p){parts[i]=q;hit=true}}
      if(hit){h=parts.join("");break}}}
  return h}
/* an answer, opened from a figure's card: its claims with what each rests on (links light them on the scan), the polygon and its area check, what stays open */
async function openAnswer(id){let a;try{a=await api("/api/answer",{id})}catch(e){status(e.message,"new");return}
  const d=$("#ansDlg")||document.body.appendChild(Object.assign(document.createElement("dialog"),{id:"ansDlg"}));
  const cite=c=>`<button class="cite" data-cite="${esc(JSON.stringify(c))}">${licon(c.kind==="footnote"?"file-text":c.kind==="header"?"table-2":"link")}<span>${esc(c.label||c.kind)}${c.text?` <i>${esc(String(c.text).slice(0,140))}</i>`:""}</span></button>`;
  const pg=a.polygon;
  d.innerHTML=`<div class="dhd"><h2>${esc(a.question)}</h2><button class="ic" data-close aria-label="close">&times;</button></div><div class="dbd ans">
    <p class="sum">${esc(a.summary||"")}</p>${a.stale?`<p class="stl">Out of date: ${esc(a.stale_why||"something it rests on changed")}</p>`:""}
    ${(a.claims||[]).map(c=>`<div class="clm"><p>${esc(c.text)}${c.confidence?` <span class="cf cf-${esc(c.confidence)}">${esc(c.confidence)}</span>`:""}</p>${(c.cites||[]).map(cite).join("")}${(c.outside||[]).map(o=>`<p class="out">${licon("link")}${esc(o.title||o.source||"")}${o.url?` <a href="${esc(o.url)}" target="_blank" rel="noopener">source</a>`:""}</p>`).join("")}</div>`).join("")}
    ${pg?`<div class="pg">${licon("map")}<span><b>Polygon</b> ${esc(pg.note||pg.gazetteer||"")}${pg.check?` <i>${esc(typeof pg.check==="string"?pg.check:JSON.stringify(pg.check))}</i>`:""}</span></div>`:""}
    ${(a.open||[]).length?`<div class="opn"><b>Still open</b>${a.open.map(o=>`<p>${esc(o)}</p>`).join("")}</div>`:""}</div>`;
  d.querySelector("[data-close]").onclick=()=>d.close();d.onclick=e=>{if(e.target===d)d.close();if(e.target.closest("[data-cite]"))d.close()};d.showModal()}
document.addEventListener("click",e=>{const b=e.target.closest&&e.target.closest("[data-ans]");if(b){e.preventDefault();e.stopPropagation();openAnswer(b.dataset.ans)}},true);
/* show a footnote, heading or other cell an explanation rests on: on this page, lit on the scan where it stays in view; elsewhere, its page */
function showCited(t){if(!t)return;
  if(t.page===S.page&&t.box){if(S.selCell){navPush();S.focusOff=S.selCell;crossPreview()}
    /* what it points at is that line or cell, whether its part is the open one or not: the right side finds it where it is shown */
    const more=(t.also||[]).filter(x=>x.page===t.page&&x.ref===t.ref),here=t.ref===S.ref,ks=t.row&&t.col?[t.row+"|"+t.col]:[],rs=t.row&&!t.col?[t.row].concat(more.map(x=>x.row)):[];
    focusSet({id:"cite:"+JSON.stringify([t.ref,t.row,t.col,t.box]),ref:t.ref,page:t.page,boxes:(t.places&&t.places.length?t.places:[t.box]).concat(more.flatMap(x=>x.places&&x.places.length?x.places:[x.box]).filter(Boolean)),cells:ks,rows:rs,icon:t.kind==="footnote"?"file-text":"link",
      label:`${t.kind==="header"?"heading":t.kind==="cell"?"cell":t.kind==="table"?"table":"footnote"+(t.mark?" ("+t.mark+")":"")}: ${String(t.text||t.label||"").slice(0,60)}`,
      tag:here&&ks.length+rs.length>0},{pan:true});status(`${t.kind==="header"?"heading":t.kind==="cell"?"cell":t.kind==="table"?"table":"footnote"+(t.mark?" ("+t.mark+")":"")}: ${String(t.text||t.label||"").slice(0,140)}`);return}
  /* on this page, with no box of its own in the citation (a cell cited before it was placed): go to it as a click on it would. It
     must not take the road of another page: that road comes back here, finds the citation still waiting and takes itself again,
     for ever (seen on Mappas pdf 28: the scan flying and the card blinking after a click on a cited cell) */
  if(t.page===S.page&&t.ref){S.pendCite=null;
    (S.ref!==t.ref?selectEl(t.ref,{user:true,pan:false}):Promise.resolve()).then(async()=>{try{await S.cellsP}catch(_){}if(S.ref!==t.ref)return;setTab("el");
      if(t.row&&t.col){S.focusOff=null;selectCell(t.row+"|"+t.col,{scan:true});cellIntoView(t.row+"|"+t.col)}
      else if(t.row){try{await S.rowsP}catch(_){}focusSet(rowFocus(t.row,{id:"cite:"+t.ref+"/"+t.row,label:String(t.text||t.label||"the line cited").slice(0,60),icon:"link"}),{pan:true})}}).catch(e=>status(e.message,"new"));
    status(`${t.kind==="cell"?"cell":t.kind||"cited"}: ${String(t.text||t.label||"").slice(0,140)}`);return}
  /* on another page: go there, light the very line cited once the page is open, and leave a way back to where the reader was */
  navPush(t);S.pendCite=t;
  const h="#"+[t.ref,t.row&&t.kind!=="footnote"?t.row:null,t.col].filter(Boolean).join("/");if(location.hash===h)openFromHash(false).catch(x=>status(x.message,"new"));else location.hash=h}
/* ---- the page as one document (R72): every part in the order it is read, paragraph, table, paragraph, table …, each shown as it reads.
   A click on a part here, in the parts list or on the scan goes to the same place in all three. A table that is open is the live table
   (its figures can be picked, checked, commented); the others are previews, a long one cut short until it is opened. ---- */
const DOC={page:null,slug:null,items:[],data:new Map(),n:0};
const DOC_BIG=12;      /* a table with more lines than this is previewed cut short */
