import type { EditorCore } from '@/core'
import type { EditingDirectorPlanningState } from '../../shared/editing'
import { asDirectorDuration } from '../../shared/director-planning'

/** Planning clips extend the preview even when they are individually hidden. */
export function getDirectorPlanningDuration(
  planning: EditingDirectorPlanningState | null | undefined
): number {
  let end = 0
  for (const scene of planning?.scenes ?? []) {
    for (const shot of scene.shots) {
      const startTime = Number(shot.startTime)
      const duration = Number(shot.duration)
      if (!Number.isFinite(startTime) || !Number.isFinite(duration)) continue
      const length = scene.settings.task_type === 'RelayVSR' ? duration : asDirectorDuration(duration, scene.settings)
      end = Math.max(end, Math.max(0, startTime) + length)
    }
  }
  return end
}

/** Preview navigation includes AI planning; export continues to use the native timeline duration. */
export function getPreviewDuration(editor: EditorCore): number {
  const project = editor.project.getActiveOrNull() as {
    directorPlanning?: EditingDirectorPlanningState
  } | null
  return Math.max(
    editor.timeline.getTotalDuration(),
    getDirectorPlanningDuration(project?.directorPlanning)
  )
}
