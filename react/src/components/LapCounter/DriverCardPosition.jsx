import './DriverCardPosition.css';
import FlatFlag from './FlatFlag.jsx';


// Laps counting down to the chequered flag, which takes the whole area.
const DriverCardPosition = ({finished, lapsRemaining}) => (
    <div className={`lapsremaining emphasized${finished ? ' lapsremaining--finished' : ''}`}>
        {/* Still laid out when finished, hidden, so the flag gets exactly the same area.
            Landscape shows the long label, portrait the short one (DriverCard.css). */}
        <div className="timelbl">
            <span className="lbl-long">Laps Remaining</span>
            <span className="lbl-short">Laps left</span>
        </div>
        <div className="laps">{lapsRemaining}</div>
        {finished && <FlatFlag />}
    </div>
);


export default DriverCardPosition;
