/* a text element's references ("Eq. (3)", "Fig. 41", "Art. 62") made links to what they point at; unresolved ones marked */
function refLinks(el,html){const tx=el.text||{};if(!(tx.references||[]).length&&!Object.keys(el.xrefs||{}).length)return html;
  return html.replace(/<div class="ln[^"]*" data-row="([^"]+)">([\s\S]*?)<\/div>/g,(all,row)=>{let out=all;const mine=xrefsAt(el,row,"text").map(x=>x.text);
    for(const r of (tx.references||[]).filter(x=>x.row===row&&!mine.includes(x.text))){const t=esc(r.text);if(!out.includes(t))continue;
      const a=r.target?`<span class="xref" data-cite="${esc(JSON.stringify({kind:r.kind==="figure"?"table":"cell",...r.target,text:r.target.label}))}" data-tip="${esc(r.target.label)}">${t}</span>`:`<span class="xref miss" data-tip="${esc("Not found: "+(r.unresolved||"no target"))}">${t}</span>`;
      out=out.replace(t,a)}return xrWrap(el,out,row,"text")})}
function figureHtml(el){const f=el.text&&el.text.figure;if(!f)return"";
  return`<div class="figp">${f.box?`<button class="cite" data-cite="${esc(JSON.stringify({kind:"table",ref:el.ref,page:el.page,box:f.box,text:"Fig. "+(f.number||"")}))}">${licon("scan-text")}<span><b>Fig. ${esc(f.number||"")}</b> ${f.caption?esc(f.caption):""}</span></button>`:""}
    ${f.shows?`<p class="shows">${esc(f.shows)}${f.shows_src==="model"?` <i>described by the vision model</i>`:""}</p>`:""}
    ${(f.labels||[]).length?`<p class="lbls">Letters printed in it: ${f.labels.map(l=>l.box?`<span class="xref" data-cite="${esc(JSON.stringify({kind:"cell",ref:el.ref,page:el.page,box:l.box,text:l.text}))}">${/\\/.test(l.text)?texOf(esc(l.text),false):esc(l.text)}</span>`:`<span class="dim">${/\\/.test(l.text)?texOf(esc(l.text),false):esc(l.text)}</span>`).join(" ")}</p>`:""}</div>`}
/* R59: a contents page as printed: entries indented by level, leader dots, the page number a link to the page (and table) it names */
function contentsHtml(el){const C=el.contents,mt=r=>{const x=el.rows.find(y=>y.id===r);return x&&x.marked&&x.marked.title};
  return `<div class="lines toc">`+C.entries.map(e=>{const t=mt(e.row)?markHtml(mt(e.row)):esc(e.title||"");
    if(e.role==="title")return`<div class="ln tc-title" data-row="${esc(e.row)}">${t}</div>`;
    if(e.role==="column-head")return`<div class="ln tc-ch" data-row="${esc(e.row)}"><span></span><span class="tc-chp">${t}</span></div>`;
    if(e.role!=="entry")return`<div class="ln tc-o r-${esc(e.role||"")}" data-row="${esc(e.row)}">${t}</div>`;
    const L=(e.links||[])[0]||{},pg=e.page||"";
    const pn=!pg?"":L.pdf?`<button class="tc-pg${L.element?" el":""}" data-pdf="${L.pdf}" data-elref="${esc(L.element||"")}" data-tip="${esc(L.element?`opens ${L.name||L.element} on pdf page ${L.pdf}`:`pdf page ${L.pdf}${L.why?": "+L.why:""}`)}">${esc(pg)}</button>`
      :`<span class="tc-pg no" data-tip="${esc(L.why||"not linked")}">${esc(pg)}</span>`;
    return`<div class="ln tc-e lv-${esc(e.level||"")}" data-row="${esc(e.row)}" style="--d:${e.depth||0}"><span class="tc-lb">${esc(e.label||"")}</span><span class="tc-t">${t}</span>${e.leaders?'<span class="tc-dots"></span>':'<span class="tc-sp"></span>'}${pn}</div>`}).join("")+`</div>`}
document.addEventListener("click",async ev=>{const b=ev.target.closest(".tc-pg[data-pdf]");if(!b)return;ev.stopPropagation();
  await openPage(+b.dataset.pdf);if(b.dataset.elref)selectEl(b.dataset.elref,{pan:true})},true);
/* a picture printed among the text (▣: a drawn character form, a seal, a symbol) shown as the picture itself, cut from the scan */
function picHtml(el,row,col,html){const bs=el.pictures&&el.pictures[row]&&el.pictures[row][col];if(!bs||!bs.length||html.indexOf("▣")<0)return html;let k=0;
  return html.replace(/▣/g,()=>{const p=bs[k++];if(!p)return"▣";const b=Array.isArray(p)?p:p.box,id=p.id||"",tip=`<b>${id?"picture "+esc(id):"a picture printed here"}</b>`+
    (p.shows?`<br>${esc(p.shows)}`:"")+(p.corresponds?`<br>corresponds to ${esc(p.corresponds)}`:"")+`<br><span class="dim">box ${b.map(v=>Math.round(v)).join(" ")}</span>`;
    return`<img class="ipic" alt="▣" data-pic="${esc(id)}" data-box="${b.join(",")}" data-tip="${tip.replace(/"/g,"&quot;")}" src="/img?slug=${encodeURIComponent(el.slug||S.slug)}&page=${el.page||S.page}&box=${b.join(",")}&dpi=300">`})}
function linesHtml(el,mode){if(el.text&&el.text.figure)return figureHtml(el);return refLinks(el,linesHtml0(el,mode))}
/* One way to draw a line of text, wherever it is shown. A line typed with what it is before a bar ('title_1 | …', 'page | 50',
   '(1) table 22 | …': how head and note lines were typed) shows what is printed: the words, a note with its mark; what it is stays
   as the line's label, not as text. A footnote mark printed in the line is a link to its note, like a mark in a cell. */
function txtHtml(el,r,col){const raw=String(r.cells[col]??""),mk=r.marked&&r.marked[col];let src=mk||raw,lab="";
  const m=src.match(/^([^|<$]{1,28}?)\s+\|\s+/);
  if(m){lab=m[1].trim();src=src.slice(m[0].length);const fm=lab.match(/^(\(?(?:\d{1,2}|[a-z*†‡§])\)?)(?:\s|$)/i);if(fm&&!/^[a-z_]+\d*$/i.test(lab))src=fm[1]+" "+src}
  let h=picHtml(el,r.id,col,mk?markHtml(src):esc(src));
  const k=mk0(r.id,col);if(el.footnotes&&el.footnotes[k])h=fnWrap(el,k,h);
  return lab?`<span class="tlab" data-lab="${esc(lab)}">${h}</span>`:h}
const mk0=(r,c)=>r+"|"+(c||"");
function linesHtml0(el,mode){
  const col=el.columns[0].id,f=el.first;
  const L=(r,i)=>{const m=cellInfo(el,r.id,col);const tips=m.tip.slice();for(const n of el.rownotes[r.id]||[])tips.push(`<b>note n${n.n}</b>: ${esc(n.text)}`);for(const x of el.rowdoubts[r.id]||[])tips.push(`<b>doubt ${esc(x.id)}</b>: ${esc(x.reason)}`);
    const role=el.text&&el.text.roles&&el.text.roles[r.id];
    const grp=el.text&&(el.text.groups||[]).find(g=>g.rows&&g.rows.length>1&&g.rows.includes(r.id));
    return `<div class="ln${m.cls.includes("held")?" held":""}${role?" r-"+role:""}" data-row="${esc(r.id)}"${grp?` data-grp="${esc(grp.id)}"`:""}><span class="no">${i+1}</span><span class="tx ${m.cls.join(" ")}"${tips.length?` data-tip="${tips.join("\n\n").replace(/"/g,"&quot;")}"`:""}>${txtHtml(el,r,col)}</span></div>`};
  /* R72: a text is shown as its blocks (a paragraph as one running text, a heading as a heading), not one row per printed line;
     each printed line is still its own span inside, so it can be picked, commented and found on the scan */
  const P=el.paras||[];
  if((mode==="settled"||!f)&&P.length&&P.some(b=>b.rows.length>1||b.role!=="paragraph")&&!(el.text&&el.text.blocks)){
    const byId=new Map(el.rows.map(r=>[r.id,r]));const PI={"running-head":"panel-top","page-number":"file","running-foot":"panel-top",footnote:"asterisk",aside:"panel-left"};
    const S1=(r,last)=>{const m=cellInfo(el,r.id,col);const tips=m.tip.slice();for(const n of el.rownotes[r.id]||[])tips.push(`<b>note n${n.n}</b>: ${esc(n.text)}`);for(const x of el.rowdoubts[r.id]||[])tips.push(`<b>doubt ${esc(x.id)}</b>: ${esc(x.reason)}`);
      let h=txtHtml(el,r,col);
      const t=String(r.cells[col]||""),brk=!last&&/[A-Za-zÀ-ÿ]-$/.test(t);      /* a word broken at the line's end runs on */
      if(brk)h=h.replace(/-(\s*(<\/[a-z]+>)*\s*)$/,'<span class="shy" data-tip="broken at the end of a printed line">-</span>$1');
      return `<span class="ln il${m.cls.includes("held")?" held":""}" data-row="${esc(r.id)}"><span class="tx ${m.cls.join(" ")}"${tips.length?` data-tip="${tips.join("\n\n").replace(/"/g,"&quot;")}"`:""}>${h}</span></span>${last||brk?"":" "}`};
    const inTab=P.filter(b=>b.role==="line").length;
    return `<div class="lines paras">`+P.map(b=>{const rs=b.rows.map(id=>byId.get(id)).filter(Boolean);if(!rs.length||b.role==="line"||b.role==="table")return"";
      const why=b.how==="layout"?`a block the layout model saw (${b.label})`:b.how==="type"?"told by the print: indent, a short last line, a centred line or a gap":b.how==="reading"?"a block of the reading":"not placed on the scan yet, so not joined to its paragraph";
      return `<div class="pb r-${esc(b.role)} h-${esc(b.how)}" data-blk="${esc(b.id)}">${PI[b.role]?`<span class="pbi" data-tip="${esc(b.role.replace("-"," "))}">${licon(PI[b.role])}</span>`:""}<span class="pbt" data-tip="${esc(`${b.role.replace("-"," ")}, ${rs.length} printed line${rs.length===1?"":"s"}: ${why}`)}">${rs.map((r,i)=>S1(r,i===rs.length-1)).join("")}</span></div>`}).join("")+(inTab?`<div class="pbheld" data-tip="These lines are printed inside a table on this page (its column heads, typed here again as text). The table holds them; they are not shown as text.">${licon("table-2")}<span>${inTab} line${inTab===1?"":"s"} printed in the table</span></div>`:"")+"</div>"}
  if(mode==="settled"||!f)return `<div class="lines">`+el.rows.map(L).join("")+"</div>";
  const fc=f.columns[0].id;const frows=f.rows;
  const fl=frows.map((r,i)=>`<div class="ln"><span class="no">${i+1}</span><span class="tx${f.only_first.some(x=>x.startsWith(r.id))?" only":""}">${esc(r.cells[fc])}</span></div>`).join("");
  if(mode==="first")return `<div class="lines">${fl}</div>`;
  if(mode==="diff"){const dm=new Map(f.diffs.map(d=>[d.row,d]));return `<div class="lines">`+el.rows.map((r,i)=>{const d=dm.get(r.id);return d?L(r,i).replace('<span class="tx ','<span class="tx dif ').replace('</span></div>',`</span><span class="tx dim" style="flex:none;max-width:40%"><s>${esc(d.other)}</s></span></div>`):L(r,i)}).join("")+"</div>"}
  return `<div style="display:flex;gap:14px"><div class="lines" style="flex:1"><div class="dim">first reading</div>${fl}</div><div class="lines" style="flex:1"><div class="dim">settled</div>${el.rows.map(L).join("")}</div></div>`;
}
/* rows with an answer (R55) or a coverage note get a small mark on their label; the answer opens from it */
function markAnswers(){const tw=$("#tw"),el=S.el;if(!tw||!el)return;
  const byRow=new Map();for(const a of el.answers||[])for(const r of a.rows||[]){if(!byRow.has(r))byRow.set(r,[]);byRow.get(r).push(a)}
  const covRow=new Set(Object.keys(el.coverage||{}).map(k=>k.split("|")[0]));
  tw.querySelectorAll("tr[data-row]").forEach(tr=>{const r=tr.dataset.row,l=tr.querySelector("td.l");if(!l||l.querySelector(".amk"))return;
    const as=byRow.get(r)||[],cv=covRow.has(r);if(!as.length&&!cv)return;
    const cov=cv?Object.entries(el.coverage).filter(([k])=>k.startsWith(r+"|")).flatMap(([,v])=>v).map(n=>n.text).filter(Boolean):[];
    l.insertAdjacentHTML("beforeend",as.length?`<button class="amk" data-ans="${esc(as[0].id)}" data-tip="${esc(`<b>${esc(as[0].question)}</b><br>${esc(as[0].summary||"")}${as.length>1?`<br>+${as.length-1} more`:""}${cov.length?`<br><br>${cov.map(esc).join("<br>")}`:""}`)}">${licon("search")}</button>`
      :`<span class="amk cv" data-tip="${esc(cov.map(esc).join("<br>"))}">${licon("map")}</span>`)})}
