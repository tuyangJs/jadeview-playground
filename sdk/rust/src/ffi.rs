use crate::{Error, Result};
use std::{
    ffi::{CStr, c_char, c_void},
    mem::{MaybeUninit, size_of},
};

pub(crate) const ABI: u32 = 0x0003_0004;
pub(crate) type Callback = extern "system" fn(u32, *const c_char) -> *mut c_char;

#[repr(C)]
struct AbiInfo {
    version: u32,
    pointer_bits: u32,
    window: u32,
    webview: u32,
}

#[repr(C)]
pub(crate) struct WindowOptions {
    struct_size: u32,
    abi_version: u32,
    pub title: *const c_char,
    pub width: i32,
    pub height: i32,
    pub resizable: i32,
    pub noframe: i32,
    pub title_bar_style: *const c_char,
    pub transparent: i32,
    pub background_color: *const c_char,
    always_on_top: i32,
    pub theme: *const c_char,
    maximized: i32,
    maximizable: i32,
    minimizable: i32,
    x: i32,
    y: i32,
    pub min_width: i32,
    pub min_height: i32,
    max_width: i32,
    max_height: i32,
    fullscreen: i32,
    focus: i32,
    pub hide_window: i32,
    use_page_icon: i32,
    skip_taskbar: i32,
    no_activate: i32,
    pub background_material: *const c_char,
    pub titlebar_back: i32,
    pub titlebar_refresh: i32,
    pub titlebar_icon: i32,
}

#[repr(C)]
pub(crate) struct WebviewSettings {
    struct_size: u32,
    abi_version: u32,
    autoplay: i32,
    background_throttling: i32,
    allow_right_click: i32,
    user_agent: *const c_char,
    preload_js: *const c_char,
    allow_fullscreen: i32,
    cors_allowed_origins: *const c_char,
    password_autofill: i32,
    form_autofill: i32,
    incognito: i32,
    disable_clipboard: i32,
    proxy_url: *const c_char,
    focused: i32,
    profile_name: *const c_char,
    pub devtools: i32,
    zoom_factor: f64,
    background_color: *const c_char,
}

#[repr(C)]
pub(crate) struct WindowFeatures {
    pub size: u32,
    pub abi: u32,
    pub content_protection: i32,
    pub auto_save_state: i32,
    pub splash: *const c_void,
    pub corner_radius: u32,
}

macro_rules! native {
    ($($name:ident: unsafe extern "system" fn($($argument:ty),* $(,)?) $(-> $output:ty)?;)+) => {
        #[allow(non_snake_case)]
        mod symbols {
            use super::*;
            unsafe extern "system" {
                $(pub fn $name($(_: $argument),*) $(-> $output)?;)+
                pub fn jade_get_abi_info(out: *mut AbiInfo, capacity: usize) -> i32;
            }
            unsafe extern "C" {
                pub fn jadeview_rust_manifest_anchor();
            }
        }

        #[allow(non_snake_case)]
        pub(crate) struct Native {
            $(pub $name: unsafe extern "system" fn($($argument),*) $(-> $output)?,)+
        }

        impl Native {
            pub fn linked() -> Result<Self> {
                // Force the COFF member carrying the Common Controls manifest dependency into the EXE.
                unsafe { symbols::jadeview_rust_manifest_anchor() };
                let mut info = MaybeUninit::<AbiInfo>::uninit();
                if unsafe { symbols::jade_get_abi_info(info.as_mut_ptr(), size_of::<AbiInfo>()) } != 0 {
                    return Err(Error::message("Could not read the linked JadeView ABI"));
                }
                let info = unsafe { info.assume_init() };
                if info.version != ABI || info.pointer_bits != usize::BITS
                    || info.window as usize != size_of::<WindowOptions>()
                    || info.webview as usize != size_of::<WebviewSettings>()
                {
                    return Err(Error::message(format!(
                        "Linked JadeView ABI mismatch (expected {ABI:#010x}/{}-bit, received {:#010x}/{}-bit, window {}, webview {})",
                        usize::BITS, info.version, info.pointer_bits, info.window, info.webview,
                    )));
                }
                Ok(Self { $($name: symbols::$name,)+ })
            }
        }
    };
}

