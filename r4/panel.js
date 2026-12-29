export function trainingPanel(authFetch, epoch = () => 0) {
  const originalEpoch=epoch();
  const host = document.createElement("div");
  const root = host.attachShadow({ mode: "closed" });
  root.innerHTML = `
<style>
*{box-sizing:border-box}button,input,select,textarea{font:inherit;color:inherit;background:transparent;border:1px solid #87939a80;border-radius:7px;padding:8px}
button{cursor:pointer}button:disabled{opacity:.45;cursor:default}
#open{position:fixed;bottom:14px;right:16px;z-index:80;background:#143c39;color:white;font:500 13px system-ui;padding:9px 14px}
dialog{width:min(710px,96vw);max-height:92vh;background:Canvas;color:CanvasText;color-scheme:light dark;border:1px solid #8886;border-radius:16px;padding:22px;font:14px/1.5 system-ui}
dialog::backdrop{background:#10182088}h2{margin:0;font-size:22px}h3{margin-bottom:6px;font-size:15px}
.row{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:10px 0}.row input[type=number]{display:block;width:115px}
textarea{width:100%;height:150px;font:13px/1.5 monospace}#why,#file{width:100%}
#start{background:#127262;color:white}#msg{padding:8px;background:#78949222;white-space:pre-wrap}
#log{max-height:180px;overflow:auto}small{overflow-wrap:anywhere}#close{float:right}
</style>
<button id="open">NYX training</button>
<dialog><button id="close">Close</button><h2>Decision model training</h2>
<small id="identity"></small>
<h3>One JSONL file per session</h3>
<input id="file" type="file" accept=".jsonl">
<div class="row"><input id="name" placeholder="Draft name" aria-label="Draft name">
<button id="copy">Save copy</button><button id="save">Overwrite</button>
<select id="draft" aria-label="Saved draft"></select><button id="load">Reopen</button></div>
<textarea id="source" aria-label="Review JSONL records" spellcheck="false"></textarea>
<div class="row"><label>Split seed<input id="split" type="number" value="42"></label>
<label>Training seed<input id="seed" type="number" value="17"></label>
<label>Epochs<input id="epochs" type="number" value="1"></label>
<label>Learning rate<input id="rate" type="number" value="0.001" step="0.0001"></label></div>
<div class="row"><button id="preview">Preview split</button><select id="resume" aria-label="Resume epoch"></select><select id="previous" aria-label="Compare with"></select></div>
<div id="msg" role="status">Review the examples before starting. The split preview precedes historical exclusions.</div>
<h3>Review</h3>
<input id="why" placeholder="Why these labels are appropriate" aria-label="Review rationale">
<p><label><input id="agree" type="checkbox"> I reviewed all labels and family links and have permission to use these examples.</label></p>
<div class="row"><button id="start" disabled>Start CPU training</button><button id="refresh">Refresh</button></div>
<h3>Training history</h3><div id="log"></div></dialog>`;
  const el = id => root.getElementById(id);
  const dialog = root.querySelector("dialog");
  const msg = text => { el("msg").textContent = text; };
  let dirty=false, rev=0, current="", hash="", request="", generation=0, sending=false;
  const value = () => ({source:el("source").value,split:+el("split").value,
    seed:+el("seed").value,epochs:+el("epochs").value,rate:+el("rate").value});
  const ready = () => {
    el("start").disabled = sending || !hash || !el("agree").checked || !el("why").value.trim();
  };
  function invalidate() {
    generation++;dirty=true;hash="";request="";el("agree").checked=false;ready();
    msg("Changes need a new preview.");
  }
  async function api(op,body={}) {
    const reply=await authFetch("/api/nyx/r4/"+op,{method:"POST",
      headers:{"Content-Type":"application/json","X-NYX-Studio":"1"},body:JSON.stringify(body)});
    const data=await reply.json();
    if (!reply.ok) throw Error(data.detail || "Request failed");
    return data;
  }
  function bind(id,fn) {
    el(id).onclick=async()=>{try{await fn();}catch(err){msg(String(err));}};
  }
  function options(id,label,items) {
    const e=el(id), old=e.value;
    e.replaceChildren(new Option(label,""),...items.map(([k,v])=>new Option(v,k)));
    if(items.some(x=>x[0]===old))e.value=old;
  }
  async function refresh() {
    const data=await api("history");
    el("identity").textContent="CPU · FP32 · Routing disabled · Catalog "+data.catalog.slice(0,12);
    options("draft","Saved drafts",data.drafts.map(d=>[d.name,d.name+" v"+d.rev]));
    options("resume","Fresh weights",data.jobs.filter(j=>["cancelled","failed","interrupted"].includes(j.state))
      .map(j=>[j.id,"Resume "+j.id.slice(0,8)]));
    options("previous","No reference",data.jobs.filter(j=>j.state==="completed").map(j=>[j.id,"Compare with "+j.id.slice(0,8)]));
    el("log").replaceChildren();
    for(const j of data.jobs){
      const row=document.createElement("p");
      row.textContent=[j.id.slice(0,8),j.state,j.verdict,j.elapsed&&j.elapsed.toFixed(1)+" s",
        j.error,...(j.blocked||[])].filter(Boolean).join(" · ");
      if(["starting","training","verifying","cancelling"].includes(j.state)){
        const stop=document.createElement("button");stop.textContent="Cancel";
        stop.onclick=()=>api("cancel",{id:j.id}).then(refresh).catch(e=>msg(String(e)));
        row.append(" ",stop);
      }
      el("log").append(row);
    }
  }
  bind("open",async()=>{dialog.showModal();await refresh();});
  bind("close",()=>dialog.close()); bind("refresh",refresh);
  for(const k of Object.keys(value())) el(k).oninput=invalidate;
  for(const k of ["why","agree","previous","resume"]) el(k).oninput=()=>{request="";ready();};
  function discard(){return !dirty || confirm("Discard unsaved draft changes?");}
  el("file").onchange=async()=>{
    const f=el("file").files[0];el("file").value="";
    if(!f||!discard())return;
    invalidate();
    try{
      const text=new TextDecoder("utf-8",{fatal:true}).decode(await f.arrayBuffer());
      el("source").value=text;el("name").value=f.name;rev=0;current="";el("why").value="";
    }catch{msg("Choose a valid UTF-8 file.");}
  };
  for(const id of ["copy","save"])bind(id,async()=>{
    const name=el("name").value;
    if(id==="save"&&(!rev||name!==current||!confirm("Save a new revision of this draft?")))return;
    const n=generation;
    const r=await api("save",{name,expected:id==="copy"?0:rev,value:value()});
    current=name;rev=r.rev;dirty=generation!==n;msg("Draft saved.");await refresh();
  });
  bind("load",async()=>{
    if(!discard())return;
    const name=el("draft").value,r=await api("load",{name});
    invalidate();
    for(const k of Object.keys(value()))el(k).value=r.value[k];
    current=name;el("name").value=name;rev=r.rev;dirty=false;el("why").value="";
    msg("Draft reopened. Preview before training.");
  });
  bind("preview",async()=>{
    const n=generation;const r=await api("preview",value());if(generation!==n)return;
    hash=r.sha;request=crypto.randomUUID();ready();
    msg(r.rows+" rows · Proposed families\n"+Object.entries(r.groups).map(([k,v])=>k+" "+v).join(" · "));
  });
  bind("start",async()=>{
    if(sending||el("start").disabled)return;
    sending=true;ready();
    try{
      request ||= crypto.randomUUID();
      const r=await api("start",{id:request,value:value(),approved:el("agree").checked,
        rationale:el("why").value,preview:hash,resume:el("resume").value,previous:el("previous").value});
      msg("Job "+r.id.slice(0,8)+" submitted.");hash="";await refresh();
    }finally{sending=false;ready();}
  });
  window.addEventListener("beforeunload",e=>{if(dirty){e.preventDefault();e.returnValue="";}});
  const timer=setInterval(()=>{
    if(epoch()!==originalEpoch || location.pathname==="/login"){
      clearInterval(timer);dirty=false;dialog.close();host.remove();return;
    }
    if(dialog.open)refresh().catch(e=>msg(String(e)));
  },2000);
  document.body.append(host);
}
