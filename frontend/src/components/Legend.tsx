import { useState } from 'react'

import { LEVEL_COLOR, LEVEL_LABEL, LEVELS, UNKNOWN_COLOR, UNKNOWN_LABEL } from '../utils/risk'
import { WeatherAttribution } from './WeatherAttribution'

export function Legend() {
  // The toggle only shows on narrow screens, where the open legend would cover much of the
  // map; elsewhere the legend is always open and this state is unused.
  const [open, setOpen] = useState(false)

  return (
    <div className={open ? 'legend is-open' : 'legend'} aria-label="Map legend">
      <button
        type="button"
        className="legend__toggle"
        aria-expanded={open}
        aria-controls="map-legend-body"
        onClick={() => setOpen(!open)}
      >
        Legend {open ? '▾' : '▸'}
      </button>
      <div id="map-legend-body" className="legend__body">
        <ul className="legend__levels">
          {LEVELS.map((level) => (
            <li key={level}>
              <span className="swatch" style={{ background: LEVEL_COLOR[level] }} />
              {LEVEL_LABEL[level]}
            </li>
          ))}
          <li>
            <span className="swatch" style={{ background: UNKNOWN_COLOR }} />
            {UNKNOWN_LABEL}
          </li>
        </ul>
        <ul className="legend__lines">
          <li>
            <span className="line-swatch line-swatch--selected" />
            Selected route, by risk
          </li>
          <li>
            <span className="line-swatch line-swatch--muted" />
            Other routes (click to select)
          </li>
          <li>
            <span className="heat-swatch" />
            Corridor forecast at the slider time
          </li>
          <li>
            <span className="truck truck--legend" />
            Truck at the slider time
          </li>
        </ul>
      </div>
      {/* Outside the collapsible part: Open-Meteo's licence asks for it next to the data. */}
      <WeatherAttribution />
    </div>
  )
}
