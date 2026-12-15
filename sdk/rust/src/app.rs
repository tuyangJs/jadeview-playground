use crate::{Error, Result, Runtime, ffi};
use serde_json::{Value, json};
use std::{
    collections::HashMap,
    env,
    ffi::{CStr, CString, c_char},
    fs,
    mem::{MaybeUninit, size_of},
    panic::{AssertUnwindSafe, catch_unwind},
    path::{Path, PathBuf},
    ptr::{null, null_mut},
    sync::{
        Arc, Mutex, MutexGuard, RwLock,
        atomic::{AtomicBool, Ordering},
        mpsc,
    },
    time::Duration,
};
use url::Url;

type Handler = Box<dyn Fn(Context, WebView, Value) -> Result<Value> + Send + Sync>;
type ReadyHandler = Box<dyn Fn(Context, WindowHandle) -> Result<()> + Send + Sync>;

static ACTIVE: Mutex<Option<Arc<Session>>> = Mutex::new(None);
const LIFECYCLE_EVENTS: &[(&CStr, ffi::Callback)] = &[
    (c"app-ready", on_ready),
    (c"window-all-closed", on_all_closed),
    (c"window-create-failed", on_window_failed),
    (c"window-closed", on_window_closed),
    #[cfg(target_os = "linux")]
    (c"webview-did-start-loading", on_loading),
];

enum Event {
    Ready(Value),
    AllClosed,
    Failed(u32),
    Exit,
}

struct Session {
    native: ffi::Native,
    runtime: Runtime,
    frontend: RwLock<Option<Url>>,
    active: AtomicBool,
    owned: Mutex<HashMap<u32, Url>>,
    #[cfg(target_os = "linux")]
    first_loads: Mutex<HashMap<u32, Url>>,
    events: mpsc::Sender<Event>,
    handler: Option<Handler>,
}

impl Session {
    fn usable(&self) -> Result<&ffi::Native> {
        if !self.active.load(Ordering::Acquire) {
            return Err(Error::message("The JadeView application has stopped"));
        }
        Ok(&self.native)
    }

    fn trusted(&self, view: &WebView) -> Result<()> {
        let window = view.window()?;
        if window.webview()?.id != view.id {
            return Err(Error::message(
                "IPC requires the default WebView of a JadeView SDK window",
            ));
        }
        let origin = lock(&self.owned)
            .get(&window.id)
            .cloned()
            .ok_or_else(|| Error::message("IPC source is outside this application"))?;
        let current =
            Url::parse(&view.url()?).map_err(|error| Error::message(error.to_string()))?;
        let matched = current.scheme() == origin.scheme()
            && current.host_str() == origin.host_str()
            && current.port_or_known_default() == origin.port_or_known_default();
        let jade_https = origin.scheme() == "jade"
            && current.scheme() == "https"
            && origin
                .host_str()
                .is_some_and(|host| current.host_str() == Some(&format!("jade.{host}")))
            && current.port_or_known_default() == Some(443);
        #[cfg(target_os = "linux")]
        let jade_loopback = origin.scheme() == "jade"
            && lock(&self.first_loads).get(&view.id).is_some_and(|first| {
                first.scheme() == "https"
                    && first.host_str() == Some("127.0.0.1")
                    && first.port().is_some()
                    && first.path() == origin.path()
                    && current.origin() == first.origin()
            });
        #[cfg(not(target_os = "linux"))]
        let jade_loopback = false;

        if (matched || jade_https || jade_loopback)
            && current.username().is_empty()
            && current.password().is_none()
        {
            Ok(())
        } else {
            Err(Error::message(
                "IPC source was navigated outside the configured origin",
            ))
        }
    }
}

fn lock<T>(value: &Mutex<T>) -> MutexGuard<'_, T> {
    value.lock().unwrap_or_else(|error| error.into_inner())
}

fn session() -> Option<Arc<Session>> {
    lock(&ACTIVE).clone()
}

fn send_event(event: Event) {
    if let Some(session) = session() {
        let _ = session.events.send(event);
    }
}

fn payload(pointer: *const c_char) -> Result<Value> {
    if pointer.is_null() {
        return Ok(Value::Null);
    }
    Ok(serde_json::from_slice(
        unsafe { CStr::from_ptr(pointer) }.to_bytes(),
    )?)
}

extern "system" fn on_ready(_: u32, data: *const c_char) -> *mut c_char {
    send_event(Event::Ready(payload(data).unwrap_or(Value::Null)));
    null_mut()
}

