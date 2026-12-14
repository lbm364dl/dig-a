// load the viewer's js in a stub world, then draw a table element (JSON file) in a mode and check the grid is rectangular
const fs=require('fs'),vm=require('vm'),path=require('path');
const root=process.argv[2],elFile=process.argv[3],mode=process.argv[4]||'settled',struct=process.argv[5]==='struct';
const parts=fs.readFileSync(path.join(root,'parts.txt'),'utf8').split('\n').map(s=>s.trim()).filter(s=>s.endsWith('.js'));
const stub=()=>new Proxy(function(){},{get:(t,k)=>k===Symbol.toPrimitive?(()=>''):k==='length'?0:k===Symbol.iterator?function*(){}:stub(),apply:()=>stub(),construct:()=>stub(),set:()=>true});
const ctx={console,setTimeout:()=>0,setInterval:()=>0,clearTimeout:()=>0,requestAnimationFrame:()=>0,fetch:()=>new Promise(()=>{}),
  document:stub(),window:stub(),navigator:stub(),localStorage:{getItem:()=>null,setItem:()=>{}},sessionStorage:{getItem:()=>null,setItem:()=>{}},
  location:{hash:'',search:'',pathname:'/'},history:stub(),matchMedia:()=>({matches:false,addEventListener(){},addListener(){}}),
  ResizeObserver:function(){return stub()},MutationObserver:function(){return stub()},IntersectionObserver:function(){return stub()},
  getComputedStyle:()=>stub(),innerWidth:1400,innerHeight:900,addEventListener(){},EventSource:function(){return stub()},Image:function(){return stub()},URL,URLSearchParams,performance:{now:()=>0}};
ctx.globalThis=ctx;vm.createContext(ctx);
let src=parts.map(p=>fs.readFileSync(path.join(root,p),'utf8')).join('\n');
src+='\n;globalThis.__draw=(el,mode,st)=>{S.struct=st;return tableHtml(el,mode)};';
try{vm.runInContext(src,ctx,{filename:'viewer.js'})}catch(e){console.error('load error (continuing):',e.message)}
const el=JSON.parse(fs.readFileSync(elFile,'utf8'));
let html;try{html=ctx.__draw(el,mode,struct)}catch(e){console.log('DRAW ERROR',e.stack.split('\n').slice(0,3).join(' | '));process.exit(1)}
// per table section, laid out as a browser lays a table out: each line's width, and how many cells land on a place a cell from a line above already holds
let overlaps=0;
function widths(sec){const rows=[...sec.matchAll(/<tr[^>]*>([\s\S]*?)<\/tr>/g)].map(m=>m[1]);const held=rows.map(()=>new Set()),out=[];
  rows.forEach((tr,i)=>{let p=0;for(const c of tr.matchAll(/<t[dh]([^>]*)>/g)){const a=c[1];const cs=+(a.match(/colspan="(\d+)"/)||[0,1])[1],rs=+(a.match(/rowspan="(\d+)"/)||[0,1])[1];
      while(held[i].has(p))p++;
      for(let k=0;k<cs;k++){if(held[i].has(p+k))overlaps++;for(let q=0;q<rs&&i+q<rows.length;q++)held[i+q].add(p+k)}
      p+=cs}
    out.push(Math.max(-1,...held[i])+1)});return out}
const thead=(html.match(/<thead>([\s\S]*?)<\/thead>/)||[,''])[1],tbody=(html.match(/<tbody>([\s\S]*?)<\/tbody>/)||[,''])[1];
const labels=[...tbody.matchAll(/<tr[^>]*data-row="([^"]+)"[^>]*>([\s\S]*?)<\/tr>/g)].flatMap(m=>[...m[2].matchAll(/<td class="[^"]*lblp[^"]*" rowspan="(\d+)"[^>]*><span class="vs">([^<]*)</g)].map(x=>({row:m[1],lines:+x[1],text:x[2]})));
const H=widths(thead),B=widths(tbody);console.log(JSON.stringify({head:H,body:B,labels,overlaps}));
