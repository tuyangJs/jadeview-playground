use jadeview::{App, Context, Error, Result, Theme, TitleBar, WebView, Window, WindowHandle};
use serde_json::{Value, json};
use std::{
    collections::BTreeMap,
    env,
    path::{Path, PathBuf},
    sync::{
        Arc, Mutex,
        atomic::{AtomicBool, AtomicU32, Ordering},
    },
    time::{Duration, SystemTime, UNIX_EPOCH},
};

const ROOT: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/../..");
const RUN: &str = "cargo run --manifest-path hosts/rust/Cargo.toml";

#[derive(Default)]
struct Options {
    frontend: Option<PathBuf>,
    dev: Option<String>,
    data: Option<PathBuf>,
    smoke: bool,
}

impl Options {
    fn parse() -> Result<Option<Self>> {
        let mut args = env::args().skip(1).peekable();
        let mut options = Self::default();
        while let Some(arg) = args.next() {
            match arg.as_str() {
                "--help" | "-h" => {
                    println!("{RUN} -- [--frontend PATH | --dev [URL]] [--data PATH] [--smoke]");
                    return Ok(None);
                }
                "--dev" => {
                    options.dev = Some(if args.peek().is_some_and(|arg| !arg.starts_with('-')) {
                        args.next().unwrap()
                    } else {
                        "http://127.0.0.1:5173/".into()
                    });
                }
                "--frontend" | "--data" => {
                    let path = args
                        .next()
                        .filter(|value| !value.starts_with('-'))
                        .ok_or_else(|| Error::message(format!("{arg} requires a path")))?
                        .into();
                    match arg.as_str() {
                        "--frontend" => options.frontend = Some(path),
                        _ => options.data = Some(path),
                    }
                }
                "--smoke" => options.smoke = true,
                _ => return Err(Error::message(format!("Unknown option {arg}"))),
            }
        }
        if options.dev.is_some() && options.frontend.is_some() {
            return Err(Error::message("Choose --dev or --frontend"));
        }
        Ok(Some(options))
    }
}

struct Demo {
    handle: WindowHandle,
    kind: String,
    title: String,
    width: u32,
    height: u32,
}

struct Playground {
    primary: AtomicU32,
    windows: Mutex<BTreeMap<u32, Demo>>,
    dev: Option<String>,
    smoke: bool,
    smoke_ok: AtomicBool,
    manifest: Value,
}

impl Playground {
    fn page(&self, window: Window, page: &str) -> Result<Window> {
        match &self.dev {
            Some(url) => Ok(window.url(format!("{}/{page}", url.trim_end_matches('/')))),
            None => Ok(window.page(page)),
        }
    }

    fn snapshot(&self, window: u32, view: u32) -> Value {
        let mut owned = self
            .windows
            .lock()
            .unwrap_or_else(|error| error.into_inner());
        owned.retain(|_, demo| demo.handle.webview().is_ok());
        let windows: Vec<_> = owned.values().filter_map(|demo| {
            let view = demo.handle.webview().ok()?;
            Some(json!({
                "id": demo.handle.id(), "kind": demo.kind, "state": 4, "webviewIds": [view.id()],
                "theme": "System", "material": "default", "style": "Default", "frameless": false,
                "topmost": false, "resizable": true, "protected": false, "fullscreen": false,
                "width": demo.width, "height": demo.height, "title": demo.title, "components": {},
            }))
        }).collect();
        json!({
            "windows": windows, "panes": [], "controllerId": view, "windowId": window,
            "appWindowId": self.primary.load(Ordering::Acquire), "theme": "System",
        })
    }

    fn target(&self, source: &WindowHandle, id: u32) -> Result<WindowHandle> {
        if id == 0 || id == source.id() {
            return Ok(source.clone());
        }
        if source.id() != self.primary.load(Ordering::Acquire) {
            return Err(Error::message("只有主窗口可以管理其他示例窗口"));
        }
        self.windows
            .lock()
            .unwrap_or_else(|error| error.into_inner())
            .get(&id)
            .map(|demo| demo.handle.clone())
            .ok_or_else(|| Error::message("示例窗口已关闭"))
    }

