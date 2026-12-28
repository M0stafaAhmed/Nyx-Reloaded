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

export function compose(input: unknown, conversation: unknown, original: string): string {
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
  const last = messages[messages.length - 1]!;
  if (last.role !== "user" || last.content.trim() !== original.trim())
    throw new Error("Studio changed the user prompt before NYX routing.");
  last.content = original;
  const {model, max_tokens, temperature, top_p, seed, stop} = p;
  return JSON.stringify({conversation, request:{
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
  if (!response.ok) throw new Error("NYX request failed (HTTP " + response.status + ").");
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