native! {
    jadeview_version: unsafe extern "system" fn(*mut c_char, usize) -> i32;
    JadeView_init: unsafe extern "system" fn(i32, *const c_char, *const c_char, *const c_char, *const c_char, i32) -> i32;
    jadeview_exit_wait: unsafe extern "system" fn(u32) -> i32;
    jade_on: unsafe extern "system" fn(*const c_char, Callback) -> u32;
    jade_off: unsafe extern "system" fn(*const c_char, u32) -> i32;
    jade_last_error_code: unsafe extern "system" fn() -> i32;
    jade_last_error_message: unsafe extern "system" fn() -> *mut c_char;
    jade_text_create: unsafe extern "system" fn(*const c_char) -> *mut c_char;
    jade_text_free: unsafe extern "system" fn(*mut c_char);
    register_ipc_handler: unsafe extern "system" fn(*const c_char, Callback) -> i32;
    set_protocol_service_path: unsafe extern "system" fn(*const c_char, *mut c_char, usize, i32) -> i32;
    create_webview_window: unsafe extern "system" fn(*const c_char, u32, *const WindowOptions, *const WebviewSettings, *const WindowFeatures) -> u32;
    window_options_default: unsafe extern "system" fn(*mut WindowOptions, usize) -> i32;
    webview_settings_default: unsafe extern "system" fn(*mut WebviewSettings, usize) -> i32;
    get_default_webview: unsafe extern "system" fn(u32) -> u32;
    get_webview_parent_window_id: unsafe extern "system" fn(u32) -> u32;
    get_webview_url: unsafe extern "system" fn(u32, *mut c_char, i32) -> i32;
    get_webview_version: unsafe extern "system" fn(*mut c_char, usize) -> i32;
    is_windows_11: unsafe extern "system" fn() -> i32;
    clipboard_read_text: unsafe extern "system" fn(*mut c_char, i32) -> i32;
    clipboard_write_text: unsafe extern "system" fn(*const c_char) -> i32;
    set_window_title: unsafe extern "system" fn(u32, *const c_char) -> i32;
    set_window_theme: unsafe extern "system" fn(u32, *const c_char) -> i32;
    set_window_backdrop: unsafe extern "system" fn(u32, *const c_char) -> i32;
    set_window_background_color: unsafe extern "system" fn(u32, *const c_char) -> i32;
    set_window_size: unsafe extern "system" fn(u32, i32, i32) -> i32;
    set_window_focus: unsafe extern "system" fn(u32) -> i32;
    set_window_visible: unsafe extern "system" fn(u32, i32) -> i32;
    set_window_resizable: unsafe extern "system" fn(u32, i32) -> i32;
    set_titlebar_components: unsafe extern "system" fn(u32, i32, i32, i32, i32, i32) -> i32;
    minimize_window: unsafe extern "system" fn(u32) -> i32;
    toggle_maximize_window: unsafe extern "system" fn(u32) -> i32;
    close_window: unsafe extern "system" fn(u32) -> i32;
    navigate_webview: unsafe extern "system" fn(u32, *const c_char) -> u64;
    send_ipc_message: unsafe extern "system" fn(u32, *const c_char, *const c_char) -> i32;
}

impl Native {
    pub fn error(&self, operation: &'static str) -> Error {
        let code = unsafe { (self.jade_last_error_code)() };
        let pointer = unsafe { (self.jade_last_error_message)() };
        let message = if pointer.is_null() {
            "no additional details".to_owned()
        } else {
            let message = unsafe { CStr::from_ptr(pointer) }
                .to_string_lossy()
                .into_owned();
            unsafe { (self.jade_text_free)(pointer) };
            message
        };
        Error::Native {
            operation,
            code,
            message,
        }
    }

    pub fn accepted(&self, value: i32, operation: &'static str) -> Result<()> {
        if value != 0 {
            Ok(())
        } else {
            Err(self.error(operation))
        }
    }
}
