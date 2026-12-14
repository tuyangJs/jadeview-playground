const menuBarTemplate = `[
  { label: '示例', submenu: [
    { label: '发送事件', click: () => report('已点击菜单项') },
    { type: 'separator' },
    { label: '复选示例', type: 'checkbox', checked: true,
      click: ({ checked }) => report(checked ? '已勾选' : '已取消勾选') },
  ] },
]`;

const contextIcon = encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><circle cx="8" cy="8" r="6" fill="#1478ce"/></svg>');
const contextMenuTemplate = `[
  { role: 'copy' },
  { role: 'selectAll' },
  { type: 'separator' },
  { label: 'SVG 图标', icon: 'data:image/svg+xml,${contextIcon}',
    click: () => report('已点击图片图标') },
  { label: '字体图标', icon: { type: 'glyph', codePoint: 0xe72c },
    click: () => report('已点击字体图标') },
]`;

const popupTemplate = `[
  { label: '打开', icon, click: () => report('打开') },
  { label: '最近打开', submenu: [
    { label: '说明文档.md', click: () => report('说明文档.md') },
  ] },
  { label: '主题', submenu: [
    { label: '浅色', type: 'radio', checked: true, click: () => report('已选浅色') },
    { label: '深色', type: 'radio', click: () => report('已选深色') },
  ] },
  { type: 'separator' },
  { label: '自动换行', type: 'checkbox', checked: true,
    click: ({ checked }) => report(checked ? '已开启自动换行' : '已关闭自动换行') },
]`;

// HTML examples resolve the three ESM files from a local copy of the npm package.
const htmlImport = (names: string) => `// 将 jadeview 包的 ES 模块文件放到 ./vendor/jadeview/。
import { ${names} } from './vendor/jadeview/index.js'`;