extern "system" fn on_all_closed(_: u32, _: *const c_char) -> *mut c_char {
    send_event(Event::AllClosed);
    null_mut()
}

extern "system" fn on_window_failed(id: u32, _: *const c_char) -> *mut c_char {
    send_event(Event::Failed(id));
    null_mut()
}

extern "system" fn on_window_closed(id: u32, _: *const c_char) -> *mut c_char {
    if let Some(session) = session() {
        lock(&session.owned).remove(&id);
    }
    null_mut()
}

#[cfg(target_os = "linux")]
extern "system" fn on_loading(id: u32, data: *const c_char) -> *mut c_char {
    if let Some(session) = session() {
        let first = payload(data)
            .ok()
            .and_then(|value| Url::parse(value["url"].as_str()?).ok());
        if let Some(url) = first {
            if url.as_str() != "about:blank" {
                lock(&session.first_loads).entry(id).or_insert(url);
            }
        }
    }
    null_mut()
}

extern "system" fn on_ipc(source: u32, data: *const c_char) -> *mut c_char {
    let Some(session) = session() else {
        return null_mut();
    };
    let result = catch_unwind(AssertUnwindSafe(|| {
        let view = WebView {
            id: source,
            session: session.clone(),
        };
        session.trusted(&view)?;
        let handler = session
            .handler
            .as_ref()
            .ok_or_else(|| Error::message("IPC handler is unavailable"))?;
        handler(Context(session.clone()), view, payload(data)?)
    }));
    let value = match result {
        Ok(Ok(value)) => value,
        Ok(Err(error)) => json!({"ok": false, "error": error.to_string()}),
        Err(_) => json!({"ok": false, "error": "The Rust IPC handler panicked"}),
    };
    let Ok(value) = CString::new(value.to_string()) else {
        return null_mut();
    };
    unsafe { (session.native.jade_text_create)(value.as_ptr()) }
}

#[derive(Clone, Copy, Debug, Default)]
pub enum Theme {
    #[default]
    System,
    Light,
    Dark,
}

impl Theme {
    fn native(self) -> &'static CStr {
        match self {
            Self::System => c"System",
            Self::Light => c"Light",
            Self::Dark => c"Dark",
        }
    }
}

#[derive(Clone, Copy, Debug, Default)]
pub enum Backdrop {
    #[default]
    Default,
    Mica,
    MicaAlt,
    JadeMica,
    Acrylic,
}

impl Backdrop {
    fn native(self) -> &'static CStr {
        match self {
            Self::Default => c"default",
            Self::Mica => c"mica",
            Self::MicaAlt => c"micaAlt",
            Self::JadeMica => c"jademica",
            Self::Acrylic => c"acrylic",
        }
    }
}

#[derive(Clone, Copy, Debug, Default)]
pub enum TitleBar {
    #[default]
    Default,
    Overlay,
    RoundedOverlay,
    Hidden,
}

impl TitleBar {
    fn native(self) -> &'static CStr {
        match self {
            Self::Default => c"default",
            Self::Overlay => c"BarOverlay",
            Self::RoundedOverlay => c"BarOverlay_Rounded",
            Self::Hidden => c"hidden",
        }
    }
}

#[derive(Clone)]
enum WindowSource {
    Local(String),
    Remote(String),
}

/// A window description. It can run on its own or be opened by an App.
#[derive(Clone)]
pub struct Window {
    title: String,
    size: (i32, i32),
    min_size: Option<(i32, i32)>,
    source: WindowSource,
    theme: Theme,
    backdrop: Backdrop,
    titlebar: TitleBar,
    resizable: bool,
    visible: bool,
    frameless: bool,
    devtools: bool,
    chrome_buttons: bool,
}

impl Window {
    pub fn new(title: impl Into<String>) -> Self {
        Self {
            title: title.into(),
            size: (960, 640),
            min_size: None,
            source: WindowSource::Local("index.html".into()),
            theme: Theme::System,
            backdrop: Backdrop::Default,
            titlebar: TitleBar::Default,
            resizable: true,
            visible: true,
            frameless: false,
            devtools: false,
            chrome_buttons: true,
        }
    }

    pub fn url(mut self, url: impl Into<String>) -> Self {
        self.source = WindowSource::Remote(url.into());
        self
    }

    pub fn page(mut self, page: impl Into<String>) -> Self {
        self.source = WindowSource::Local(page.into());
        self
    }

