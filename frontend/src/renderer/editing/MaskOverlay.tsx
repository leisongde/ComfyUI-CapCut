import { useRef, useSyncExternalStore, type PointerEvent as ReactPointerEvent } from 'react'
import { useEditor } from '@/hooks/use-editor'
import { usePlaybackTime } from './playback-time'
import {
  getClipMaskLocalTime,
  normalizeClipMaskSettings,
  replaceClipMask,
  resolveClipMaskAtTime,
  updateClipMaskProperty,
  type ClipMask,
  type ClipMaskKeyframeProperty,
  type ClipMaskSettings
} from './clip-mask'
import type { ImageElement, VideoElement } from '@/types/timeline'

type MaskElement = VideoElement | ImageElement
type MaskField = 'clipMask' | 'colorAdjustmentMask'
type DragKind = 'position' | 'feather' | 'rotation' | 'size'
type MaskPointerEvent = ReactPointerEvent<HTMLElement>

const RESIZABLE_MASK_TYPES = new Set<ClipMask['type']>([
  'circle',
  'rectangle',
  'arc',
  'star',
  'heart'
])

type MaskTarget = {
  trackId: string
  element: MaskElement
  field: MaskField
  settings: ClipMaskSettings
  mask: ClipMask
  localTime: number
}

type DragState = {
  pointerId: number
  kind: DragKind
  trackId: string
  elementId: string
  field: MaskField
  maskId: string
  settings: ClipMaskSettings
  initialPosition: { x: number; y: number }
  initialRotation: number
  initialFeather: number
  initialSize: { width: number; height: number }
  startClientX: number
  startClientY: number
  centerClientX: number
  centerClientY: number
  startAngle: number
  localTime: number
  duration: number
  captureTarget: HTMLElement
}

function getMaskTargets(
  editor: ReturnType<typeof useEditor>,
  canvasSize: { width: number; height: number },
  currentTime: number
): MaskTarget[] {
  const selected = editor.selection.getSelectedElements()
  const targets: MaskTarget[] = []
  for (const { track, element } of editor.timeline.getElementsWithTracks({ elements: selected })) {
    if (element.type !== 'video' && element.type !== 'image') continue
    if ('hidden' in track && track.hidden) continue
    if ('hidden' in element && element.hidden) continue
    if (currentTime < element.startTime || currentTime >= element.startTime + element.duration) continue

    const localTime = getClipMaskLocalTime({
      startTime: element.startTime,
      duration: element.duration,
      timelineTime: currentTime
    })
    for (const field of ['clipMask', 'colorAdjustmentMask'] as const) {
      const settings = normalizeClipMaskSettings(
        (element as MaskElement & Record<MaskField, unknown>)[field],
        canvasSize,
        element.duration
      )
      if (!settings.enabled) continue
      for (const sourceMask of settings.masks) {
        if (!sourceMask.enabled) continue
        targets.push({
          trackId: track.id,
          element,
          field,
          settings,
          mask: resolveClipMaskAtTime(sourceMask, localTime),
          localTime
        })
      }
    }
  }
  return targets
}

function updateMaskProperty(
  editor: ReturnType<typeof useEditor>,
  drag: DragState,
  property: ClipMaskKeyframeProperty,
  value: number | { x: number; y: number } | { width: number; height: number },
  pushHistory: boolean
) {
  const sourceMask = drag.settings.masks.find((mask) => mask.id === drag.maskId)
  if (!sourceMask) return
  const updatedMask = updateClipMaskProperty({
    mask: sourceMask,
    property,
    value,
    localTime: drag.localTime,
    duration: drag.duration
  })
  const settings = replaceClipMask(drag.settings, drag.maskId, updatedMask)
  editor.timeline.updateElements({
    updates: [{
      trackId: drag.trackId,
      elementId: drag.elementId,
      updates: { [drag.field]: settings }
    }],
    pushHistory
  })
}

function rotatePoint(x: number, y: number, degrees: number): { x: number; y: number } {
  const radians = (degrees * Math.PI) / 180
  const cosine = Math.cos(radians)
  const sine = Math.sin(radians)
  return { x: x * cosine - y * sine, y: x * sine + y * cosine }
}

function shortestAngleDelta(angle: number): number {
  while (angle > Math.PI) angle -= Math.PI * 2
  while (angle < -Math.PI) angle += Math.PI * 2
  return angle
}

function getLocalPointer(
  drag: DragState,
  event: MaskPointerEvent,
  displaySize: { width: number; height: number },
  canvasSize: { width: number; height: number }
): { x: number; y: number } {
  const scaleX = canvasSize.width / Math.max(1, displaySize.width)
  const scaleY = canvasSize.height / Math.max(1, displaySize.height)
  const screenX = (event.clientX - drag.centerClientX) * scaleX
  const screenY = (event.clientY - drag.centerClientY) * scaleY
  return rotatePoint(screenX, screenY, -drag.initialRotation)
}

