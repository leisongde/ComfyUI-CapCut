import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type PointerEvent } from 'react'
import { Grip } from 'lucide-react'
import { telaLogStore } from './bridge'

type Position = { x: number; y: number }

function clampPosition(panel: HTMLElement, position: Position): Position {
  return {
    x: Math.max(8, Math.min(position.x, window.innerWidth - panel.offsetWidth - 8)),
    y: Math.max(8, Math.min(position.y, window.innerHeight - panel.offsetHeight - 8))
  }
}

export function TelaGenerationLog() {
  const active = useSyncExternalStore(telaLogStore.subscribe, telaLogStore.getSnapshot)
  const [position, setPosition] = useState<Position | null>(null)
  const panelRef = useRef<HTMLElement>(null)
  const outputRef = useRef<HTMLPreElement>(null)
  const drag = useRef<(Position & { pointerId: number }) | null>(null)
  const follow = useRef(true)
  const text = active?.telaLog.text
  const pass = active?.telaLog.pass

  useEffect(() => {
    const onResize = () => {
      const panel = panelRef.current
      if (panel) setPosition(current => current && clampPosition(panel, current))
    }
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])
  useLayoutEffect(() => {
    follow.current = true
    if (!pass) drag.current = null
  }, [pass])
  useLayoutEffect(() => {
    const output = outputRef.current
    if (output && follow.current) output.scrollTop = output.scrollHeight
  }, [text])

  function startDrag(event: PointerEvent<HTMLElement>) {
    if (event.button !== 0 || drag.current || !panelRef.current) return
    const { left, top } = panelRef.current.getBoundingClientRect()
    drag.current = { pointerId: event.pointerId, x: event.clientX - left, y: event.clientY - top }
    event.currentTarget.setPointerCapture(event.pointerId)
  }
  function moveDrag(event: PointerEvent<HTMLElement>) {
    const offset = drag.current
    if (!offset || offset.pointerId !== event.pointerId || !panelRef.current) return
    setPosition(clampPosition(panelRef.current, { x: event.clientX - offset.x, y: event.clientY - offset.y }))
  }
  function endDrag(event: PointerEvent<HTMLElement>) {
    if (drag.current?.pointerId === event.pointerId) drag.current = null
  }

  if (!active) return null
  const percent = Math.max(0, Math.min(100, Math.round(active.percent ?? 0)))
  const sampling = pass === 2 ? 'Tela 二采' : 'Tela 一采'
  const stage = active.stage.includes(sampling) ? sampling : `${sampling} · ${active.stage}`
  return (
    <aside ref={panelRef} className="tela-generation-log" aria-label="Tela H3 生成日志"
      style={position ? { left: position.x, top: position.y, bottom: 'auto' } : undefined}>
      <header className="tela-generation-log-header" onPointerDown={startDrag} onPointerMove={moveDrag}
        onPointerUp={endDrag} onPointerCancel={endDrag} onLostPointerCapture={endDrag}>
        <Grip size={17} aria-hidden="true" />
        <strong>Tela H3 生成日志</strong>
        <span>{percent}%</span>
      </header>
      <progress max={100} value={percent} aria-label="Tela H3 生成进度" />
      <p className="tela-generation-log-stage">{stage}</p>
      <pre ref={outputRef} aria-label="Tela 实时输出" tabIndex={0}
        onScroll={event => {
          const output = event.currentTarget
          follow.current = output.scrollHeight - output.scrollTop - output.clientHeight < 24
        }}>{text || '等待 Tela 输出日志…'}</pre>
    </aside>
  )
}
