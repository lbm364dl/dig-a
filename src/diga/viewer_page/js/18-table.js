function renderRowNote(){const n=$("#rown");if(!n)return;
  if(!S.rows||S.rows.why)n.textContent="";
  else{const v=Object.values(S.rows.rows);const approx=v.some(x=>x.approx);n.textContent=v.length?(approx?"≈ rows placed roughly":""):"";n.dataset.tip=v.length?"Hover a row to see its line on the scan"+(approx?" (placed from the rough layer: approximate)":""):"No row positions for this element"}}
function rowAttrs(el,r){return ` data-row="${esc(r.id)}"`}
/* ---- the faithful layer (docs/faithful.md): drawn as printed, never resolved ---- */
const ROLE_WORD={section:"heading over the table",item:"item heading",data:"data",subtotal:"subtotal",total:"total",carried:"carried from the page before",note:"note",units:"units line"};
function structOf(el){ /* the header, roles and spans the viewer can draw; a span over columns the table no longer has, or not side by side, is drawn flat */
  const s=el.structure||{},ids=el.columns.map(c=>c.id),spans={},used={},under={},rowIds=new Set(el.rows.map(r=>r.id));
  for(const x of s.spans||[]){const idx=x.cols.map(c=>ids.indexOf(c)),a=Math.min(...idx),b=Math.max(...idx);
    const rows=(x.rows||[x.row]).filter(r=>rowIds.has(r));   /* a span DOWN rows: one merged cell over these lines (a brace) */
    if((x.cols.length<2&&rows.length<2)||idx.some(i=>i<0)||b-a+1!==idx.length||!x.cols.includes(x.anchor))continue;
    const cs=ids.slice(a,b+1);if(rows.some(r=>cs.some(c=>(used[r]||new Set()).has(c))))continue;
    for(const r of rows){const u=used[r]||(used[r]=new Set());cs.forEach(c=>u.add(c))}
    for(const r of rows.slice(1)){const u=under[r]||(under[r]=new Set());cs.forEach(c=>u.add(c))}
    (spans[x.row]=spans[x.row]||[]).push({...x,cols:cs,rows})}
  const header=s.header||[];
  return {header,depth:Math.max(s.header_depth||0,...header.map(h=>h.levels[1])),problems:s.header_problems||[],roles:s.roles||{},spans,under,leaf:s.leaf_heads||{}}}
const headText=t=>String(t??"").replace(/\s*\/\s*/g," ").replace(/[.:,\s]+$/,"").trim();
function spanWords(el,ST,s){ /* "printed across au brut and au net (COMMERCE GÉNÉRAL › QUANTITÉS importées), centred, held in the au brut column" */
  const name=c=>{const others=s.cols.filter(o=>o!==c);
    const own=ST.header.filter(h=>h.cols.includes(c)&&!others.some(o=>h.cols.includes(o))).sort((a,b)=>a.levels[0]-b.levels[0]);
    return own.length?headText(own[0].text):headText((el.columns.find(x=>x.id===c)||{}).name||c)};
  const names=s.cols.map(name),common=ST.header.filter(h=>s.cols.every(c=>h.cols.includes(c))).sort((a,b)=>a.levels[0]-b.levels[0]).map(h=>headText(h.text));
  const list=names.length<3?names.join(" and "):names.slice(0,-1).join(", ")+" and "+names[names.length-1];
  const al={left:"set to the left",right:"set to the right"}[s.align]||"centred";
  const rows=s.rows||[s.row];
  if(rows.length>1)return `printed once for ${rows.length} lines${s.cols.length>1?", across "+list:""} (a brace, or a figure set between the lines), held on the first line in the ${names[s.cols.indexOf(s.anchor)]} column. One figure for these lines together: not a value of one line alone`;
  return `printed across ${list}${common.length?" ("+common.join(" › ")+")":""}, ${al}, held in the ${names[s.cols.indexOf(s.anchor)]} column. One figure over these columns: not a value of that column alone`}