    pub fn size(mut self, width: i32, height: i32) -> Self {
        self.size = (width, height);
        self
    }

    pub fn min_size(mut self, width: i32, height: i32) -> Self {
        self.min_size = Some((width, height));
        self
    }

    pub fn theme(mut self, theme: Theme) -> Self {
        self.theme = theme;
        self
    }

    pub fn backdrop(mut self, backdrop: Backdrop) -> Self {
        self.backdrop = backdrop;
        self
    }

    pub fn titlebar(mut self, titlebar: TitleBar) -> Self {
        self.titlebar = titlebar;
        self
    }

    pub fn browser_buttons(mut self, enabled: bool) -> Self {
        self.chrome_buttons = enabled;
        self
    }

    pub fn resizable(mut self, enabled: bool) -> Self {
        self.resizable = enabled;
        self
    }

    pub fn visible(mut self, visible: bool) -> Self {
        self.visible = visible;
        self
    }

    pub fn frameless(mut self, enabled: bool) -> Self {
        self.frameless = enabled;
        self
    }

    pub fn devtools(mut self, enabled: bool) -> Self {
        self.devtools = enabled;
        self
    }

    pub fn run(self) -> Result<()> {
        let id = env::current_exe()?
            .file_stem()
            .and_then(|name| name.to_str())
            .unwrap_or("jadeview-app")
            .chars()
            .map(|c| {
                if c.is_ascii_alphanumeric() || c == '-' {
                    c
                } else {
                    '-'
                }
            })
            .take(60)
            .collect::<String>();
        App::new(id).window(self).run()
    }
}

/// The SDK manages the native event loop and unloads the DLL after it is idle.
pub struct App {
    id: String,
    name: Option<String>,
    frontend: Option<PathBuf>,
    data_dir: Option<PathBuf>,
    window: Option<Window>,
    ipc: Option<(String, Handler)>,
    ready: Option<ReadyHandler>,
}

impl App {
    pub fn new(id: impl Into<String>) -> Self {
        Self {
            id: id.into(),
            name: None,
            frontend: None,
            data_dir: None,
            window: None,
            ipc: None,
            ready: None,
        }
    }

    pub fn name(mut self, name: impl Into<String>) -> Self {
        self.name = Some(name.into());
        self
    }

    pub fn frontend(mut self, path: impl Into<PathBuf>) -> Self {
        self.frontend = Some(path.into());
        self
    }

    pub fn data_dir(mut self, path: impl Into<PathBuf>) -> Self {
        self.data_dir = Some(path.into());
        self
    }

    pub fn window(mut self, window: Window) -> Self {
        self.window = Some(window);
        self
    }

    /// One application channel. Route multiple commands by fields in the JSON payload.
    pub fn on_ipc(
        mut self,
        channel: impl Into<String>,
        callback: impl Fn(Context, WebView, Value) -> Result<Value> + Send + Sync + 'static,
    ) -> Self {
        self.ipc = Some((channel.into(), Box::new(callback)));
        self
    }

    pub fn on_ready(
        mut self,
        callback: impl Fn(Context, WindowHandle) -> Result<()> + Send + Sync + 'static,
    ) -> Self {
        self.ready = Some(Box::new(callback));
        self
    }

