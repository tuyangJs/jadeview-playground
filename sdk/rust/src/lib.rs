mod app;
mod ffi;
mod runtime;

pub use app::{App, Backdrop, Context, Theme, TitleBar, WebView, Window, WindowHandle};
pub use runtime::Runtime;

#[derive(Debug, thiserror::Error)]
pub enum Error {
    #[error("{0}")]
    Message(String),
    #[error("I/O: {0}")]
    Io(#[from] std::io::Error),
    #[error("JSON: {0}")]
    Json(#[from] serde_json::Error),
    #[error("A string contains an embedded NUL")]
    Nul(#[from] std::ffi::NulError),
    #[error("JadeView rejected {operation}: {message} (error {code})")]
    Native {
        operation: &'static str,
        code: i32,
        message: String,
    },
}

impl Error {
    pub fn message(message: impl Into<String>) -> Self {
        Self::Message(message.into())
    }
}

pub type Result<T> = std::result::Result<T, Error>;