/* a display continued over several lines (= … / = …) is set as printed: the lines aligned at their relation sign */
function alignEq(){const by={};document.querySelectorAll('.ln[data-grp]').forEach(l=>{(by[l.dataset.grp]=by[l.dataset.grp]||[]).push(l)});
  for(const ls of Object.values(by)){const xs=ls.map(l=>{const k=l.querySelector(".katex-display>.katex,.mk-disp .katex");if(!k)return null;
      k.style.paddingLeft="0";k.style.textAlign="left";k.parentElement.style.textAlign="left";const rel=[...k.querySelectorAll(".mrel")].find(x=>/^[=<>≤≥≈]$/.test(x.textContent.trim()));
      return rel?{k,x:rel.getBoundingClientRect().left-k.getBoundingClientRect().left}:null});
    const ok=xs.filter(Boolean);if(ok.length<2)continue;const mx=Math.max(...ok.map(o=>o.x));
    for(const o of ok)o.k.style.paddingLeft=`calc(2em + ${mx-o.x}px)`}}
function bindRows(){
  requestAnimationFrame(alignEq);markAnswers();const tw=$("#tw");if(!tw)return;
  tw.onmouseover=e=>{linkHover(e.target);const r=e.target.closest("[data-row]");if(!r||!S.rows)return;const p=S.rows.rows[r.dataset.row];
    /* a row printed over several lines (a paragraph round a figure): the band follows its lines, as the focus does */
    /* one box per row: the row's own box (its lines, or the box recorded for it) before the rough placement of rows */
    const lc=S.cells&&S.cells.cells&&S.cells.cells.find(x=>x.row===r.dataset.row&&(Array.isArray(x.boxes)&&x.boxes.length>1||x.box&&x.how!=="grid"));
    if(lc&&Array.isArray(lc.boxes)&&lc.boxes.length>1){const ls=lc.boxes.slice().sort((a,b)=>a[1]-b[1]);band("#band",uniBox(ls),stairPts(ls))}
    else if(lc)band("#band",lc.box,null);else band("#band",p?p.box:null,p?p.poly:null);
    if(p&&!r.dataset.tip){}};
  tw.onmouseleave=()=>{band("#band",null);linkClear()};
  tw.onclick=e=>{if(e.ctrlKey||e.metaKey||e.shiftKey){   /* add to the selection (R32): a cell, a line, a header cell */
      const th=e.target.closest("th[data-hk]"),td=e.target.closest("td[data-cell]"),r=e.target.closest("[data-row]");
      if(th)multiToggle(headTarget(th.dataset.hk));
      else if(td)multiToggle(cellTarget(td.dataset.cell));else if(r)multiToggle(rowTarget(r.dataset.row));
      getSelection().removeAllRanges();return}
    const th=e.target.closest("th[data-hk]");if(th){selectHead(th.dataset.hk,{scan:true});return}
    const td=e.target.closest("td[data-cell]");pick(td||e.target.closest("[data-row]"));
    if(S.focus&&!(td&&td.classList.contains("fx")))focusClear();
    if(td&&S.cells&&S.cells.pinned&&S.cells.cells.some(c=>cellKey(c)===td.dataset.cell)){selectCell(td.dataset.cell,{table:true,scan:true});return}
    const r=e.target.closest("[data-row]");if(!r)return;const f=rowFocus(r.dataset.row,{tag:false});if(f.boxes.length)focusSet(f,{pan:true,scroll:false})};
}

