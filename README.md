# JadeView Playground

## 1. 初始化

准备 Node.js 22+ 与目标语言运行时（当前内置参考宿主为 Python 3.11+）。Windows 将 JadeView 3.3 的 `JadeView.dll` 放入 `runtime/`，Linux 将相应的 `libJadeView.so` 放入 `runtime/`。

在仓库根目录安装前端依赖：

```sh
npm ci
```

前端从 `jadeview` npm SDK 导入 IPC API。当前依赖使用仓库中随附的 npm 包，`npm ci` 可以直接安装。

## 2. 启动 Python 参考宿主调试

先按 [Python 宿主说明](hosts/python/README.md) 准备 Jadeui 3.3 SDK，再在仓库根目录运行：

```sh
python hosts/python/run.py --dev
# 或根目录兼容入口：
python run.py --dev
```

Playground 会启动 Vite 并打开原生窗口，直接加载 `http://127.0.0.1:5173`。修改前端代码后会热更新，关闭主窗口会一并退出 Vite。

## 3. 启动 Rust 参考宿主

在仓库根目录构建前端并启动 Rust 版。

```sh
npm run build
cargo run --locked --manifest-path hosts/rust/Cargo.toml
```

Rust 宿主构建时自动下载 Windows 静态库并链接进可执行文件。SDK 的快速开始、固定修订号和离线构建参数见 [JadeView Rust SDK](sdk/rust/README.md)。

## 4. 多语言宿主放置与 PR 规范

本仓库采用**跨语言共享前端（`web/`）+ 按语言分目录宿主（`hosts/<lang>/`）**结构，欢迎 Go、Rust、C#、C++ 等宿主通过 PR 直接加入本仓库：

- 多语言宿主目录放置与 `host.json` 清单规范：[hosts/README.md](hosts/README.md)
- 贡献指南与 PR 接入流程：[CONTRIBUTING.md](CONTRIBUTING.md)
- 完整 IPC 协议、`hello` 握手与前端插槽规范：[docs/HOST_INTEGRATION_SPEC.md](docs/HOST_INTEGRATION_SPEC.md)
- 宿主语言自动发现注册入口：[web/src/hosts/languages/](web/src/hosts/languages/)（每种语言一个独立文件，PR 零冲突）
- 前端传输适配层与扩展插槽：[web/src/bridge.ts](web/src/bridge.ts) · [web/src/slots.tsx](web/src/slots.tsx)