/* a unit line in the printed head ("fr. c.", "Quint¹ métr.", "( . . . 1 000 hectares . . . )", "Millions £"): drawn quieter */
const isUnitHead=t=>{t=String(t??"").trim();return t.length<48&&(/^\(.*\)\.?$/.test(t)||/^(fr\.|francs?\b|mille\b|milliers?\b|quint|millions?\b|thousands?\b|tons?\b|tonnes?\b|metric\b|kg\b|kilo|hectol|hectares?\b|ha\b|acres?\b|bushels?\b|cwt|lbs?\b|£|\$|%|per\s?cent|gulden|fl\.|guilders?\b|in\s+1[ .,]?000|1[ .,]?000\b)/i.test(t))};
function headHtml(el,ST){ /* the printed header: one row per header line, each cell over its columns and lines; the column ids as a last line only with Structure on (R35) */
  const cols=el.columns,ids=cols.map(c=>c.id),N=ids.length,D=ST.depth;
  const tipOf=(text,cs,lv)=>esc(`<b>printed header</b>: ‘${esc(text)}’\nover ${cs.length>1?`${cs.length} columns, ${esc(cs[0])} to ${esc(cs[cs.length-1])}`:"column "+esc(cs[0])}${lv?`, header line${lv[0]===lv[1]?" "+lv[0]:`s ${lv[0]} to ${lv[1]}`}`:""}\nclick to show it on the scan`);
  if(!ST.header.length||!D){
    const th=cols.map((c,i)=>`<th class="${i===0?"l":""}" data-hk="${esc(headKey({text:c.name,cols:[c.id]}))}" data-cols="${esc(c.id)}" data-tip="${esc(esc(c.id))}">${esc(c.name)}</th>`).join("");
    return {printed:false,html:`<tr><th class="ix">#</th>${th}</tr>`,note:el.kind==="table"&&(el.role||"table")==="table"&&N>1?`<div class="hnote" data-tip="The column names are shown. The header as printed (its lines and the cells spanning columns) is recorded with dig-a header or dig-a structure">no printed header recorded</div>`:""}}
  const occ=Array.from({length:D},()=>Array(N).fill(false)),start={},bad=[];
  const list=ST.header.map(h=>({h,idx:h.cols.map(c=>ids.indexOf(c))})).sort((a,b)=>a.h.levels[0]-b.h.levels[0]||Math.min(...a.idx)-Math.min(...b.idx));
  for(const x of list){const {h,idx}=x,a=Math.min(...idx),b=Math.max(...idx),t=h.levels[0]-1,u=h.levels[1]-1;
    if(idx.some(i=>i<0)||b-a+1!==idx.length||t<0||u<t){bad.push(h);continue}
    let free=true;for(let l=t;l<=u;l++)for(let i=a;i<=b;i++)if(occ[l][i])free=false;
    if(!free){bad.push(h);continue}
    for(let l=t;l<=u;l++)for(let i=a;i<=b;i++)occ[l][i]=true;start[t+","+a]={h,a,b}}
  let html="";
  /* R35: the column ids are an internal name: drawn as a last header line only with Structure on, otherwise in the tooltip */
  const B=S.struct?"":" bot";
  for(let l=0;l<D;l++){let tr=l===0?`<th class="ix${B}" rowspan="${D+(S.struct?1:0)}">#</th>`:"";
    for(let i=0;i<N;i++){const x=start[l+","+i];
      if(x){const h=x.h,cs=ids.slice(x.a,x.b+1),rs=h.levels[1]-h.levels[0]+1,hk=headKey(h);
        tr+=`<th${cs.length>1?` colspan="${cs.length}"`:""}${rs>1?` rowspan="${rs}"`:""} class="${cs.length>1?"wide":i===0?"l":""}${h.levels[1]<D&&cs.length>1?" gr":""}${h.levels[1]>=D?B:""}${h.levels[1]>=D&&h.levels[0]>1&&isUnitHead(h.text)?" unit":""}${S.selHead===hk?" hsel":""}" data-hk="${esc(hk)}" data-cols="${esc(cs.join(" "))}" data-tip="${tipOf(h.text,cs,h.levels)}">${headMarks(h,cs,esc(h.text).split(" / ").join("<br>"))}</th>`;continue}
      if(!occ[l][i])tr+=`<th class="gap${l===D-1?B:""}"></th>`}
    html+=`<tr>${tr}</tr>`}
  if(S.struct)html+=`<tr class="ids">${cols.map(c=>`<th data-cols="${esc(c.id)}" data-tip="${esc(`column <b>${esc(c.id)}</b>, as refs name it${(ST.leaf[c.id]||[]).length?"\nprinted head: "+esc(ST.leaf[c.id].map(headText).join(" › ")):""}`)}">${esc(c.id)}</th>`).join("")}</tr>`;
  const probs=ST.problems.concat(bad.map(h=>`‘${h.text}’ cannot be drawn where it is recorded (${h.cols.join(", ")}, lines ${h.levels.join("-")})`));
  return {printed:true,html,note:probs.length?`<div class="elwarn" style="padding:0 0 3px">Printed header: ${probs.map(esc).join(" | ")}</div>`:""}}