    pub fn run(self) -> Result<()> {
        if self.id.is_empty()
            || !self
                .id
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'-' | b'.' | b'_'))
            || self.id == "."
            || self.id == ".."
            || self.id.ends_with('.')
        {
            return Err(Error::message(
                "An app ID must contain letters, digits, dots, underscores or hyphens",
            ));
        }
        let id = CString::new(self.id.as_str())?;
        let name = CString::new(self.name.as_deref().unwrap_or(&self.id))?;
        let data_dir = match self.data_dir {
            Some(path) => path,
            None => dirs::data_local_dir()
                .ok_or_else(|| Error::message("Choose a JadeView data directory"))?
                .join(&self.id)
                .join("webview"),
        };
        fs::create_dir_all(&data_dir)?;
        let data_dir = path_string(&data_dir)?;
        let window = self
            .window
            .unwrap_or_else(|| Window::new(name.to_string_lossy()));
        let frontend = self.frontend.or_else(|| {
            matches!(window.source, WindowSource::Local(_)).then(|| PathBuf::from("web"))
        });
        let native = ffi::Native::linked()?;
        let runtime = Runtime::from_native(&native)?;
        let (events, receiver) = mpsc::channel();
        let (channel, handler) = match self.ipc {
            Some((channel, handler)) => (Some(CString::new(channel)?), Some(handler)),
            None => (None, None),
        };
        let session = Arc::new(Session {
            native,
            runtime,
            frontend: RwLock::new(None),
            active: AtomicBool::new(false),
            owned: Mutex::new(HashMap::new()),
            events,
            handler,
            #[cfg(target_os = "linux")]
            first_loads: Mutex::new(HashMap::new()),
        });
        {
            let mut slot = lock(&ACTIVE);
            if slot.is_some() {
                return Err(Error::message(
                    "A JadeView application is already running in this process",
                ));
            }
            *slot = Some(session.clone());
        }
        let mut registered = Vec::new();
        let mut started = false;

        let result = catch_unwind(AssertUnwindSafe(|| {
            let native = &session.native;
            for (event, callback) in LIFECYCLE_EVENTS {
                let token = unsafe { (native.jade_on)(event.as_ptr(), *callback) };
                if token == 0 {
                    return Err(native.error("jade_on"));
                }
                registered.push((*event, token));
            }
            let result = unsafe {
                (native.JadeView_init)(0, null(), data_dir.as_ptr(), name.as_ptr(), id.as_ptr(), 0)
            };
            if result == 0 {
                if let Ok(Event::Ready(info)) = receiver.try_recv() {
                    if let Some(message) =
                        info["message"].as_str().or_else(|| info["error"].as_str())
                    {
                        return Err(Error::message(message));
                    }
                }
                return Err(native.error("JadeView_init"));
            }
            started = true;
            match receiver.recv_timeout(Duration::from_secs(30)) {
                Ok(Event::Ready(info)) if info["ok"] == true => {}
                Ok(Event::Ready(info)) => {
                    return Err(Error::message(format!(
                        "JadeView initialization failed: {info}"
                    )));
                }
                _ => return Err(Error::message("Timed out waiting for JadeView app-ready")),
            }
            session.active.store(true, Ordering::Release);
            if let Some(frontend) = frontend {
                let url = mount_frontend(native, &frontend)?;
                *session
                    .frontend
                    .write()
                    .unwrap_or_else(|error| error.into_inner()) = Some(url);
            }
            if let Some(channel) = channel {
                native.accepted(
                    unsafe { (native.register_ipc_handler)(channel.as_ptr(), on_ipc) },
                    "register_ipc_handler",
                )?;
            }

            let context = Context(session.clone());
            let main = context.open(window)?;
            if let Some(ready) = self.ready {
                ready(context, main.clone())?;
            }
            while let Ok(event) = receiver.recv() {
                match event {
                    Event::AllClosed | Event::Exit => return Ok(()),
                    Event::Failed(id) if id == main.id => {
                        return Err(Error::message("JadeView could not create the main window"));
                    }
                    _ => {}
                }
            }
            Ok(())
        }))
        .unwrap_or_else(|_| Err(Error::message("The Rust ready callback panicked")));

        session.active.store(false, Ordering::Release);
        if started {
            let native = &session.native;
            native.accepted(
                unsafe { (native.jadeview_exit_wait)(30_000) },
                "jadeview_exit_wait",
            )?;
        } else {
            for (event, token) in registered {
                unsafe { (session.native.jade_off)(event.as_ptr(), token) };
            }
        }
        lock(&ACTIVE).take();
        result
    }
}

fn path_string(path: &Path) -> Result<CString> {
    let canonical = path
        .canonicalize()
        .map_err(|error| Error::message(format!("{}: {error}", path.display())))?;
    let text = canonical
        .to_str()
        .ok_or_else(|| Error::message("JadeView paths must be valid UTF-8"))?;
    Ok(CString::new(text)?)
}

fn mount_frontend(native: &ffi::Native, path: &Path) -> Result<Url> {
    let path = path_string(path)?;
    let mut url = [0 as c_char; 1024];
    native.accepted(
        unsafe {
            (native.set_protocol_service_path)(path.as_ptr(), url.as_mut_ptr(), url.len(), 0)
        },
        "set_protocol_service_path",
    )?;
    let text = c_buffer(&url)?;
    Url::parse(text)
        .map_err(|error| Error::message(format!("Invalid JadeView frontend URL: {error}")))
}

