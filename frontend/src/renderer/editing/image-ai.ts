import type { ImageElement } from '@/types/timeline'
import { toast } from 'sonner'
import { prepareDirectorMedia, type DirectorMediaOptions } from './director-media-source'
import {
  createFirstLastFrameVideoScene,
  createImageToVideoScene,
  getDirectorPlanning,
  setDirectorPlanning
} from './director-planning'
import { requestDirectorExpansion } from './video-ai'

type OpenImageDirectorOptions = DirectorMediaOptions<ImageElement>

async function openImageDirector(options: OpenImageDirectorOptions, mode: 'I2VA' | 'FL2VA'): Promise<void> {
  const { editor, element } = options
  const prepared = await prepareDirectorMedia(options)
  if (!prepared) return
  const { source, toastId } = prepared
  const imageToVideo = mode === 'I2VA'
  const title = imageToVideo ? '图生视频' : '首尾帧生视频'
  try {
    const createScene = imageToVideo ? createImageToVideoScene : createFirstLastFrameVideoScene
    const result = createScene(getDirectorPlanning(editor.project.getActive()), { element, mediaAsset: source })
    setDirectorPlanning(editor, result.planning)
    editor.playback.seek({ time: Math.max(0, element.startTime) })
    editor.selection.clearSelection()
    requestDirectorExpansion(result.sceneId, result.shotId, mode)
    toast.success(`已打开${title}`, {
      id: toastId,
      description: `已将剪辑后的图片设为首帧，生成时长 ${result.duration.toFixed(1)} 秒`
    })
  } catch (error) {
    toast.error(`打开${title}失败`, { id: toastId, description: error instanceof Error ? error.message : String(error) })
  }
}

export function openImageToVideoDirector(options: OpenImageDirectorOptions): Promise<void> {
  return openImageDirector(options, 'I2VA')
}

export function openFirstLastFrameVideoDirector(options: OpenImageDirectorOptions): Promise<void> {
  return openImageDirector(options, 'FL2VA')
}
