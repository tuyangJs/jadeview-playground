import { jade } from "jadeview";
import type { HostLanguageModule } from "../types";

const rustHostModule: HostLanguageModule = {
  id: "rust",
  language: "Rust",
  displayName: "Rust + JadeView",
  snippets: {
    ipc: [
      'use jadeview::{App, Window};',
      'use serde_json::json;',
      '',
      'App::new("my-app")',
      '    .window(Window::new("我的应用"))',
      '    .on_ipc("app", |_app, view, payload| {',
      '        view.emit("app.message", &json!({"text": "来自 Rust"}))?;',
      '        Ok(json!({"echo": payload}))',
      '    })',
      '    .run()?;',
    ].join("\n"),
    clipboard: [
      'App::new("my-app").on_ipc("clipboard", |app, _, payload| {',
      '    if let Some(text) = payload["text"].as_str() {',
      '        app.clipboard_write_text(text)?;',
      '    }',
      '    Ok(json!({ "text": app.clipboard_read_text()? }))',
      '}).run()?;',
    ].join("\n"),
  },
};

type SmokeResponse = { ok: boolean; error?: string; result?: unknown };

async function smokeRpc<T>(action: string, fields: Record<string, unknown> = {}) {
  const response = await jade.invoke("playground", { action, ...fields }) as SmokeResponse;
  if (!response?.ok) throw new Error(response?.error ?? ("Rust IPC failed: " + action));
  return response.result as T;
}

async function runSmoke(stage: string) {
  try {
    const hello = await smokeRpc<{ host: { language: string }; sourceId: number }>("hello");
    if (hello.host.language !== "rust" || !hello.sourceId) throw new Error("Rust hello mismatch");
    if (stage === "main") {
      await smokeRpc("example.open", { example: "ipc" });
      return;
    }
    const body = { text: "Rust ↔ WebView 测试", samples: [1, true, null] };
    const echo = await smokeRpc<{ value: typeof body; webviewId: number }>("echo", { value: body });
    if (echo.value.text !== body.text || JSON.stringify(echo.value.samples) !== JSON.stringify(body.samples) || echo.webviewId !== hello.sourceId) {
      throw new Error("IPC echo mismatch");
    }
    let unsubscribe = () => {};
    const incoming = new Promise<unknown>((resolve, reject) => {
      const timer = window.setTimeout(() => reject(new Error("Rust push timed out")), 5000);
      unsubscribe = jade.on("playground.message", payload => {
        window.clearTimeout(timer);
        resolve(payload);
      });
    });
    try {
      const sent = await smokeRpc<{ targets: number[] }>("message", { target: hello.sourceId, text: body.text });
      const received = await incoming as { text: string; target: number };
      if (!sent.targets.includes(hello.sourceId) || received.text !== body.text || received.target !== hello.sourceId) {
        throw new Error("IPC push mismatch");
      }
    } finally {
      unsubscribe();
    }
    await smokeRpc("rust.smoke.complete");
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    await smokeRpc("rust.smoke.error", { error: message }).catch(() => {});
  }
}

const smokeStage = new URLSearchParams(window.location.search).get("rust-smoke");
if ((smokeStage === "main" || smokeStage === "child") && jade.isAvailable()) {
  window.addEventListener("load", () => { void runSmoke(smokeStage); }, { once: true });
}

export default rustHostModule;
