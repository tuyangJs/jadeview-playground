# Rust Playground

先在仓库根目录运行 npm ci 和 npm run build，再启动 Rust 宿主。

    cargo run --locked --manifest-path hosts/rust/Cargo.toml

[Rust SDK](../../sdk/rust/) 在 Cargo 构建时自动下载并静态链接 JadeView。可执行文件使用系统的 WebView2 Runtime。概览会显示 Rust 宿主。IPC 和剪贴板页面接入了原生示例，其他示例会显示支持状态。

调试时先运行 npm run dev，然后执行下面的命令。也可用 --dev <URL> 指定 Vite 地址。

    cargo run --locked --manifest-path hosts/rust/Cargo.toml -- --dev

可用 --frontend 指定前端目录或受运行库支持的资源包，用 JADEVIEW_STATIC_LIB 可以指定本机编译的 JadeView 静态库。--data 用于指定独立的宿主数据目录。

真实窗口验证会打开 Playground 和 IPC 示例窗口，检查 Rust 宿主握手、JSON 往返和宿主主动推送，然后自动退出。

    cargo run --locked --manifest-path hosts/rust/Cargo.toml -- --smoke
