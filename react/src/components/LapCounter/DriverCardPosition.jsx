import './DriverCardPosition.css';
import Flag from './Flag.jsx';


// Laps counting down to the chequered flag.
const DriverCardPosition = ({finished, lapsRemaining}) => (
    <div className={`lapsremaining emphasized${finished ? ' lapsremaining--finished' : ''}`}>
        {/* Still laid out when finished, hidden, so the card doesn't change shape.
            Landscape shows the long label, portrait the short one (DriverCard.css). */}
        <div className="timelbl">
            <span className="lbl-long">Laps Remaining</span>
            <span className="lbl-short">Laps left</span>
        </div>
        <div className="laps">{lapsRemaining}</div>
        {finished && <Flag />}
    </div>
);


export default DriverCardPosition;
