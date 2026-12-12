import {useState, useEffect} from 'react';
import './YellowFlag.css';



// Smooth tenths for the Dash Window countdown. lapdata sends whole seconds; between
// messages we count down using only time elapsed since the last one arrived
// (performance.now()), never a deadline against this screen's wall clock, so every display
// still agrees. Clamped to stay above the next whole second so a late message can't make
// it dip early.
const useTenthsLeft = (secondsLeft) => {
    const [tenths, setTenths] = useState(secondsLeft);
    useEffect(() => {
        if (secondsLeft == null) return;
        const arrived = performance.now();
        const update = () => {
            const elapsed = (performance.now() - arrived) / 1000;
            setTenths(Math.max(secondsLeft - 1, secondsLeft - elapsed, 0));
        };
        update();
        const id = setInterval(update, 50);
        return () => clearInterval(id);
    }, [secondsLeft]);
    // The first render after secondsLeft appears runs before the effect has set `tenths`.
    return secondsLeft == null ? null : (tenths ?? secondsLeft);
};


// A "no overtaking" road sign: two cars side by side in a red ring, the overtaking one red.
const NoOvertakingIcon = () => (
    <svg className="yellowbaricon" viewBox="0 0 100 100" aria-hidden="true">
        <circle cx="50" cy="50" r="44" fill="white" stroke="#d40000" strokeWidth="11" />
        <g>
            <rect x="24" y="30" width="20" height="40" rx="6" fill="black" />
            <rect x="56" y="30" width="20" height="40" rx="6" fill="#d40000" />
        </g>
    </svg>
);


// One full-width, vertically centred yellow bar for the whole yellow flag (#73). Yellow
// Flag - Dash Window counts down in tenths (secondsLeft set), then says RACE PAUSED with the
// whole screen flashing yellow behind it. Yellow Flag - Safety Car says SAFETY CAR - No
// overtaking, with no flashing: the race is slowed, not stopped, and laps still count.
// Clearing the flag is done from RaceControl.
const YellowFlagRacePaused = ({showMe, secondsLeft, safetyCar}) => {
    const tenthsLeft = useTenthsLeft(secondsLeft);
    if (!showMe) return null;

    const dashWindow = tenthsLeft != null;
    return (
        <div id="yellowbarwrap">
            {!dashWindow && !safetyCar && <div id="yellowflash" />}
            <div id="yellowbar">
                {dashWindow ? (
                    <>
                        <div className="yellowbarline">Yellow Flag - Dash Window ends in…</div>
                        <div>{tenthsLeft.toFixed(1)}</div>
                    </>
                ) : safetyCar ? (
                    <>
                        <div className="yellowbarline">Yellow Flag</div>
                        <div id="yellowbarvsc">SAFETY CAR</div>
                        <div className="yellowbarline"><NoOvertakingIcon /> No overtaking</div>
                    </>
                ) : 'RACE PAUSED'}
            </div>
        </div>
    );
}

export default YellowFlagRacePaused;
