import { Component, type ErrorInfo, type ReactNode } from 'react'

interface State {
  failed: boolean
}

/** Keeps the route panel usable when the map cannot start (no WebGL, blocked tiles). */
export class MapErrorBoundary extends Component<{ children: ReactNode }, State> {
  override state: State = { failed: false }

  static getDerivedStateFromError(): State {
    return { failed: true }
  }

  override componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error('map failed to load', error, info.componentStack)
  }

  override render(): ReactNode {
    if (this.state.failed) {
      return (
        <div className="map-fallback" role="status">
          <p>The map could not be displayed in this browser (it needs WebGL).</p>
          <p>Route summaries and recommendations are still available in the panel.</p>
        </div>
      )
    }
    return this.props.children
  }
}