function fixSpanDiffs(el){ /* a figure printed across columns that the other reading put in one of them is the same figure: not a difference */
  const f=el.first;if(!f||f.spanSame)return;f.spanSame={};
  const sp=(el.structure&&el.structure.spans)||[];if(!sp.length)return;
  const cells=Object.fromEntries(el.rows.map(r=>[r.id,r.cells])),blank=v=>!String(v??"").trim(),drop=new Set();
  for(const s of sp){const c=cells[s.row];if(!c)continue;
    const ds=new Map(f.diffs.filter(d=>d.row===s.row&&s.cols.includes(d.col)).map(d=>[d.col,d]));if(!ds.size)continue;
    const other=s.cols.map(k=>ds.has(k)?ds.get(k).other:c[k]),mine=s.cols.map(k=>c[k]).filter(v=>!blank(v)),theirs=other.filter(v=>!blank(v));
    if(mine.length===1&&theirs.length===1&&String(mine[0]).trim()===String(theirs[0]).trim()){
      for(const k of ds.keys())drop.add(mk(s.row,k));f.spanSame[mk(s.row,s.anchor)]=s.cols[other.findIndex(v=>!blank(v))]}}
  if(drop.size)f.diffs=f.diffs.filter(d=>!drop.has(mk(d.row,d.col)))}
/* R35: figures on a common edge. Per column of figures: the widest decimal part (a separator and 1-2 digits; 3 digits are
   thousands), the widest trailing mark and footnote key; each cell pads on the right by what it lacks, so units, decimals and
   thousands line up whatever the print's convention, and a key hangs to the right of the figure without pushing it */
const isFig=v=>{v=String(v??"").trim();return !!v&&!isText(v)&&/\d/.test(v)};
const figFrac=v=>{const m=String(v??"").trim().match(/[.,·]\d{1,2}(?=\D*$)/);return m?m[0].length:0};
const figTail=v=>{const m=String(v??"").trim().match(/\D*$/);return m?m[0].length:0};
function figPlan(el){const plan={};
  for(const c of el.columns.slice(1)){let n=0,t=0,F=0,T=0,K=0;
    for(const r of el.rows){const v=r.cells[c.id];if(!String(v??"").trim())continue;t++;if(!isFig(v))continue;n++;
      F=Math.max(F,figFrac(v));T=Math.max(T,figTail(v));const k=el.keys[mk(r.id,c.id)];if(k)K=Math.max(K,String(k).length)}
    if(n&&n>=t*.6)plan[c.id]={F,T,K}}
  return plan}
