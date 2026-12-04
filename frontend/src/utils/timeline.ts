import { useSyncExternalStore } from 'react'

export interface TimelineState {
  /** Slider hour, 0..48 after the departure hour. */
  hour: number
  showHeatmap: boolean
}

const FRAME_MARK = 'heatmap-frame-start'

/**
 * Slider state shared by the slider and the map layers it drives, outside React state so a
 * slider move re-renders only those two and never the route layers around them. Slider input
 * is coalesced to at most one commit per animation frame.
 */
export class TimelineStore {
  private state: TimelineState = { hour: 0, showHeatmap: true }
  private readonly listeners = new Set<() => void>()
  private pendingHour: number | null = null
  private frameRequest = 0

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  getState = (): TimelineState => this.state

  requestHour(hour: number): void {
    this.pendingHour = hour
    if (this.frameRequest === 0) this.frameRequest = requestAnimationFrame(this.flush)
  }

  setShowHeatmap(show: boolean): void {
    if (show !== this.state.showHeatmap) this.set({ ...this.state, showHeatmap: show })
  }

  dispose(): void {
    cancelAnimationFrame(this.frameRequest)
    this.frameRequest = 0
    this.listeners.clear()
  }

  private flush = (): void => {
    this.frameRequest = 0
    const hour = this.pendingHour
    this.pendingHour = null
    if (hour === null || hour === this.state.hour) return
    if (import.meta.env.DEV) performance.mark(FRAME_MARK)
    this.set({ ...this.state, hour })
  }

  private set(next: TimelineState): void {
    this.state = next
    for (const listener of this.listeners) listener()
  }
}

export function useTimeline<T>(store: TimelineStore, select: (state: TimelineState) => T): T {
  const snapshot = (): T => select(store.getState())
  return useSyncExternalStore(store.subscribe, snapshot, snapshot)
}

/**
 * Development only: time from a slider commit until the map has the new data
 * (`heatmap-data`) and until the first frame drawn with it (`heatmap-frame`).
 */
export function measureFrameSwitch(stage: 'heatmap-data' | 'heatmap-frame'): void {
  if (!import.meta.env.DEV || performance.getEntriesByName(FRAME_MARK, 'mark').length === 0) return
  performance.measure(stage, FRAME_MARK)
  if (stage === 'heatmap-frame') performance.clearMarks(FRAME_MARK)
}
