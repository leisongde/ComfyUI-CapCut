import type { EditorCore } from '@/core'
import { createAudioContext, createTimelineAudioBuffer } from '@/lib/media/audio'
import { CanvasRenderer } from '@/services/renderer/canvas-renderer'
import { buildScene } from '@/services/renderer/scene-builder'
import { SceneExporter } from '@/services/renderer/scene-exporter'
import type { MediaAsset } from '@/types/assets'
import type { ImageElement, TimelineTrack, VideoElement } from '@/types/timeline'
import { generateUUID } from '@/utils/id'
import { toast } from 'sonner'
import { createStoredMediaAsset, flushMedia, storageService } from './adapters/storage'
import { isAdjustmentElement, rangesOverlap } from './adjustment-layer'
import { inspectGeneratedDirectorMedia } from './director-output-media'

export interface DirectorMediaOptions<Element extends ImageElement | VideoElement> {
  editor: EditorCore
  element: Element
  mediaAsset: MediaAsset
}

const preparingEditors = new WeakSet<EditorCore>()

function getRenderTracks(tracks: TimelineTrack[], clip: ImageElement | VideoElement): TimelineTrack[] {
  const clipTrack = tracks.find(track => track.type === 'video' && track.elements.some(element => element.id === clip.id))
  if (!clipTrack) throw new Error('当前片段已移除，请重新选择')
  const overlapsClip = (element: Pick<VideoElement, 'hidden' | 'startTime' | 'duration'>) =>
    !element.hidden && rangesOverlap(element, clip)
  const relativeToClip = <T extends { startTime: number }>(element: T): T =>
    ({ ...element, startTime: element.startTime - clip.startTime })
  return tracks.flatMap<TimelineTrack>(track => {
    if (track.type === 'audio' || (track.hidden && track !== clipTrack)) return []
    if (track.type === 'text') {
      return [{ ...track, elements: track.elements.filter(overlapsClip).map(relativeToClip) }]
    }
    if (track.type === 'sticker') {
      return [{ ...track, elements: track.elements.filter(overlapsClip).map(relativeToClip) }]
    }
    const elements = track.hidden ? [] : track.elements
      .filter(element => isAdjustmentElement(element) && overlapsClip(element))
      .map(relativeToClip)
    if (track === clipTrack) elements.push({ ...clip, startTime: 0, hidden: false })
    return elements.length ? [{ ...track, hidden: false, transitions: [], elements }] : []
  })
}

export async function prepareDirectorMedia(
  { editor, element, mediaAsset }: DirectorMediaOptions<ImageElement | VideoElement>,
  videoFps = 24
): Promise<{ source: MediaAsset; toastId: string | number } | null> {
  if (preparingEditors.has(editor)) return null
  const project = editor.project.getActive()
  const projectId = project.metadata.id
  const activeSceneId = editor.scenes.getActiveScene().id
  const assertCurrentScene = () => {
    if (editor.project.getActiveOrNull()?.metadata.id !== projectId || editor.scenes.getActiveScene().id !== activeSceneId)
      throw new Error('剪辑工程或场景已切换，请重新选择片段')
  }
  const clip = { ...element }
  const label = clip.type === 'image' ? '图片' : '视频片段'
  preparingEditors.add(editor)
  const toastId = toast.loading(`正在渲染当前${label}的剪辑效果…`)
  try {
    if (mediaAsset.type !== clip.type || !mediaAsset.url || !mediaAsset.file)
      throw new Error(`无法读取当前${label}素材`)
    const tracks = getRenderTracks(editor.timeline.getTracks(), clip)
    const mediaAssets = [mediaAsset]
    const { canvasSize, originalCanvasSize, background, fps } = project.settings
    const { width, height } = canvasSize
    const duration = clip.duration
    const node = buildScene({ tracks, mediaAssets, duration, canvasSize, fitCanvasSize: originalCanvasSize ?? canvasSize, background })
    const clipTime = editor.playback.getCurrentTime() - clip.startTime
    const sampleTime = clipTime >= 0 && clipTime < duration ? clipTime : 0
    const name = `${(clip.name || mediaAsset.name).replace(/\.[^.]+$/, '')}（已剪辑）`
    await flushMedia()
    assertCurrentScene()
    const id = generateUUID()
    let asset: MediaAsset
    if (clip.type === 'image') {
      const renderer = new CanvasRenderer({ width, height, fps, imageSmoothingQuality: 'high' })
      const canvas = document.createElement('canvas')
      canvas.width = width
      canvas.height = height
      await renderer.renderToCanvas({ node, time: sampleTime, targetCanvas: canvas })
      const blob = await new Promise<Blob>((resolve, reject) => {
        canvas.toBlob(value => {
          if (value) resolve(value)
          else reject(new Error('图片编码失败，请重试'))
        }, 'image/png')
      })
      const file = new File([blob], `${name}.png`, { type: 'image/png' })
      asset = { id, name: file.name, type: 'image', file, width, height }
    } else {
      const audioContext = createAudioContext()
      const audioBuffer = await createTimelineAudioBuffer({ tracks, mediaAssets, duration, audioContext })
        .finally(() => audioContext.close())
      assertCurrentScene()
      const outputWidth = Math.max(2, Math.round(width / 2) * 2)
      const outputHeight = Math.max(2, Math.round(height / 2) * 2)
      const exporter = new SceneExporter({
        width: outputWidth, height: outputHeight, sourceWidth: width, sourceHeight: height,
        fps: videoFps, format: 'mp4', quality: 'high', shouldIncludeAudio: Boolean(audioBuffer),
        audioBuffer: audioBuffer ?? undefined
      })
      exporter.on('progress', progress => {
        toast.loading(`正在渲染当前${label}的剪辑效果… ${Math.round(progress * 100)}%`, { id: toastId })
      })
      const buffer = await exporter.export({ rootNode: node })
      if (!buffer) throw new Error('视频片段渲染失败')
      assertCurrentScene()
      const file = new File([buffer], `${name}.mp4`, { type: 'video/mp4' })
      asset = { id, name: file.name, type: 'video', file, width: outputWidth, height: outputHeight, duration, fps: videoFps }
      const preview = await inspectGeneratedDirectorMedia({ ...asset })
      asset.thumbnailUrl = preview.thumbnailUrl
    }
    assertCurrentScene()
    await storageService.saveMediaAsset({ projectId, mediaAsset: asset })
    assertCurrentScene()
    const { file, ...details } = asset
    const source = createStoredMediaAsset(projectId, { ...details, mimeType: file.type, size: file.size, lastModified: file.lastModified })
    editor.media.setAssets({ assets: [...editor.media.getAssets(), source] })
    return { source, toastId }
  } catch (error) {
    toast.error(`发送${label}失败`, { id: toastId, description: error instanceof Error ? error.message : String(error) })
    return null
  } finally {
    preparingEditors.delete(editor)
  }
}