function figPad(p,v){const fig=isFig(v);const d=(p.F-(fig?figFrac(v):0))+.5*(p.T-(fig?figTail(v):0))+.75*p.K;return Math.max(0,Math.round(d*100)/100)}
function tableHtml(el,mode){
  const cols=el.columns,f=el.first;
  const th=cols.map((c,i)=>`<th class="${i===0?"l":""}" data-tip="${esc(c.id)}">${esc(c.name)}</th>`).join("");
  const rowCls=r=>el.rowdoubts[r.id]?"rowdoubt":"";
  const dif=new Map();if(f)for(const d of f.diffs)dif.set(mk(d.row,d.col),d);
  const inv={};if(f)for(const [a,b] of Object.entries(f.rowmap))inv[b]=a;
  const icol={};if(f)for(const [a,b] of Object.entries(f.colmap))icol[b]=a;
  const FP=mode==="settled"||mode==="diff"?figPlan(el):{};
  /* one settled cell; x (optional) draws it over several columns: x.cols (the grid columns it covers), x.anchor (the one holding
     the value), x.align, x.wide (a heading's label run across the rest of the row), x.say (plain words for the tooltip) */
  const settledCell=(r,c,j,d,x)=>{x=x||{};const cs=x.cols||[c.id],at=x.anchor||c.id;
    const m={cls:[],tip:[]};if(x.say)m.tip.push(esc(x.say));
    for(const k of [at,...cs.filter(y=>y!==at)]){const mi=cellInfo(el,r.id,k);for(const y of mi.cls)if(!m.cls.includes(y))m.cls.push(y);m.tip.push(...mi.tip)}
    const cls=m.cls.slice();const v=r.cells[at];if(isText(v))cls.push("tx");let h=cellHtml(el,r.id,at,v);
    /* R94: a repeat mark stays as printed; the value it stands for is shown beside it, faint, and said in the tooltip */
    {const rp=el.repeats&&el.repeats[r.id+"|"+at];if(rp){cls.push("rpt");if(rp.value!=null)h+=`<span class="rpv">${esc(rp.value)}</span>`;
      m.tip.push(rp.said?`<b>a repeat mark</b>: it stands for ‘${esc(rp.value)}’, says ${esc(rp.said)}${rp.seen?` (${esc(rp.seen)})`:""}`:rp.from?`<b>same as above</b>: ${rp.part?`read against line ${el.rows.findIndex(y=>y.id===rp.from)+1}, the mark ${esc(rp.mark)} stands for its words: ‘${esc(rp.value)}’`:`the print repeats ‘${esc(rp.value)}’ with the mark ${esc(rp.mark)} (from line ${el.rows.findIndex(y=>y.id===rp.from)+1})`}`
        :rp.either&&rp.either.length?`<b>a repeat mark, not settled</b>: the value above is itself written with a mark, and the print uses this both ways: ${rp.either.map(x=>"‘"+esc(x)+"’").join(" or ")}`
        :`<b>a repeat mark</b> with nothing it can be read against on this page`)}}
    if(j===0||x.wide){for(const i of el.rowdoubts[r.id]||[])m.tip.push(`<b>doubt on the row ${esc(i.id)}</b>: ${esc(i.reason)}`);
      for(const n of el.rownotes[r.id]||[]){m.tip.push(`<b>note n${n.n}</b>: ${esc(n.text)}`);cls.push("note")}}
    const ds=mode==="diff"?cs.map(k=>dif.get(mk(r.id,k))).filter(Boolean):[];
    if(ds.length){h=`<s>${ds.map(y=>esc(y.other)||"(blank)").join(" | ")}</s>${h}`;cls.push("dif");m.tip.push("<b>first reading</b>: "+ds.map(y=>(cs.length>1?esc(y.col)+" ":"")+(esc(y.other)||"(blank)")).join(", "))}
    const same=mode==="diff"&&f&&f.spanSame&&f.spanSame[mk(r.id,at)];
    if(same)m.tip.push(`<b>first reading</b>: the same figure, put in the ${esc(headText((cols.find(y=>y.id===same)||{}).name||same))} column alone (not a difference)`);
    if(mode==="diff"&&f&&!f.rowmap[r.id])cls.push("add");
    if(x.wide){cls.push("wide");h=`<span class="wl">${h}</span>`}else if(cs.length>1||(x.rows||[]).length>1){cls.push("span");if(cs.length<=1){cls.push("vspan");h=`<span class="vs">${h}</span>`}}
    let al=(cs.length>1||(x.rows||[]).length>1)&&!x.wide?` style="text-align:${{left:"left",right:"right"}[x.align]||"center"}"`:"";
    if(!al&&!x.wide&&j>0&&FP[at]&&!isText(v)&&mode!=="diff"){cls.push("dn");const p=figPad(FP[at],v);if(p)al=` style="--dp:${p}ch"`}
    const rs=x.rows||[r.id],cover=rs.flatMap(q=>cs.map(k=>mk(q,k)));
    return `<td${cs.length>1?` colspan="${cs.length}"`:""}${rs.length>1?` rowspan="${rs.length}"`:""}${cover.length>1?` data-cover="${esc(cover.join(" "))}"`:""} data-cell="${esc(r.id)}|${esc(at)}" class="${j===0&&!x.wide?"l ":""}${cls.join(" ")}"${al}${m.tip.length?` data-tip="${m.tip.join("\n\n").replace(/"/g,"&quot;")}"`:""}>${h}</td>`};
  if(mode==="settled"||mode==="diff"){
    const ST=structOf(el),ids=cols.map(c=>c.id);
    const rowHtml=(r,i)=>{
      const ro=ST.roles[r.id]||{role:"data",recorded:false};
      const rb=ro.role!=="data"?`<span class="rb${ro.recorded?"":" inf"}" data-tip="${esc(ro.recorded?`this line's role, as recorded: <b>${ROLE_WORD[ro.role]||ro.role}</b>${ro.wide?", its label printed across the table":""}`:`this line's role is <b>guessed</b> from the line (nothing recorded): ${ROLE_WORD[ro.role]||ro.role}`)}">${esc(ro.role)}</span>`:"";
      let tds;
      const filled=ids.filter(k=>String(r.cells[k]??"").trim());
      const lab=ro.wide&&(ro.role==="section"||ro.role==="item")?ids.findIndex(k=>isText(r.cells[k])):-1;
      if(lab>=0&&filled.every(k=>ids.indexOf(k)<=lab))   // a heading printed across the table: its label runs over the rest of the row
        tds=cols.slice(0,lab).map((c,j)=>settledCell(r,c,j,dif.get(mk(r.id,c.id)))).join("")+settledCell(r,cols[lab],lab,null,{cols:ids.slice(lab),anchor:ids[lab],wide:true});
      else{const start=new Map((ST.spans[r.id]||[]).map(s=>[s.cols[0],s])),skip=new Set(ST.under[r.id]||[]);
        tds=cols.map((c,j)=>{if(skip.has(c.id))return "";const s=start.get(c.id);
          if(s){s.cols.forEach(k=>skip.add(k));return settledCell(r,c,j,null,{cols:s.cols,rows:s.rows,anchor:s.anchor,align:s.align,say:spanWords(el,ST,s)})}
          return settledCell(r,c,j,dif.get(mk(r.id,c.id)))}).join("")}
      return `<tr class="${rowCls(r)} r-${esc(ro.role)}"${rowAttrs(el,r)}><td class="ix">${i+1}${rb}</td>${tds}</tr>`};
    const hd=headHtml(el,ST);
    const nest=Object.values(ST.roles).some(x=>x.role==="item"||x.role==="section");
    return hd.note+`<table class="t dal${hd.printed?" ph":""}${nest?" nest":""}"><thead>${hd.html}</thead><tbody>`+el.rows.map(rowHtml).join("")+"</tbody></table>"
      +(mode==="diff"&&f&&f.only_first.length?`<div class="sect"><h3>rows only in the first reading</h3>${f.only_first.map(x=>`<div class="mono">${esc(x)}</div>`).join("")}</div>`:"");
  }
  // first reading, or side by side: the first reading's own rows and columns
  const fc=f.columns,fcells=Object.fromEntries(f.rows.map(r=>[r.id,r.cells]));
  const fdif=new Set(f.diffs.map(d=>mk(d.first_row,d.first_col)));
  const matchedFirstRows=new Set(Object.values(f.rowmap));
  const firstCell=(rid,c,j,show)=>{const v=(fcells[rid]||{})[c.id];const d=fdif.has(mk(rid,c.id));
    return `<td class="${j===0?"l ":""}${isText(v)?"tx ":""}${d?"dif":""}${!matchedFirstRows.has(rid)?" only":""}">${esc(v??"")}</td>`};
  if(mode==="first"){
    return `<div class="dim" style="padding:2px 0 6px">first reading ${esc(f.reader||"")} ${esc((f.model||"").split("/").pop())} · ${esc(f.made)} · ${f.rows.length} rows × ${fc.length} columns. Orange: the settled value differs. Red: row not in the settled content.</div>`+
      `<table class="t"><thead><tr><th class="ix">#</th>${fc.map((c,i)=>`<th class="${i===0?"l":""}">${esc(c.name)}</th>`).join("")}</tr></thead><tbody>`+
      f.rows.map((r,i)=>`<tr data-row="${esc(inv[r.id]||"")}"><td class="ix">${i+1}</td>${fc.map((c,j)=>firstCell(r.id,c,j)).join("")}</tr>`).join("")+"</tbody></table>";
  }
  // side by side, aligned: settled rows in order; first-only rows after the previous matched row
  const order=[];const after={};let prev=null;
  for(const r of f.rows){if(inv[r.id]){prev=inv[r.id]}else{(after[prev||""]=after[prev||""]||[]).push(r.id)}}
  for(const x of after[""]||[])order.push({first:x});
  for(const r of el.rows){order.push({row:r,first:f.rowmap[r.id]});for(const x of after[r.id]||[])order.push({first:x})}
  const pairs=cols.map((c,j)=>({c,fcol:f.colmap[c.id]?fc.find(x=>x.id===f.colmap[c.id]):null,j}));
  let html=`<table class="t cmp"><thead><tr><th class="ix"></th><th class="grp" colspan="${pairs.length}">first reading (${esc(f.reader||"")}${f.model?" "+esc(f.model.split("/").pop()):""})</th><th class="grp sep" colspan="${pairs.length}">settled</th></tr>
   <tr><th class="ix">#</th>${pairs.map((p,i)=>`<th class="${i===0?"l":""}">${esc(p.fcol?p.fcol.name:"")}</th>`).join("")}${pairs.map((p,i)=>`<th class="${i===0?"l ":""}${i===0?"sep":""}" data-tip="${esc(p.c.id)}">${esc(p.c.name)}</th>`).join("")}</tr></thead><tbody>`;
  order.forEach((o,i)=>{
    const L=pairs.map((p,j)=>{if(!o.first)return `<td class="${j===0?"l ":""}add"></td>`;const d=fdif.has(mk(o.first,p.fcol?p.fcol.id:"-"));
      return `<td class="${j===0?"l ":""}${d?"dif":""}${o.row?"":" only"}">${p.fcol?esc((fcells[o.first]||{})[p.fcol.id]??""):""}</td>`}).join("");
    const R=pairs.map((p,j)=>{if(!o.row)return `<td class="${j===0?"sep ":""}only"></td>`;const m=cellInfo(el,o.row.id,p.c.id);const d=dif.get(mk(o.row.id,p.c.id));if(d)m.cls.push("dif");if(!o.first)m.cls.push("add");
      return `<td class="${j===0?"sep l ":""}${m.cls.join(" ")}"${m.tip.length?` data-tip="${m.tip.join("\n\n").replace(/"/g,"&quot;")}"`:""}>${cellHtml(el,o.row.id,p.c.id,o.row.cells[p.c.id])}</td>`}).join("");
    html+=`<tr data-row="${esc(o.row?o.row.id:"")}"><td class="ix">${i+1}</td>${L}${R}</tr>`});
  return html+"</tbody></table><div class='dim' style='padding:6px 0'>Left: first reading, with the settled columns it maps to. Orange: cells that differ. Green on the left: row only in settled; red: row only in the first reading.</div>";
}
