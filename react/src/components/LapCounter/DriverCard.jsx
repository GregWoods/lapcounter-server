import DriverCardPosition from './DriverCardPosition';
import './DriverCard.css';
import './DriverColors.css';
import DriverCardTime from './DriverCardTime';
import { HighlightedDriver, OtherDriver } from './HighlightCard.jsx';
import { CAR_MEDIA_URL } from '../../endpoints.js';


// `onTap` (portrait only) highlights this driver, or stops highlighting them. While anyone
// is highlighted, `highlight` is that driver as they are on screen.
const DriverCard = ({driver, underStartersOrders, previewDriverCards, highlight, onTap}) => {
    if (!driver) return null;
    let className = 'drivercard driver' + driver.number;
    // An empty lane (no driver assigned) stays as a placeholder in the viewmodel but is
    // never previewed, or it would sit in a slot a real driver's card is using.
    if (!underStartersOrders && (driver.hasStartedRacing || (previewDriverCards && driver.inLineup))) {
        //if (driver.suspended) {
        //    className += ' suspended';
        //} else {
            className += ' show';
        //}
    }


    let lastLapClass = 'lastlaptime';
    let fastestLapClass = 'fastestlaptime';
    if (driver.lastLap == driver.fastestLap) {
        //last lap broke the fastest lap
        if (driver.isRaceFastestLap) {
            //last lap was also race fastest lap
            //both purple
            lastLapClass += ' raceFastestLap';
            fastestLapClass += ' raceFastestLap';
        } else {
            //both green
            lastLapClass += ' personalFastestLap';
            fastestLapClass += ' personalFastestLap';
        }
    } else {
        //last lap was not fastest lap
        //  but driver with race fastest still shows their fastest lap time in purple
        if (driver.isRaceFastestLap) {
            fastestLapClass += ' raceFastestLap';
        }
    }


    // data-order drives the horizontal fly-in slot (CSS .drivercard[data-order=N]).
    // race_state assigns started drivers contiguous positions 1..N, so position
    // is the slot directly.
    const driverPosition = driver.position;

    const tap = onTap && driver.driverId ? () => onTap(driver.driverId) : undefined;

    if (highlight) {
        const big = driver === highlight;
        return (
            <div className={`${className} ${big ? 'hl-big' : 'hl-small'}`} data-order={driverPosition} onClick={tap}
                style={{ '--order': driverPosition, '--after': driverPosition > highlight.position ? 1 : 0 }}>
                {big
                    ? <HighlightedDriver driver={driver} />
                    : <OtherDriver driver={driver} below={driverPosition > highlight.position}
                        gap={highlight.gaps?.find(g => g.driver_id === driver.driverId)} />}
            </div>
        );
    }

    return (
        <div className={className} data-order={driverPosition} onClick={tap}>

            <div className="drivername emphasized">
                <div>{driver.name}</div>
            </div>
            <div className="carimg">
                <img alt="Car Image" src={driver.carImgUrl}
                    onError={(e) => { e.target.onerror = null; e.target.src = `${CAR_MEDIA_URL}/GT_AA_Generic.jpg`; }} />
            </div>

            <div className="drivercontent">
                {driver.penaltyNotice ? (
                    <div className="penaltynotice">Penalty -{driver.penaltyNotice.amount} lap{driver.penaltyNotice.amount === 1 ? '' : 's'}</div>
                ) : (
                    <>
                        <DriverCardTime fastestLapClass={lastLapClass} label="Last Lap" lapTime={driver.lastLap} />
                        <DriverCardTime fastestLapClass={fastestLapClass} label="Fastest Lap" lapTime={driver.fastestLap} />
                    </>
                )}
            </div>

            <DriverCardPosition finished={driver.finished} lapsRemaining={driver.lapsRemaining} />

        </div>
    );
}

export default DriverCard;