fn c_buffer(buffer: &[c_char]) -> Result<&str> {
    let bytes = unsafe { std::slice::from_raw_parts(buffer.as_ptr().cast::<u8>(), buffer.len()) };
    CStr::from_bytes_until_nul(bytes)
        .ok()
        .and_then(|string| string.to_str().ok())
        .ok_or_else(|| Error::message("JadeView returned an invalid UTF-8 string"))
}

#[derive(Clone)]
pub struct Context(Arc<Session>);

impl Context {
    pub fn runtime(&self) -> &Runtime {
        &self.0.runtime
    }

    pub fn frontend_url(&self, page: &str) -> Result<String> {
        self.0
            .frontend
            .read()
            .unwrap_or_else(|error| error.into_inner())
            .as_ref()
            .ok_or_else(|| Error::message("No local frontend is configured"))?
            .join(page)
            .map(|url| url.into())
            .map_err(|error| Error::message(error.to_string()))
    }

    pub fn engine_version(&self) -> Result<String> {
        let native = self.0.usable()?;
        let mut buffer = [0 as c_char; 128];
        native.accepted(
            unsafe { (native.get_webview_version)(buffer.as_mut_ptr(), buffer.len()) },
            "get_webview_version",
        )?;
        Ok(c_buffer(&buffer)?.into())
    }

    pub fn is_windows_11(&self) -> bool {
        self.0
            .usable()
            .is_ok_and(|native| unsafe { (native.is_windows_11)() } != 0)
    }

    pub fn clipboard_read_text(&self) -> Result<String> {
        let native = self.0.usable()?;
        let mut buffer = vec![0 as c_char; 4096];
        loop {
            native.accepted(
                unsafe { (native.clipboard_read_text)(buffer.as_mut_ptr(), buffer.len() as i32) },
                "clipboard_read_text",
            )?;
            let text = c_buffer(&buffer)?;
            if text.len() + 4 < buffer.len() {
                return Ok(text.into());
            }
            if buffer.len() == 8 * 1024 * 1024 {
                return Err(Error::message("Clipboard text exceeds the 8 MiB limit"));
            }
            buffer.resize(buffer.len() * 2, 0);
        }
    }

    pub fn clipboard_write_text(&self, text: &str) -> Result<()> {
        let native = self.0.usable()?;
        let text = CString::new(text)?;
        native.accepted(
            unsafe { (native.clipboard_write_text)(text.as_ptr()) },
            "clipboard_write_text",
        )
    }

    pub fn exit(&self) {
        let _ = self.0.events.send(Event::Exit);
    }

    pub fn open(&self, window: Window) -> Result<WindowHandle> {
        let native = self.0.usable()?;
        let url = match window.source {
            WindowSource::Remote(url) => url,
            WindowSource::Local(page) => self.frontend_url(&page)?,
        };
        let parsed = Url::parse(&url)
            .map_err(|error| Error::message(format!("Invalid window URL: {error}")))?;
        let url = CString::new(url)?;
        let title = CString::new(window.title)?;
        let mut options = MaybeUninit::<ffi::WindowOptions>::uninit();
        let mut settings = MaybeUninit::<ffi::WebviewSettings>::uninit();
        if unsafe {
            (native.window_options_default)(options.as_mut_ptr(), size_of::<ffi::WindowOptions>())
        } != 0
        {
            return Err(native.error("window_options_default"));
        }
        if unsafe {
            (native.webview_settings_default)(
                settings.as_mut_ptr(),
                size_of::<ffi::WebviewSettings>(),
            )
        } != 0
        {
            return Err(native.error("webview_settings_default"));
        }
        let (mut options, mut settings) =
            unsafe { (options.assume_init(), settings.assume_init()) };
        options.title = title.as_ptr();
        (options.width, options.height) = window.size;
        if let Some(minimum) = window.min_size {
            (options.min_width, options.min_height) = minimum;
        }
        options.theme = window.theme.native().as_ptr();
        options.title_bar_style = window.titlebar.native().as_ptr();
        options.background_material = window.backdrop.native().as_ptr();
        options.transparent = i32::from(!matches!(window.backdrop, Backdrop::Default));
        options.resizable = i32::from(window.resizable);
        options.noframe = i32::from(window.frameless);
        options.hide_window = i32::from(!window.visible);
        options.titlebar_back = i32::from(window.chrome_buttons);
        options.titlebar_refresh = i32::from(window.chrome_buttons);
        options.titlebar_icon = i32::from(window.chrome_buttons);
        settings.devtools = if window.devtools { 2 } else { 0 };
        let features = ffi::WindowFeatures {
            size: size_of::<ffi::WindowFeatures>() as u32,
            abi: ffi::ABI,
            content_protection: 0,
            auto_save_state: 0,
            splash: null(),
            corner_radius: 0,
        };
        let id = unsafe {
            (native.create_webview_window)(url.as_ptr(), 0, &options, &settings, &features)
        };
        if id == 0 {
            return Err(native.error("create_webview_window"));
        }
        lock(&self.0.owned).insert(id, parsed);
        Ok(WindowHandle {
            id,
            session: self.0.clone(),
        })
    }
}

