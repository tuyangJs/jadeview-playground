import { useEffect, useRef, useState, type MouseEvent } from "react";

import { api, type MenuSelection } from "../../bridge";
import { Button, Switch } from "../../components/controls";
import { Card, Code, Foot, Group, Row } from "../../components/primitives";
import { SourceCode } from "../../components/SourceCode";
import type { DemoProps } from "./types";

function useMenuSelection() {
  const [selection, setSelection] = useState<MenuSelection | null>(null);
  useEffect(() => {
    let active = true;
    let timer: number;
    const read = async () => {
      try {
        const result = await api.menuSelection();
        if (active) setSelection(result);
      } catch {
        // The example window may be closing while the request is in flight.
      } finally {
        if (active) timer = window.setTimeout(() => void read(), 400);
      }
    };
    void read();
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, []);
  return selection;
}

function MenuResult() {
  const selection = useMenuSelection();
  return (
    <Row label="最近的菜单事件" block>
      <Code>{selection ? JSON.stringify(selection, null, 2) : "等待选择自定义菜单项"}</Code>
    </Row>
  );
}

export function MenubarDemo({ toast, window, refresh }: DemoProps) {
  const installed = window.customMenubar ?? false;
  const [busy, setBusy] = useState(false);

  const install = async () => {
    setBusy(true);
    try {
      await api.menuInstall();
      await refresh();
    } catch (error) {
      toast(error instanceof Error ? error.message : String(error), "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Group title={installed ? "自定义菜单栏" : "默认菜单栏"}>
      <Card>
        <Row label={installed ? "打开顶部的「示例」菜单，点击「复选示例」切换勾选" : "试试顶部的「帮助 → 关于」"}>
          {!installed ? (
            <Button busy={busy} onClick={() => void install()}>替换为自定义菜单</Button>
          ) : null}
        </Row>
        {installed ? <MenuResult /> : null}
      </Card>
      {installed ? <Foot>从启动器重新运行可体验默认菜单栏。</Foot> : null}
    </Group>
  );
}

const POSITION_SNIPPET = `// 1. 量出触发按钮的矩形（WebView 视口坐标，等同窗口客户区 DIP）
const rect = anchorRef.current!.getBoundingClientRect();

// 2. 左边缘对齐按钮，顶边落在按钮下方 6px；量不到时传 undefined 回退鼠标位置
await api.menuPopup("basic", rect
  ? { x: Math.round(rect.left), y: Math.round(rect.bottom + 6) }
  : undefined);`;

const HOST_SNIPPET = `# 3. 宿主把坐标原样交给 Menu.popup；不带坐标时用当前鼠标位置
menu = Menu.build_from_template(native, items)
menu.popup(Window(native, window_id), x=x, y=y)`;

/** 完全自定义的下拉菜单：直接在当前窗口弹出，不打开独立示例窗口。 */
export function CustomMenuDemo({ toast }: DemoProps) {
  const [busy, setBusy] = useState<string | null>(null);
  const anchors = useRef<Partial<Record<"basic" | "cascade" | "selection", HTMLSpanElement | null>>>({});

  const open = async (
    variant: "basic" | "cascade" | "selection" | "context",
    position?: { x: number; y: number },
  ) => {
    setBusy(variant);
    try {
      await api.menuPopup(variant, position);
    } catch (error) {
      toast(error instanceof Error ? error.message : String(error), "error");
    } finally {
      setBusy(null);
    }
  };

  /** 菜单贴在下拉按钮左下方弹出；拿不到按钮位置时退回鼠标位置。 */
  const openBelow = (variant: "basic" | "cascade" | "selection") => {
    const rect = anchors.current[variant]?.getBoundingClientRect();
    void open(variant, rect ? { x: Math.round(rect.left), y: Math.round(rect.bottom + 6) } : undefined);
  };

  /** 只在下方区域拦截右键：先挡掉默认菜单，再让宿主按鼠标位置弹出同一套菜单。 */
  const openContextMenu = (event: MouseEvent<HTMLDivElement>) => {
    event.preventDefault();
    void open("context", { x: Math.round(event.clientX), y: Math.round(event.clientY) });
  };

  return (
    <>
      <Group title="完全自定义的下拉菜单">
        <Card>
          <Row label="基本" hint="最简单的下拉菜单：图标、快捷键与危险项。">
            <span className="pg-menu-anchor" ref={(node) => { anchors.current.basic = node; }}>
              <Button busy={busy === "basic"} onClick={() => openBelow("basic")}>打开菜单 ▾</Button>
            </span>
          </Row>
          <Row label="多级菜单" hint="传入的菜单里有多个层级，悬停子菜单继续展开。">
            <span className="pg-menu-anchor" ref={(node) => { anchors.current.cascade = node; }}>
              <Button busy={busy === "cascade"} onClick={() => openBelow("cascade")}>打开菜单 ▾</Button>
            </span>
          </Row>
          <Row label="单选与多选" hint="单选切换主题，多选切换图标与快捷键，选择会被记住。">
            <span className="pg-menu-anchor" ref={(node) => { anchors.current.selection = node; }}>
              <Button busy={busy === "selection"} onClick={() => openBelow("selection")}>打开菜单 ▾</Button>
            </span>
          </Row>
          <Row label="右键区域" hint="只在这块区域拦截右键，其他位置保持默认菜单；选中状态与下拉菜单共用。" block>
            <div className="pg-menu-dropzone" onContextMenu={openContextMenu}>
              <svg viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="currentColor"
                strokeWidth="1.6" strokeLinejoin="round" aria-hidden="true">
                <rect x="7" y="3" width="10" height="18" rx="5" />
                <path d="M12 3v6" />
                <path d="M12 3h2.5A2.5 2.5 0 0 1 17 5.5V9h-5z" fill="currentColor" stroke="none" />
              </svg>
              <strong>在此区域点击鼠标右键</strong>
              <span>只有这块区域弹出自定义菜单</span>
            </div>
          </Row>
          <MenuResult />
        </Card>
        <Foot>下拉菜单由宿主 popup 接口弹出；右键由区域内的页面事件拦截后通知宿主，按鼠标位置弹出同一套菜单。</Foot>
      </Group>
      <Group title="下拉框的定位逻辑" note="坐标以窗口客户区左上角为原点，单位 DIP">
        <Card>
          <Row label="前端：按按钮矩形定位"
            hint="读取按钮的矩形而不是鼠标位置，键盘触发或鼠标停在按钮边缘时菜单都不会跑偏。" block>
            <div className="pg-source pg-snippet">
              <SourceCode code={POSITION_SNIPPET} language="TypeScript" />
            </div>
          </Row>
          <Row label="宿主：直接交给菜单接口"
            hint="宿主不再换算；菜单超出屏幕时由 JadeView 自动翻转，前端不需要重复计算。" block>
            <div className="pg-source pg-snippet">
              <SourceCode code={HOST_SNIPPET} language="Python" />
            </div>
          </Row>
        </Card>
        <Foot>右键菜单不带坐标，仍按鼠标位置弹出——“跟随鼠标”就是宿主没有拿到坐标时的默认行为。</Foot>
      </Group>
    </>
  );
}

export function ContextMenuDemo({ toast, window, refresh }: DemoProps) {
  const enabled = window.customContextMenu ?? false;
  const [busy, setBusy] = useState(false);

  const configure = async (next: boolean) => {
    setBusy(true);
    try {
      await api.contextMenu({ mode: next ? "sample" : "default" });
      await refresh();
    } catch (error) {
      toast(error instanceof Error ? error.message : String(error), "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Group title="对照默认菜单和自定义菜单">
      <Card>
        <Row label="使用自定义右键菜单" hint="应用到当前 WebView">
          <Switch checked={enabled} disabled={busy} label="使用自定义右键菜单"
            onChange={(value) => void configure(value)} />
        </Row>
        <Row label="选中下面的文字，再点右键" block>
          <textarea className="context-demo pg-native-input" aria-label="右键菜单试验区" rows={3}
            defaultValue="选中这段文字，试试复制；启用自定义菜单后，还可以点击带图标的菜单项。" />
        </Row>
        <MenuResult />
      </Card>
    </Group>
  );
}
