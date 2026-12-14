import { useEffect, useRef, useState, type MouseEvent } from "react";
import { jade, Menu } from "jadeview";

import { api, type MenuSelection } from "../../bridge";
import { Button, Switch } from "../../components/controls";
import { Card, Code, Foot, Group, Row } from "../../components/primitives";
import { SourceCode } from "../../components/SourceCode";
import { MENU_SNIPPETS } from "../../data/menuSnippets";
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

function MenuResult({ frontend }: { frontend?: MenuSelection | null } = {}) {
  const host = useMenuSelection();
  const selection = frontend ?? host;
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

/** 完全自定义的下拉菜单：直接在当前窗口弹出，不打开独立示例窗口。 */
export function CustomMenuDemo({ toast, window }: DemoProps) {
  const [pendingMenu, setPendingMenu] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [frontendSelection, setFrontendSelection] = useState<MenuSelection | null>(null);
  const menuIcon = useRef<SVGSVGElement>(null);
  const frontendMenu = useRef<Menu | null>(null);
  useEffect(() => {
    if (!jade.supports("menu.popup")) return;
    const menu = Menu.buildFromTemplate([
      { id: "sdk.open", label: "打开", icon: menuIcon.current ?? undefined,
        click: (item) => setFrontendSelection({ name: "menu-command", item_id: item.id }) },
      { type: "separator" },
      { id: "sdk.wrap", type: "checkbox", label: "自动换行", checked: true,
        click: (item) => setFrontendSelection({ name: "menu-command", item_id: item.id }) },
    ]);
    frontendMenu.current = menu;
    void menu.prepare().catch(() => {});
    return () => {
      frontendMenu.current = null;
      void menu.dispose().catch(() => {});
    };
  }, [window.theme]);
  const requestInFlight = useRef(false);
  useEffect(() => {
    if (!pendingMenu || pendingMenu === "context") return;
    // Native popups generally open before a loading indicator could be useful.
    const timer = globalThis.setTimeout(() => setBusy(pendingMenu), 200);
    return () => globalThis.clearTimeout(timer);
  }, [pendingMenu]);
  const anchors = useRef<Partial<Record<"basic" | "cascade" | "selection", HTMLSpanElement | null>>>({});

  const open = async (
    variant: "basic" | "cascade" | "selection" | "context",
    position?: { x: number; y: number },
  ) => {
    if (requestInFlight.current) return;
    requestInFlight.current = true;
    setPendingMenu(variant);
    try {
      if (variant === "context" && frontendMenu.current) {
        await frontendMenu.current.popup(position);
      } else {
        setFrontendSelection(null);
        await api.menuPopup(variant, position);
      }
    } catch (error) {
      toast(error instanceof Error ? error.message : String(error), "error");
    } finally {
      requestInFlight.current = false;
      setPendingMenu(null);
      setBusy(null);
    }
  };

  /** 菜单贴在下拉按钮左下方弹出；拿不到按钮位置时退回鼠标位置。 */
  const openBelow = (variant: "basic" | "cascade" | "selection") => {
    const rect = anchors.current[variant]?.getBoundingClientRect();
    void open(variant, rect ? { x: Math.round(rect.left), y: Math.round(rect.bottom + 6) } : undefined);
  };

  /** 只在该区域弹出 SDK 菜单。 */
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
          <Row label="右键区域" hint="通过前端 SDK 弹出菜单，并使用区域内的 SVG 作为菜单图标。" block>
            <div className="pg-menu-dropzone" onContextMenu={openContextMenu}>
              <svg ref={menuIcon} viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="currentColor"
                strokeWidth="1.6" strokeLinejoin="round" aria-hidden="true">
                <rect x="7" y="3" width="10" height="18" rx="5" />
                <path d="M12 3v6" />
                <path d="M12 3h2.5A2.5 2.5 0 0 1 17 5.5V9h-5z" fill="currentColor" stroke="none" />
              </svg>
              <strong>在此区域点击鼠标右键</strong>
              <span>只有这块区域弹出自定义菜单</span>
            </div>
          </Row>
          <MenuResult frontend={frontendSelection} />
        </Card>
      </Group>
      <Group title="参考代码">
        <Card className="pg-source">
          <SourceCode code={MENU_SNIPPETS.custommenu.HTML} language="HTML" snippets={MENU_SNIPPETS.custommenu} />
        </Card>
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