function getLocalPointerFromClient(
  drag: DragState,
  clientX: number,
  clientY: number,
  displaySize: { width: number; height: number },
  canvasSize: { width: number; height: number }
): { x: number; y: number } {
  const scaleX = canvasSize.width / Math.max(1, displaySize.width)
  const scaleY = canvasSize.height / Math.max(1, displaySize.height)
  return rotatePoint(
    (clientX - drag.centerClientX) * scaleX,
    (clientY - drag.centerClientY) * scaleY,
    -drag.initialRotation
  )
}

function MaskControlLine({
  target,
  displaySize,
  canvasSize,
  onStart
}: {
  target: MaskTarget
  displaySize: { width: number; height: number }
  canvasSize: { width: number; height: number }
  onStart: (event: MaskPointerEvent, target: MaskTarget, kind: DragKind) => void
}) {
  const { mask, settings } = target
  const displayScale = canvasSize.width > 0 ? displaySize.width / canvasSize.width : 1
  const centerX = (canvasSize.width / 2 + mask.position.x) * displayScale
  const centerY = (canvasSize.height / 2 + mask.position.y) * displayScale
  const lineLength = Math.max(38, Math.min(180, Math.max(mask.width, mask.height) * 0.5)) * displayScale
  const active = settings.activeMaskId === mask.id
  const color = active ? '#26b8ff' : '#f5f5f5'
  const corners = RESIZABLE_MASK_TYPES.has(mask.type)
    ? [
        { x: -mask.width / 2, y: -mask.height / 2, label: '宸︿笂' },
        { x: mask.width / 2, y: -mask.height / 2, label: '鍙充笂' },
        { x: -mask.width / 2, y: mask.height / 2, label: '宸︿笅' },
        { x: mask.width / 2, y: mask.height / 2, label: '鍙充笅' }
      ]
    : []

  return (
    <div
      className="pointer-events-none absolute"
      style={{
        left: centerX,
        top: centerY,
        width: 1,
        height: 1,
        zIndex: active ? 1102 : 1101,
        transform: `rotate(${mask.rotation}deg)`
      }}
    >
      <div
        className="pointer-events-none absolute left-0 top-0"
        style={{
          width: 1,
          height: lineLength * 2,
          transform: `translate(-0.5px, ${-lineLength}px)`,
          backgroundColor: color,
          filter: 'drop-shadow(0 0 1px #000)'
        }}
      />
      <span
        className="pointer-events-auto absolute left-1/2 size-4 -translate-x-1/2 -translate-y-1/2 rounded-full border-2"
        style={{ top: -lineLength, backgroundColor: color, borderColor: '#111', cursor: 'ns-resize', touchAction: 'none' }}
        onPointerDown={(event) => onStart(event, target, 'feather')}
        aria-label="鎷栧姩钂欑増缇藉寲"
      />
      <span
        className="pointer-events-auto absolute left-1/2 size-4 -translate-x-1/2 -translate-y-1/2 rounded-full border-2"
        style={{
          top: lineLength,
          backgroundColor: color,
          borderColor: '#111',
          cursor: 'crosshair',
          touchAction: 'none'
        }}
        onPointerDown={(event) => onStart(event, target, 'rotation')}
        aria-label="鏃嬭浆钂欑増"
      />
      <span
        className="pointer-events-auto absolute left-1/2 top-1/2 size-4 -translate-x-1/2 -translate-y-1/2 rounded-full border-2"
        style={{ backgroundColor: color, borderColor: '#111', cursor: 'move', touchAction: 'none' }}
        onPointerDown={(event) => onStart(event, target, 'position')}
        aria-label="鎷栧姩钂欑増浣嶇疆"
      />
      {corners.map((corner) => (
        <span
          key={corner.label}
          className="pointer-events-auto absolute size-4 -translate-x-1/2 -translate-y-1/2 rounded-sm border-2"
          style={{
            left: corner.x * displayScale,
            top: corner.y * displayScale,
            backgroundColor: color,
            borderColor: '#111',
            cursor: corner.x < 0
              ? (corner.y < 0 ? 'nw-resize' : 'sw-resize')
              : (corner.y < 0 ? 'ne-resize' : 'se-resize'),
            touchAction: 'none'
          }}
          onPointerDown={(event) => onStart(event, target, 'size')}
          aria-label={`璋冩暣钂欑増${corner.label}澶у皬`}
        />
      ))}
    </div>
  )
}

