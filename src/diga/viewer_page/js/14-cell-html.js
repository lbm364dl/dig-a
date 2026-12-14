function markHtml(t){let h=esc(t);
  h=h.replace(/\$\$([\s\S]+?)\$\$/g,(_,m)=>`<span class="mk-disp">${texOf(m,true)}</span>`).replace(/\$([^$]+)\$/g,(_,m)=>texOf(m,false)).replace(/\[([^\]]+)\]\{\.(?:smallcaps|small-caps|sc)\}/g,'<span class="mk-sc">$1</span>')
   .replace(/\[([^\]]+)\]\{\.spaced\}/g,'<span class="mk-sp">$1</span>').replace(/\[([^\]]+)\]\{\.[\w-]+\}/g,"$1")
   .replace(/\*\*([^*]+)\*\*/g,"<strong>$1</strong>").replace(/(^|[^*\\])\*([^*]+)\*/g,"$1<em>$2</em>").replace(/\^([^^\s][^^]*)\^/g,"<sup>$1</sup>").replace(/~([^~\s][^~]*)~/g,"<sub>$1</sub>").replace(/\\([*^~$\[\]])/g,"$1");
  return h}
function cellMarked(el,r,c){if(!el._mk){el._mk={};for(const row of el.rows||[])if(row.marked)el._mk[row.id]=row.marked}return el._mk[r]&&el._mk[r][c]}
function cellHtml(el,r,c,v){
  const k=mk(r,c);const mt=cellMarked(el,r,c);let h=markHtml(mt||(v??""));const key=el.keys[k];const fs=el.footnotes&&el.footnotes[k];
  if(fs&&!key)h=fnWrap(el,k,h);
  if(el.xrefs)h=xrWrap(el,h,r,c);
  /* a mark set aside from its figure is shown on the side the table prints its marks (before or after the figure), as a bare raised mark */
  if(key){const f=fs&&fs.find(x=>!x.missing),pre=el.key_side==="before";
    const sp=`<span class="key${pre?" pre":""}${fs?" fnk":""}${fs&&!f?" miss":""}"${fnAt(f)}${fs?"":` data-tip="footnote mark printed with the figure"`}>${esc(keyDrawn(key))}</span>`;
    h=pre?sp+h:h+sp}
  const mn=el.meanings&&el.meanings[k];
  if(mn&&mn.length)h=`<span class="mean${mn.some(m=>m.inferred)?" inf":""}" aria-label="${esc(esc(mn.map(meanSays).join(". ")))}">${h}</span>`;
  return h;
}
function meanSays(m){return`${m.mark}  ${m.means||m.words}${m.inferred?" (inferred from the book's sums, not printed)":m.words?`: the book says “${m.words}”`:""}${m.scope&&m.scope!=="the book"?`, for ${m.scope}`:""}`}
function meanChip(m){return`<span class="mchip${m.inferred?" inf":""}" data-tip="${esc(esc(meanSays(m)))}"><b>${esc(m.mark)}</b>${esc(m.means||m.words||"")}</span>`}
function legendHtml(){
  return `<div class="legend"><span><i style="background:color-mix(in srgb,var(--held) 55%,var(--pane));color:var(--held-ink);font-weight:650">7?6</i>held digits</span><span><i style="color:var(--rep-ink);background-image:linear-gradient(-45deg,var(--rep-mark,#2f7a4f) 4.5px,transparent 4.5px)">12</i>corrected (green corner)</span>
  <span><i style="text-decoration:underline wavy var(--doubt) 1px;text-underline-offset:3px">12</i>open doubt</span><span><i><b style="color:var(--mis)">‡</b>12</i>misprint kept</span><span><i style="position:relative">12<b style="position:absolute;right:0;top:0;border:3.5px solid transparent;border-top-color:var(--faint);border-right-color:var(--faint)"></b></i>note (grey corner)</span><span><i style="position:relative">12<b style="position:absolute;left:0;top:0;border:4px solid transparent;border-top-color:var(--accent);border-left-color:var(--accent)"></b></i>comment</span><span><i style="background-image:linear-gradient(var(--line2),var(--line2));background-repeat:no-repeat;background-position:center bottom;background-size:100% 1px">1 234</i>one figure printed across columns</span><span><i style="outline:2px solid var(--accent);outline-offset:-2px">12</i>picked</span><span><i style="box-shadow:inset 0 0 0 2px #f59e0b">12</i>selected for one comment</span>
<span><i style="outline:1.5px solid #ff00c8;outline-offset:-2px">12</i>on the scan: printed line with figures that no cell holds (dotted: one figure only, shown with Slots)</span>
  <span><i style="position:relative;padding-right:10px">12<b style="position:absolute;right:1px;top:1px;width:6px;height:6px;border-radius:50%;background:#f59e0b"></b></i>a figure to check: the readers or the OCR read it otherwise (<kbd>,</kbd> <kbd>.</kbd> step through, <kbd>x</kbd> only these)</span><span><i style="padding-left:14px;position:relative"><b style="position:absolute;left:2px;color:var(--ocr-ok)">✓</b>12</i>the OCR differs, but checked against the print</span>
  <span><i style="color:var(--key)">12<sup>2)</sup></i>footnote key set apart</span><span><i style="background:var(--dif);color:var(--dif-ink)">12</i>differs from the first reading</span>
  <span style="color:var(--faint)">Hover any cell for what it holds and why.</span></div>`;
}

/* a mark as drawn: each mark of the cell without the closing bracket dig-a's readers add to a bare raised mark ('2)' is drawn 2), a
   bracketed one whole ('(1)'), and two marks kept apart ('1) 2)' is 1 2). A stopgap until marks are stored as printed (R151) */
function keyDrawn(key){return String(key).split(/\s+/).filter(Boolean).map(m=>m.replace(/^\^(.+)\^$/,"$1")).map(m=>m.includes("(")?m:m.replace(/\)$/,"")).join(" ")}