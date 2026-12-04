import { LEVEL_COLOR, LEVEL_LABEL, LEVELS, UNKNOWN_COLOR, UNKNOWN_LABEL } from '../utils/risk'
import { WeatherAttribution } from './WeatherAttribution'

export function Legend() {
  return (
    <div className="legend" aria-label="Map legend">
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
      <WeatherAttribution />
    </div>
  )
}