export function MaskOverlay({ displaySize }: { displaySize: { width: number; height: number } }) {
  const editor = useEditor()
  const currentTime = usePlaybackTime(editor.playback)
  const selectedElements = useSyncExternalStore(
    (listener) => editor.selection.subscribe(listener),
    () => editor.selection.getSelectedElements()
  )
  const activeProject = editor.project.getActive()
  const canvasSize = activeProject.settings.canvasSize
  const dragRef = useRef<DragState | null>(null)
  const overlayRef = useRef<HTMLDivElement | null>(null)
  const targets = getMaskTargets(editor, canvasSize, currentTime)

  if (selectedElements.length === 0 || displaySize.width === 0 || displaySize.height === 0) return null

  const getCenterClient = (target: MaskTarget) => {
    const rect = overlayRef.current?.getBoundingClientRect()
    const displayScale = canvasSize.width > 0 ? displaySize.width / canvasSize.width : 1
    return {
      x: (rect?.left ?? 0) + (canvasSize.width / 2 + target.mask.position.x) * displayScale,
      y: (rect?.top ?? 0) + (canvasSize.height / 2 + target.mask.position.y) * displayScale
    }
  }

  const startDrag = (event: MaskPointerEvent, target: MaskTarget, kind: DragKind) => {
    event.preventDefault()
    event.stopPropagation()
    const center = getCenterClient(target)
    const drag: DragState = {
      pointerId: event.pointerId,
      kind,
      trackId: target.trackId,
      elementId: target.element.id,
      field: target.field,
      maskId: target.mask.id,
      settings: target.settings,
      initialPosition: { ...target.mask.position },
      initialRotation: target.mask.rotation,
      initialFeather: target.mask.feather,
      initialSize: { width: target.mask.width, height: target.mask.height },
      startClientX: event.clientX,
      startClientY: event.clientY,
      centerClientX: center.x,
      centerClientY: center.y,
      startAngle: Math.atan2(event.clientY - center.y, event.clientX - center.x),
      localTime: target.localTime,
      duration: target.element.duration,
      captureTarget: event.currentTarget
    }
    dragRef.current = drag
    event.currentTarget.setPointerCapture(event.pointerId)
  }

  const applyDrag = (event: MaskPointerEvent, pushHistory: boolean) => {
    const drag = dragRef.current
    if (!drag || event.pointerId !== drag.pointerId) return
    const sourceMask = drag.settings.masks.find((mask) => mask.id === drag.maskId)
    if (!sourceMask) return
    const scaleX = canvasSize.width / Math.max(1, displaySize.width)
    const scaleY = canvasSize.height / Math.max(1, displaySize.height)
    if (drag.kind === 'position') {
      updateMaskProperty(editor, drag, 'position', {
        x: drag.initialPosition.x + (event.clientX - drag.startClientX) * scaleX,
        y: drag.initialPosition.y + (event.clientY - drag.startClientY) * scaleY
      }, pushHistory)
      return
    }
    if (drag.kind === 'feather') {
      const localPointer = getLocalPointer(drag, event, displaySize, canvasSize)
      const startLocalPointer = getLocalPointerFromClient(
        drag,
        drag.startClientX,
        drag.startClientY,
        displaySize,
        canvasSize
      )
      const value = Math.max(
        0,
        Math.min(
          Math.max(canvasSize.width, canvasSize.height),
          drag.initialFeather - (localPointer.y - startLocalPointer.y)
        )
      )
      updateMaskProperty(editor, drag, 'feather', value, pushHistory)
      return
    }
    if (drag.kind === 'rotation') {
      const angle = Math.atan2(event.clientY - drag.centerClientY, event.clientX - drag.centerClientX)
      updateMaskProperty(
        editor,
        drag,
        'rotation',
        drag.initialRotation + (shortestAngleDelta(angle - drag.startAngle) * 180) / Math.PI,
        pushHistory
      )
      return
    }
    const localPointer = getLocalPointer(drag, event, displaySize, canvasSize)
    let width = Math.max(1, Math.abs(localPointer.x) * 2)
    let height = Math.max(1, Math.abs(localPointer.y) * 2)
    if (sourceMask.aspectLocked) {
      const ratio = drag.initialSize.width / Math.max(1, drag.initialSize.height)
      const scale = Math.max(
        width / Math.max(1, drag.initialSize.width),
        height / Math.max(1, drag.initialSize.height)
      )
      width = Math.max(1, drag.initialSize.width * scale)
      height = Math.max(1, width / ratio)
    }
    updateMaskProperty(editor, drag, 'size', { width, height }, pushHistory)
  }

  const handleMove = (event: MaskPointerEvent) => {
    applyDrag(event, false)
  }

  const finishDrag = (event: MaskPointerEvent) => {
    const drag = dragRef.current
    if (!drag || event.pointerId !== drag.pointerId) return
    applyDrag(event, true)
    dragRef.current = null
    if (drag.captureTarget.hasPointerCapture(event.pointerId)) {
      drag.captureTarget.releasePointerCapture(event.pointerId)
    }
  }

  return (
    <div
      ref={overlayRef}
      className="pointer-events-none absolute inset-0"
      onPointerMove={handleMove}
      onPointerUp={finishDrag}
      onPointerCancel={finishDrag}
    >
      {targets.map((target) => (
        <MaskControlLine
          key={`${target.element.id}:${target.field}:${target.mask.id}`}
          target={target}
          displaySize={displaySize}
          canvasSize={canvasSize}
          onStart={startDrag}
        />
      ))}
    </div>
  )
}