    fn dispatch(&self, ctx: Context, view: WebView, payload: Value) -> Result<Value> {
        let window = view.window()?;
        let action = payload["action"].as_str().unwrap_or_default();
        let number = |key: &str| {
            payload[key]
                .as_u64()
                .and_then(|value| u32::try_from(value).ok())
                .unwrap_or(0)
        };
        let text = |key: &str| payload[key].as_str().unwrap_or_default();
        let value = match action {
            "hello" => json!({
                "sourceId": view.id(), "windowId": window.id(),
                "version": ctx.runtime().version(),
                "engine": ctx.engine_version().unwrap_or_default(),
                "platform": if cfg!(windows) { "Windows" } else { "Linux" },
                "win11": ctx.is_windows_11(), "keepActiveBackdrop": false, "pointerBits": usize::BITS,
                "snapshot": self.snapshot(window.id(), view.id()),
                "host": {
                    "language": "rust", "name": self.manifest["displayName"],
                    "version": env!("CARGO_PKG_VERSION"), "launchCommand": RUN,
                    "repository": self.manifest["repository"], "capabilities": self.manifest["capabilities"],
                    "unsupportedExamples": self.manifest["unsupportedExamples"],
                }
            }),
            "snapshot" => self.snapshot(window.id(), view.id()),
            "frontend.ready" => json!(true),
            "frontend.background" => {
                let color = text("color");
                if color.len() != 7
                    || !color.starts_with('#')
                    || !color.as_bytes()[1..].iter().all(u8::is_ascii_hexdigit)
                {
                    return Err(Error::message("窗口底色必须是 #RRGGBB"));
                }
                window.set_background_color(color)?;
                json!(true)
            }
            "nav.state" => json!({"canGoBack": false, "canGoForward": false}),
            "example.open" => {
                if window.id() != self.primary.load(Ordering::Acquire) {
                    return Err(Error::message("请从主窗口打开示例"));
                }
                let kind = text("example");
                let title = match kind {
                    "ipc" => "IPC 请求与响应",
                    "clipboard" => "剪贴板",
                    _ => return Err(Error::message("Rust 宿主当前提供 IPC 和剪贴板示例")),
                };
                let dimensions = |name: &str, default| {
                    payload["options"][name]
                        .as_u64()
                        .unwrap_or(default)
                        .clamp(320, 4096) as u32
                };
                let width = dimensions("width", 780);
                let height = dimensions("height", 610);
                let page = format!(
                    "index.html?example={kind}{}",
                    if self.smoke { "&rust-smoke=child" } else { "" }
                );
                let description = Window::new(title)
                    .size(width as i32, height as i32)
                    .theme(Theme::System);
                let handle = ctx.open(self.page(description, &page)?)?;
                self.windows
                    .lock()
                    .unwrap_or_else(|error| error.into_inner())
                    .insert(
                        handle.id(),
                        Demo {
                            handle,
                            kind: kind.into(),
                            title: title.into(),
                            width,
                            height,
                        },
                    );
                self.snapshot(window.id(), view.id())
            }
            "window.focus" => {
                self.target(&window, number("id"))?.focus()?;
                json!(1)
            }
            "window.close" => {
                let target = self.target(&window, number("id"))?;
                target.close()?;
                self.windows
                    .lock()
                    .unwrap_or_else(|error| error.into_inner())
                    .remove(&target.id());
                json!(1)
            }
            "child.action" => {
                match text("operation") {
                    "minimize" => window.minimize()?,
                    "maximize" => window.toggle_maximize()?,
                    "close" => window.close()?,
                    _ => return Err(Error::message("该窗口操作不可用")),
                }
                json!(1)
            }
            "echo" => {
                let msg = &payload["value"];
                let bytes = serde_json::to_vec(msg)?.len();
                if bytes > 8 * 1024 * 1024 {
                    return Err(Error::message("消息最多 8 MiB"));
                }
                let received = SystemTime::now()
                    .duration_since(UNIX_EPOCH)
                    .unwrap_or_default()
                    .as_nanos();
                json!({"value": msg, "utf8Bytes": bytes, "webviewId": view.id(), "receivedNs": received.to_string()})
            }
            "message" => {
                let target = number("target");
                let msg: String = text("text").chars().take(4096).collect();
                let mut views = vec![view.clone()];
                if target == 0 || target != view.id() {
                    let owned = self
                        .windows
                        .lock()
                        .unwrap_or_else(|error| error.into_inner());
                    views.extend(
                        owned
                            .values()
                            .filter_map(|demo| demo.handle.webview().ok())
                            .filter(|candidate| candidate.id() != view.id()),
                    );
                }
                let mut targets = Vec::new();
                for target_view in views
                    .into_iter()
                    .filter(|candidate| target == 0 || candidate.id() == target)
                {
                    target_view.emit(
                        "playground.message",
                        &json!({"from": view.id(), "target": target_view.id(), "text": msg}),
                    )?;
                    targets.push(target_view.id());
                }
                json!({"targets": targets})
            }
            "clipboard.read" => json!(ctx.clipboard_read_text()?),
            "clipboard.write" => {
                ctx.clipboard_write_text(text("text"))?;
                json!(1)
            }
            "rust.smoke.complete"
                if self.smoke && window.id() != self.primary.load(Ordering::Acquire) =>
            {
                self.smoke_ok.store(true, Ordering::Release);
                println!(
                    "RUST_SMOKE_OK window={} view={} build={}",
                    window.id(),
                    view.id(),
                    ctx.runtime().build().unwrap_or("external")
                );
                ctx.exit();
                json!(true)
            }
            "rust.smoke.error" if self.smoke => {
                eprintln!("RUST_SMOKE_ERROR {}", text("error"));
                ctx.exit();
                json!(false)
            }
            _ => return Err(Error::message(format!("Rust 宿主未接入操作 {action}"))),
        };
        Ok(json!({"ok": true, "result": value}))
    }
}