export const MENU_SNIPPETS = {
  menubar: {
    HTML: `<output id="result"></output>

<script type="module">
  ${htmlImport("Menu, JadeWindow").replaceAll("\n", "\n  ")}

  const result = document.querySelector('#result')
  const report = (message) => { result.textContent = message }
  const menu = Menu.buildFromTemplate(${menuBarTemplate.replaceAll("\n", "\n  ")})
  await JadeWindow.setMenu(menu)
</script>`,
    React: `import { useEffect, useState } from 'react'
import { Menu, JadeWindow } from 'jadeview'

export default function MenuBarExample() {
  const [result, report] = useState('')

  useEffect(() => {
    let mounted = true
    const menu = Menu.buildFromTemplate(${menuBarTemplate.replaceAll("\n", "\n    ")})
    JadeWindow.setMenu(menu).catch(error => {
      if (mounted) report(error.message)
    })
    return () => {
      mounted = false
      void menu.dispose()
    }
  }, [])

  return <output>{result}</output>
}`,
    Vue: `<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { Menu, JadeWindow } from 'jadeview'

const result = ref('')
const report = (message) => { result.value = message }
const menu = Menu.buildFromTemplate(${menuBarTemplate})

onMounted(() => JadeWindow.setMenu(menu))
onUnmounted(() => { void menu.dispose() })
</script>

<template>
  <output>{{ result }}</output>
</template>`,
  },
  contextmenu: {
    HTML: `<textarea aria-label="右键菜单试验区">选中这段文字，再点右键。</textarea>
<output id="result"></output>

<script type="module">
  ${htmlImport("Menu, WebContentsView").replaceAll("\n", "\n  ")}

  const result = document.querySelector('#result')
  const report = (message) => { result.textContent = message }
  const menu = Menu.buildFromTemplate(${contextMenuTemplate.replaceAll("\n", "\n  ")})
  await WebContentsView.setContextMenu(menu)
</script>`,
    React: `import { useEffect, useState } from 'react'
import { Menu, WebContentsView } from 'jadeview'

export default function ContextMenuExample() {
  const [result, report] = useState('')

  useEffect(() => {
    let mounted = true
    const menu = Menu.buildFromTemplate(${contextMenuTemplate.replaceAll("\n", "\n    ")})
    WebContentsView.setContextMenu(menu).catch(error => {
      if (mounted) report(error.message)
    })
    return () => {
      mounted = false
      void menu.dispose()
    }
  }, [])

  return <>
    <textarea aria-label="右键菜单试验区" defaultValue="选中这段文字，再点右键。" />
    <output>{result}</output>
  </>
}`,
    Vue: `<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { Menu, WebContentsView } from 'jadeview'

const text = ref('选中这段文字，再点右键。')
const result = ref('')
const report = (message) => { result.value = message }
const menu = Menu.buildFromTemplate(${contextMenuTemplate})

onMounted(() => WebContentsView.setContextMenu(menu))
onUnmounted(() => { void menu.dispose() })
</script>

<template>
  <textarea v-model="text" aria-label="右键菜单试验区"></textarea>
  <output>{{ result }}</output>
</template>`,
  },
  custommenu: {
    HTML: `<button id="open" type="button">
  <svg id="menu-icon" viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
    <path fill="currentColor" d="M3 5h7l2 2h9v12H3z" />
  </svg>
  打开菜单
</button>
<output id="result"></output>

<script type="module">
  ${htmlImport("Menu").replaceAll("\n", "\n  ")}

  const button = document.querySelector('#open')
  const icon = document.querySelector('#menu-icon')
  const result = document.querySelector('#result')
  const report = (message) => { result.textContent = message }
  const menu = Menu.buildFromTemplate(${popupTemplate.replaceAll("\n", "\n  ")})

  function openMenu(x, y) {
    menu.popup({ x, y }).catch(error => report(error.message))
  }

  button.addEventListener('click', () => {
    const { left, bottom } = button.getBoundingClientRect()
    openMenu(left, bottom + 6)
  })

  button.addEventListener('contextmenu', (event) => {
    event.preventDefault()
    openMenu(event.clientX, event.clientY)
  })
</script>`,
    React: `import { useEffect, useRef, useState } from 'react'
import { Menu } from 'jadeview'

export default function PopupMenuExample() {
  const iconRef = useRef(null)
  const menuRef = useRef(null)
  const [result, report] = useState('')

  useEffect(() => {
    const icon = iconRef.current ?? undefined
    const menu = Menu.buildFromTemplate(${popupTemplate.replaceAll("\n", "\n    ")})
    menuRef.current = menu
    return () => {
      menuRef.current = null
      void menu.dispose()
    }
  }, [])

  function openMenu(x, y) {
    menuRef.current?.popup({ x, y }).catch(error => report(error.message))
  }

  return <>
    <button type="button" onClick={event => {
      const { left, bottom } = event.currentTarget.getBoundingClientRect()
      openMenu(left, bottom + 6)
    }} onContextMenu={event => {
      event.preventDefault()
      openMenu(event.clientX, event.clientY)
    }}>
      <svg ref={iconRef} viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
        <path fill="currentColor" d="M3 5h7l2 2h9v12H3z" />
      </svg>
      打开菜单
    </button>
    <output>{result}</output>
  </>
}`,
    Vue: `<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { Menu } from 'jadeview'

const iconRef = ref(null)
const result = ref('')
const report = (message) => { result.value = message }
let menu

onMounted(() => {
  const icon = iconRef.value ?? undefined
  menu = Menu.buildFromTemplate(${popupTemplate.replaceAll("\n", "\n  ")})
})
onUnmounted(() => { void menu?.dispose() })

function openMenu(x, y) {
  menu?.popup({ x, y }).catch(error => report(error.message))
}

function openBelow(event) {
  const { left, bottom } = event.currentTarget.getBoundingClientRect()
  openMenu(left, bottom + 6)
}
</script>

<template>
  <button type="button" @click="openBelow" @contextmenu.prevent="openMenu($event.clientX, $event.clientY)">
    <svg ref="iconRef" viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
      <path fill="currentColor" d="M3 5h7l2 2h9v12H3z" />
    </svg>
    打开菜单
  </button>
  <output>{{ result }}</output>
</template>`,
  },
};

export function getMenuSnippets(kind: string) {
  return Object.hasOwn(MENU_SNIPPETS, kind) ? MENU_SNIPPETS[kind as keyof typeof MENU_SNIPPETS] : undefined;
}
