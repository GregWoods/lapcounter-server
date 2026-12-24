// The portrait race screen with a driver highlighted: the insides of their tall card, and
// of everyone else's short one. The card itself, and where it sits, is DriverCard's.
import Flag from './Flag.jsx';
import { CAR_MEDIA_URL } from '../../endpoints.js';
import './HighlightCard.css';

const CarImage = ({ src }) => (
    <img alt="" src={src}
        onError={(e) => { e.target.onerror = null; e.target.src = `${CAR_MEDIA_URL}/GT_AA_Generic.jpg`; }} />
);

// Green for the driver's own fastest lap, purple for the fastest of the race.
const timeClass = (time, driver) =>
    (time != null && time === driver.bestLap ? (driver.isRaceFastestLap ? 'hl-race-best' : 'hl-best') : '');

export function HighlightedDriver({ driver }) {
    const laps = driver.lapTimes ?? [];
    const { penaltyNotice } = driver;
    return (
        <>
            <div className="hl-name emphasized"><div>{driver.name}</div></div>
            <div className="hl-left">
                <div className="hl-photo"><CarImage src={driver.carImgUrl} /></div>
                <div className="hl-fastest">
                    <span>Fastest lap</span>
                    <strong className={timeClass(driver.bestLap, driver)}>{driver.bestLap?.toFixed(3) ?? '–'}</strong>
                </div>
            </div>
            <div className="hl-times">
                <span>Lap times</span>
                {/* Newest first. Keyed by lap, so a new time is a new item. */}
                <ol>
                    {laps.map((time, lap) => (
                        <li key={lap} className={timeClass(time, driver)}>{time.toFixed(3)}</li>
                    )).reverse()}
                </ol>
            </div>
            <div className="hl-count">
                {penaltyNotice && (
                    <div className="hl-penalty">Penalty −{penaltyNotice.amount} lap{penaltyNotice.amount === 1 ? '' : 's'}</div>
                )}
                {driver.finished ? <Flag /> : (
                    <>
                        <span>Laps left</span>
                        <strong>{driver.lapsRemaining}</strong>
                    </>
                )}
            </div>
        </>
    );
}

// lapdata's gap from the highlighted driver to this one: minus is ahead, plus behind. It
// dates from the highlighted driver's last lap, but the rows are in live order, so after a
// pass it can be for the other side of them: show nothing until their next lap.
function Gap({ gap, below }) {
    if (gap && gap.behind !== below) return <span>–</span>;
    const sign = gap?.behind ? '+' : '−';
    if (gap?.laps) {
        return <><strong>{sign}{gap.laps}</strong><small>lap{gap.laps === 1 ? '' : 's'}</small></>;
    }
    if (gap?.seconds == null) return <span>–</span>;
    return <><span>{sign}{gap.seconds.toFixed(1)}</span><small>sec</small></>;
}

export function OtherDriver({ driver, gap, below }) {
    return (
        <>
            <div className="hl-photo"><CarImage src={driver.carImgUrl} /></div>
            <div className="hl-rowname emphasized"><div>{driver.name}</div></div>
            <div className="hl-gap">{driver.finished ? <Flag /> : <Gap gap={gap} below={below} />}</div>
        </>
    );
}
