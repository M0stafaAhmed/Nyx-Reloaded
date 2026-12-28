import test from "node:test";
import assert from "node:assert/strict";
import { compose, nyxReply, originalPrompt } from "./nyx-turn.ts";

const prompt = "  طلب\n";
const request = {
  model:"Prometheus", max_tokens:128, thread_id:"c", stream:true,
  messages:[{role:"assistant",content:"previous",reasoning_content:"secret"},
    {role:"user",content:"طلب"}], enable_tools:false, encrypted_api_key:"hidden"
};
const response = (text="ok") => Response.json({model:"Prometheus",choices:[{
  finish_reason:"stop", message:{role:"assistant", content:text, reasoning_content:"secret"}
}]});
const signal = new AbortController().signal;
const run = (post, s=signal, valid=()=>true) => Array.fromAsync(nyxReply(post,"{}",s,valid));

test("preserve original composer text and never mutate history", () => {
  const raw = [{role:"user",content:[{type:"text",text:prompt}],attachments:[]}];
  const snapshot = structuredClone(request);
  const body = compose(request,"c",originalPrompt(raw));
  assert.deepEqual(request,snapshot);
  assert.equal(JSON.parse(body).request.messages.at(-1).content,prompt);
  assert.doesNotMatch(body,/secret|hidden|reasoning_content/);
});
test("refuse transformed prompt, tools, other thread and attachments", () => {
  assert.throws(()=>compose(request,"c","different"));
  assert.throws(()=>compose(request,"d",prompt));
  assert.throws(()=>compose({...request,enable_tools:true},"c",prompt));
  assert.throws(()=>originalPrompt([{role:"user",content:"x",attachments:[{}]}]));
});
test("exactly one POST and one visible chunk", async () => {
  let count = 0;
  const result = await run(async (url, init, options) => {
    count++;
    assert.equal(url,"/api/nyx/r2/chat/completions");
    assert.equal(init.method,"POST");
    assert.equal(options.retryNetworkErrors,false);
    return response();
  });
  assert.equal(count,1);
  assert.deepEqual(result,[{choices:[{delta:{content:"ok"},finish_reason:"stop"}]}]);
});
test("abort and session switch discard delayed answers", async () => {
  const c = new AbortController();
  await assert.rejects(run(async()=>{c.abort(); return response()},c.signal));
  let valid=true;
  await assert.rejects(run(async()=>{valid=false;return response()},signal,()=>valid));
});
test("no server error body, reasoning or partial generation reaches autosave", async () => {
  await assert.rejects(run(async()=>new Response("secret",{status:422})),/^Error: NYX request failed \(HTTP 422\)\.$/);
  await assert.rejects(run(async()=>response("a<think>secret")));
  await assert.rejects(run(async()=>Response.json({model:"Prometheus",choices:[{finish_reason:"length"}]})));
});

import {capture} from "./nyx-turn.ts";

test("extract once and align attachments to their original user turns", () => {
  const user = {role:"user",content:[{type:"text",text:prompt}],attachments:[
    {name:"one.md",status:{type:"complete"},content:[{type:"text",text:"[doc] body"}]}]};
  const raw = [user,{role:"assistant",content:"ok"},{role:"user",content:"next"}];
  const snapshot = capture(raw,m=>m===user?[prompt,"[doc] body"]:["next"],s=>s.slice(6));
  const wire = {...request,messages:[{role:"user",content:prompt+"\n[doc] body"},...raw.slice(1)]};
  const before = structuredClone(wire);
  const input = JSON.parse(compose(wire,"c",snapshot)).request.messages;
  assert.deepEqual(input[0],{role:"user",content:prompt,files:[{name:"one.md",text:"body"}]});
  assert.deepEqual(input[2],{role:"user",content:"next"});
  assert.deepEqual(wire,before);
  wire.messages[0].content = prompt+"\n[doc] changed";
  assert.throws(()=>compose(wire,"c",snapshot));
  wire.messages.shift();
  assert.throws(()=>compose(wire,"c",snapshot));
});

test("reject partial, missing or non-text attachment data", () => {
  for (const file of [{truncated:true},{status:{type:"running"}},{content:[]},
    {content:[{type:"image",image:"data:"}]}]) {
    const user = {role:"user",content:prompt,attachments:[{name:"x",content:"hello",...file}]};
    assert.throws(()=>capture([user],()=>[prompt],s=>s));
  }
});

test("never restore Studio tool-only data from the raw transcript", () => {
  const msg = {role:"user",content:"question",attachments:[
    {name:"private",mcpToolOnly:true,content:"secret"}]};
  assert.throws(()=>capture([msg],()=>["question"],s=>s));
  assert.throws(()=>capture([msg],()=>["question","secret"],s=>s));
});

test("native chat errors distinguish routing failures without displaying response data", async () => {
  for (const [status, pattern] of [["unavailable", /unavailable/], ["uncertain", /detail/],
                                   ["incomplete", /narrower/], ["secret", /HTTP 422/]]) {
    await assert.rejects(run(async () => new Response("secret", {
      status:422, headers:{"X-NYX-Decision":status}
    })), error => pattern.test(error.message) && !error.message.includes("secret"));
  }
});

import { useStudioTools } from "./nyx-turn.ts";

test("native Studio tool turns keep their options, messages and permission settings", () => {
  for (const flags of [
    {enable_tools:true}, {enabled_tools:["web_search"]}, {tools:[{type:"function"}]},
    {enable_tools:true, enabled_tools:[], permission_mode:"ask", sandbox_level:"high"},
    {mcp_enabled:true}, {rag_scope:{}}, {mcp_image:{url:"fixture"}}, {create_image_server:"local"}, {deep_research_armed:true},
    {messages:[{role:"tool", content:"data"}]},
    {messages:[{role:"assistant",tool_calls:[{id:"a"}]}, {role:"user",content:"next"}]},
  ]) {
    const payload = {...request,...flags};
    const snapshot = structuredClone(payload);
    assert.equal(useStudioTools(payload),true);
    assert.deepEqual(payload,snapshot);
  }
  assert.equal(useStudioTools(request),false);
  assert.equal(useStudioTools({...request, enabled_tools:[], tools:[]}),false);
});
