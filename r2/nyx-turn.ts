// This boundary accepts text only. Method selection and file reads stay on the host.
type Post = (url: string, init: RequestInit, options: {
  retryNetworkErrors: boolean; beforeRetry: () => void;
}) => Promise<Response>;

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value))
    throw new Error("NYX expected an object.");
  return value as Record<string, unknown>;
}

function text(value: unknown): string {
  if (typeof value === "string") return value;
  if (!Array.isArray(value) || value.length !== 1)
    throw new Error("NYX R2 requires a single text part.");
  const part = record(value[0]);
  if (part.type !== "text" || typeof part.text !== "string")
    throw new Error("NYX R2 cannot send this attachment.");
  return part.text;
}

export function originalPrompt(raw: unknown): string {
  if (!Array.isArray(raw)) throw new Error("NYX conversation unavailable.");
  const last = record(raw.at(-1));
  if (last.role !== "user" || (Array.isArray(last.attachments) && last.attachments.length))
    throw new Error("NYX requires a new text-only turn.");
  const prompt = text(last.content);
  if (!prompt.trim()) throw new Error("NYX requires a nonempty prompt.");
  return prompt;
}

type Doc = {name:string; text:string};
type Snapshot = {prompt:string; users:{original:string; rendered:string; files:Doc[]}[]};

// Snapshot Studio's own serialization before any await. Never read a path from a message.
export function capture<T>(raw: readonly T[], parts: (m:T)=>string[], bodyText:(s:string)=>string): Snapshot {
  if (!raw.length || record(raw.at(-1)).role !== "user") throw new Error("Expected a user turn.");
  const users = raw.filter(m => record(m).role === "user").map(m => {
    const item = record(m);
    const original = text(item.content);
    const attachments = item.attachments ?? [];
    if (!Array.isArray(attachments)) throw new Error("Invalid attachments.");
    const visible = parts(m);
    if (attachments.length && (visible.length !== attachments.length + 1 || visible[0] !== original))
      throw new Error("Studio excluded a message part.");
    const files = attachments.map((value,index) => {
      const file = record(value);
      const status = file.status == null ? undefined : record(file.status);
      if ((status && status.type !== "complete") || file.truncated || typeof file.name !== "string")
        throw new Error("Incomplete attachment.");
      const rawText = text(file.content);
      if (file.mcpToolOnly || visible[index+1] !== rawText)
        throw new Error("Studio excluded attachment content.");
      const body = bodyText(rawText);
      if (!body.trim()) throw new Error("Missing attachment text.");
      return {name:file.name, text:body};
    });
    return {original, rendered:visible.join("\n"), files};
  });
  const prompt = users.at(-1)!.original;
  if (!prompt.trim()) throw new Error("Empty prompt.");
  return {prompt, users};
}

// A tool-bearing turn belongs to Studio, including its permission and retry logic.
// Inspect the finalized payload without translating it to the NYX text schema.
export function useStudioTools(input: unknown): boolean {
  const p = record(input);
  if (p.enable_tools || p.mcp_enabled || p.mcp_image || p.create_image_server
      || p.deep_research_armed || p.rag_scope) return true;
  if ([p.tools, p.enabled_tools].some(list => Array.isArray(list) && list.length > 0))
    return true;
  return Array.isArray(p.messages) && p.messages.some(item => {
    const message = record(item);
    return message.role === "tool" || !!message.tool_call_id ||
      (Array.isArray(message.tool_calls) && message.tool_calls.length > 0);
  });
}

export function compose(input: unknown, conversation: unknown, snapshot: string | Snapshot): string {
  const original = typeof snapshot === "string" ? snapshot : snapshot.prompt;
  const p = record(input);
  if (p.model !== "Prometheus" || typeof conversation !== "string" || !conversation.trim()
      || (p.thread_id != null && p.thread_id !== conversation))
    throw new Error("NYX model or conversation changed.");
  if (p.enable_tools || p.tools || p.audio_base64 || p.video_base64 || p.image_base64
      || p.mcp_image || p.modalities || p.continue_final_message || p.provider_id
      || p.provider_type || p.provider_base_url || p.external_model || p.create_image_server)
    throw new Error("NYX R2 accepts local text chat with tools off.");
  if (!Array.isArray(p.messages) || !p.messages.length || typeof p.max_tokens !== "number"
      || !Number.isSafeInteger(p.max_tokens) || p.max_tokens <= 0)
    throw new Error("NYX needs messages and a positive output limit.");
  const messages = p.messages.map(item => {
    const m = record(item);
    if (!["system","user","assistant"].includes(String(m.role)) || m.tool_calls || m.tool_call_id)
      throw new Error("NYX cannot replay tool history through the text route.");
    return {role:m.role, content:text(m.content)};
  });
  if (typeof snapshot !== "string" && snapshot.users.some(u => u.files.length)) {
    const users = messages.filter(m => m.role === "user");
    if (users.length !== snapshot.users.length) throw new Error("Studio changed attachment history.");
    snapshot.users.forEach((u, i) => {
      const target = users[i]!;
      if (target.content !== u.rendered) throw new Error("Studio changed attachment content.");
      if (u.files.length) Object.assign(target, {content:u.original, files:u.files});
    });
  }
  const last = messages[messages.length - 1]!;
  if (last.role !== "user" || last.content.trim() !== original.trim())
    throw new Error("Studio changed the user prompt before NYX routing.");
  last.content = original;
  const {model, max_tokens, temperature, top_p, seed, stop} = p;
  return JSON.stringify({conversation, request_id:crypto.randomUUID().replaceAll("-", ""), request:{
    model, messages, max_tokens, temperature, top_p, seed, stop, stream:false,
  }});
}

export async function* nyxReply(post: Post, body: string, signal: AbortSignal, sameSession: () => boolean) {
  function check() {
    signal.throwIfAborted();
    if (!sameSession()) throw new Error("NYX session changed.");
  }
  check();
  const response = await post("/api/nyx/r2/chat/completions", {
    method:"POST", headers:{"Content-Type":"application/json"}, body, signal,
  }, {retryNetworkErrors:false, beforeRetry:check});
  check();
  if (!response.ok) {
    // Studio displays these via its existing chat error handling. Never echo response data.
    switch (response.headers.get("X-NYX-Decision")) {
      case "unavailable": throw new Error("NYX assisted routing is unavailable. No answer was generated.");
      case "uncertain": throw new Error("NYX needs more detail. Clarify the request and try again.");
      case "incomplete": throw new Error("NYX could not cover the full request. Try a narrower task.");
      default: throw new Error("NYX request failed (HTTP " + response.status + ").");
    }
  }
  const data = record(await response.json());
  check();
  if (data.model !== "Prometheus" || !Array.isArray(data.choices) || data.choices.length !== 1)
    throw new Error("Invalid NYX response.");
  const choice = record(data.choices[0]);
  const msg = record(choice.message);
  if (choice.finish_reason !== "stop" || msg.role !== "assistant" || typeof msg.content !== "string"
      || !msg.content.trim() || /<\/?think\b/i.test(msg.content) || msg.tool_calls)
    throw new Error("NYX did not return a complete visible answer.");
  yield {choices:[{delta:{content:msg.content}, finish_reason:"stop"}]};
}