#[derive(Clone)]
pub struct WindowHandle {
    id: u32,
    session: Arc<Session>,
}

macro_rules! window_actions {
    ($($name:ident ($($argument:ident: $ty:ty => $value:expr),*) => $native:ident;)+) => {
        $(pub fn $name(&self, $($argument: $ty),*) -> Result<()> {
            let native = self.session.usable()?;
            native.accepted(unsafe { (native.$native)(self.id, $($value),*) }, stringify!($native))
        })+
    };
}

impl WindowHandle {
    pub fn id(&self) -> u32 {
        self.id
    }

    pub fn webview(&self) -> Result<WebView> {
        let native = self.session.usable()?;
        let id = unsafe { (native.get_default_webview)(self.id) };
        if id == 0 {
            return Err(native.error("get_default_webview"));
        }
        Ok(WebView {
            id,
            session: self.session.clone(),
        })
    }

    window_actions! {
        set_theme(theme: Theme => theme.native().as_ptr()) => set_window_theme;
        set_backdrop(backdrop: Backdrop => backdrop.native().as_ptr()) => set_window_backdrop;
        set_size(width: i32 => width, height: i32 => height) => set_window_size;
        set_resizable(resizable: bool => i32::from(resizable)) => set_window_resizable;
        set_visible(visible: bool => i32::from(visible)) => set_window_visible;
        set_titlebar_components(back: bool => i32::from(back), refresh: bool => i32::from(refresh),
            icon: bool => i32::from(icon), minimize: bool => i32::from(minimize),
            maximize: bool => i32::from(maximize)) => set_titlebar_components;
        focus() => set_window_focus;
        minimize() => minimize_window;
        toggle_maximize() => toggle_maximize_window;
        close() => close_window;
    }

    pub fn set_title(&self, title: &str) -> Result<()> {
        let native = self.session.usable()?;
        let title = CString::new(title)?;
        native.accepted(
            unsafe { (native.set_window_title)(self.id, title.as_ptr()) },
            "set_window_title",
        )
    }

    pub fn set_background_color(&self, color: &str) -> Result<()> {
        let native = self.session.usable()?;
        let color = CString::new(color)?;
        native.accepted(
            unsafe { (native.set_window_background_color)(self.id, color.as_ptr()) },
            "set_window_background_color",
        )
    }
}

#[derive(Clone)]
pub struct WebView {
    id: u32,
    session: Arc<Session>,
}

impl WebView {
    pub fn id(&self) -> u32 {
        self.id
    }

    pub fn window(&self) -> Result<WindowHandle> {
        let native = self.session.usable()?;
        let id = unsafe { (native.get_webview_parent_window_id)(self.id) };
        if id == 0 {
            return Err(native.error("get_webview_parent_window_id"));
        }
        Ok(WindowHandle {
            id,
            session: self.session.clone(),
        })
    }

    pub fn url(&self) -> Result<String> {
        let native = self.session.usable()?;
        let mut buffer = [0 as c_char; 4096];
        native.accepted(
            unsafe { (native.get_webview_url)(self.id, buffer.as_mut_ptr(), buffer.len() as i32) },
            "get_webview_url",
        )?;
        Ok(c_buffer(&buffer)?.into())
    }

    pub fn navigate(&self, url: &str) -> Result<u64> {
        let native = self.session.usable()?;
        let url = CString::new(url)?;
        let request = unsafe { (native.navigate_webview)(self.id, url.as_ptr()) };
        if request == 0 {
            Err(native.error("navigate_webview"))
        } else {
            Ok(request)
        }
    }

    pub fn emit(&self, event: &str, value: &Value) -> Result<()> {
        let native = self.session.usable()?;
        let event = CString::new(event)?;
        let value = CString::new(value.to_string())?;
        native.accepted(
            unsafe { (native.send_ipc_message)(self.id, event.as_ptr(), value.as_ptr()) },
            "send_ipc_message",
        )
    }
}
