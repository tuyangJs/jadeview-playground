# JadeView Rust SDK

一个窗口即可启动。省略网址时，默认打开项目的 web/index.html。

    fn main() -> jadeview::Result<()> {
        jadeview::Window::new("我的应用")
            .url("https://example.com")
            .size(960, 640)
            .run()
    }

## 快速开始

在 Playground 仓库根目录安装命令行工具。

    cargo install --path sdk/rust --locked
    cargo jadeview init my-app
    cd my-app
    cargo run

脚手架会生成可运行的本地 HTML 应用和静态 CRT 配置。SDK 目前可通过仓库内的 Cargo crate 使用。

已有项目可以添加路径依赖。

    [dependencies]
    jadeview = { path = "../jadeview-next-playground/sdk/rust" }

在项目的 .cargo/config.toml 启用静态 MSVC CRT 和 Windows 通用控件清单。

    [target.'cfg(all(windows, target_env = "msvc"))']
    rustflags = ["-C", "target-feature=+crt-static", "-C", "link-arg=/MANIFEST:EMBED"]

## 应用 API

用 App 管理应用、窗口、前端和 IPC。

    use jadeview::{App, Window};
    use serde_json::json;

    fn main() -> jadeview::Result<()> {
        App::new("my-app")
            .frontend("dist")
            .window(Window::new("我的应用"))
            .on_ipc("app", |_app, view, payload| {
                view.emit("app.message", &json!({ "text": "Hello from Rust" }))?;
                Ok(json!({ "echo": payload }))
            })
            .run()
    }

上例另外依赖 serde_json = "1"。前端通过 JadeView Web SDK 的 jade.invoke("app", data) 调用 Rust，通过 jade.on("app.message", callback) 接收推送。宿主回调只接受当前应用创建的默认 WebView 及其配置的来源。请为需要 IPC 的窗口使用自己控制的页面。

Window 描述窗口，App 管理生命周期，Context 可以打开其他窗口、读写剪贴板或退出。WindowHandle 提供主题、背景材料、标题、大小和窗口控制，WebView 提供导航和 JSON 推送。原生错误会作为 Rust Result 返回。

## 静态库与修订号

SDK 对应 [JadeView v3.3.0](https://github.com/JadeViewDocs/JadeView/releases/tag/v3.3.0) 和 ABI 0x00030004。Cargo 构建时根据目标架构自动下载官方静态 .lib，校验 GitHub 的 ZIP SHA-256 和包内 BUILD-INFO.json 的 .lib SHA-256，再链接进 EXE。发行时分发 EXE 和应用资源即可。系统仍须安装 WebView2 Runtime。

后续构建使用本机缓存，每 24 小时检查一次同一标签的新构建号。匹配的新版静态库会在下一次构建时进入 EXE。下载失败时优先使用已校验的缓存。cargo jadeview update 可以立即检查并重编当前项目，cargo jadeview doctor 会显示工具实际链接的 JadeView 版本。

当前官方静态包提供 Windows MSVC x64、x86 与 ARM64。开发机需要相应的 MSVC Build Tools 和 Windows SDK。

| 环境变量 | 用途 |
| --- | --- |
| JADEVIEW_STATIC_LIB | 指定本地的 JadeView 静态 LIB |
| JADEVIEW_BUILD | 固定修订号，例如 26L01 |
| JADEVIEW_OFFLINE=1 | 只使用指定的本地 LIB 或已有缓存 |
| JADEVIEW_CACHE_DIR | 指定独立缓存目录 |
| JADEVIEW_REFRESH=1 | 当前构建即时检查远端修订号 |
| JADEVIEW_GITHUB_TOKEN | 可选 GitHub API 令牌，只用于请求发行元数据 |

JadeView 静态库的分发条款以官方发行仓库为准。