fn main() -> Result<()> {
    let Some(options) = Options::parse()? else {
        return Ok(());
    };
    let manifest = serde_json::from_str(include_str!("../host.json"))?;
    let playground = Arc::new(Playground {
        primary: AtomicU32::new(0),
        windows: Mutex::new(BTreeMap::new()),
        dev: options.dev,
        smoke: options.smoke,
        smoke_ok: AtomicBool::new(false),
        manifest,
    });
    let window = playground.page(
        Window::new("JadeView Playground · Rust")
            .size(1220, 820)
            .min_size(720, 500)
            .titlebar(TitleBar::Overlay)
            .browser_buttons(false)
            .devtools(true),
        if options.smoke {
            "index.html?rust-smoke=main"
        } else {
            "index.html"
        },
    )?;
    let ipc = playground.clone();
    let ready = playground.clone();
    let mut app = App::new("jadeview-playground-rust")
        .name("JadeView Playground · Rust")
        .window(window)
        .on_ipc("playground", move |ctx, view, msg| {
            ipc.dispatch(ctx, view, msg)
        })
        .on_ready(move |ctx, window| {
            ready.primary.store(window.id(), Ordering::Release);
            println!("JadeView {} · static MSVC library", ctx.runtime().version());
            if ready.smoke {
                let watched = ready.clone();
                std::thread::spawn(move || {
                    std::thread::sleep(Duration::from_secs(25));
                    if !watched.smoke_ok.load(Ordering::Acquire) {
                        ctx.exit();
                    }
                });
            }
            Ok(())
        });
    if playground.dev.is_none() {
        let path = options
            .frontend
            .unwrap_or_else(|| Path::new(ROOT).join("web/dist"));
        if !path.exists() {
            return Err(Error::message(format!(
                "找不到前端 {}，请在 Playground 根目录运行 npm run build",
                path.display()
            )));
        }
        app = app.frontend(path);
    }
    let temporary = if options.smoke && options.data.is_none() {
        Some(tempfile::tempdir()?)
    } else {
        None
    };
    if let Some(path) = options
        .data
        .or_else(|| temporary.as_ref().map(|folder| folder.path().into()))
    {
        app = app.data_dir(path);
    }
    app.run()?;
    if options.smoke && !playground.smoke_ok.load(Ordering::Acquire) {
        return Err(Error::message(
            "Rust Playground 的真实 WebView2 往返验证未完成",
        ));
    }
    Ok(())
}
