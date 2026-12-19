import './NextRace.css';
import { useState, useRef } from 'react';
import { useLoaderData, Link } from 'react-router-dom';
import { carImageUrl, onCarImgError } from '../CarPicker/carImages.js';
import MqttSubscriber from '../MqttSubscriber';
import PageHeader from '../PageHeader/PageHeader';
import { useGuestBase } from '../utils/meetingPaths';
import { API_URL, MQTT_URL } from '../../endpoints.js';


function NextRace() {
    const next_race_setup = useLoaderData();
    const base = useGuestBase();

    if (next_race_setup?.error || !next_race_setup?.lane_assignments) {
        // With a session still in progress the queue is empty, not finished — say so, and
        // point at Race Control, which is where it gets regenerated.
        const sessionRunning = next_race_setup?.activeSessionId != null;
        return (
            <div id="nextrace-page">
                <PageHeader title="Next Race" />
                <div className="nr-empty">
                    <p>{sessionRunning ? 'No races queued for this session' : 'Session has ended'}</p>
                    {sessionRunning
                        ? <Link to={`${base}/racecontrol`} className="nr-empty-link">Regenerate in Race Control</Link>
                        : <Link to={`${base}/results`} className="nr-empty-link">View Results</Link>}
                </div>
            </div>
        );
    }

    return <NextRaceSetupView next_race_setup={next_race_setup} />;
}

function NextRaceSetupView({ next_race_setup }) {
    const [laneAssignments, setLaneAssignments] = useState(next_race_setup.lane_assignments);
    const [otherDrivers, setOtherDrivers] = useState(next_race_setup.other_drivers);

    const [raceNumber, setRaceNumber] = useState(next_race_setup.race_number);
    const [sessionNumber, setSessionNumber] = useState(next_race_setup.session_number ?? null);
    const [sessionRacesTotal, setSessionRacesTotal] = useState(next_race_setup.session_races_total ?? null);

    const refreshPendingRace = () => {
        fetch(`${API_URL}/races/pending/`)
            .then(r => r.ok ? r.json() : null)
            .then(data => {
                if (data) {
                    setLaneAssignments(data.lane_assignments);
                    setOtherDrivers(data.other_drivers);
                    if (data.race_number) setRaceNumber(data.race_number);
                    if (data.session_number != null) setSessionNumber(data.session_number);
                    if (data.session_races_total != null) setSessionRacesTotal(data.session_races_total);
                }
            })
            .catch(() => {});
    };

    const handleRaceControl = (msg) => {
        // reload_lineup: RaceControl edited the queued race (#143), which is where it is edited.
        if (msg.command === 'prepare' || msg.command === 'reload_lineup') refreshPendingRace();
    };

    // Display only (#143): the lineup is edited in Race Control.
    const lastRaceStateRef = useRef(null);
    const handleRaceState = (raceState) => {
        const prev = lastRaceStateRef.current;
        lastRaceStateRef.current = raceState.state;
        // Leaving Abandoned too: a restarted race's replacement (#124) is now the queue head.
        if (raceState.state !== prev && (raceState.state === 'Running' || raceState.state === 'Finished'
            || prev === 'Abandoned')) {
            refreshPendingRace();
        }
    };

    return (
        <div id="nextrace-page">
            <MqttSubscriber
                mqttHost={MQTT_URL}
                onRaceStateMessage={handleRaceState}
                onRaceControlMessage={handleRaceControl}
            />
            <PageHeader title={`Next - ${sessionNumber != null ? `Session ${sessionNumber}, ` : ''}Race ${raceNumber}${sessionRacesTotal != null ? ` of ${sessionRacesTotal}` : ''}`} />
            <div className="nr-columns">

                <div className="nr-col nr-col-assigned">
                    <table className="nr-table">
                        <thead>
                            <tr>
                                <th className="col-toggle">Lane</th>
                                <th className="col-car">Car</th>
                                <th className="col-name">Driver</th>
                                <th className="col-raced">Raced</th>
                            </tr>
                        </thead>
                        <tbody>
                        {laneAssignments.map(driver => (
                            <tr key={driver.lane_number} className={`lane-color-${driver.lane_color}`}>
                                <td className="col-toggle">{driver.lane_number}</td>
                                <td className="col-car">
                                    {driver.id > 0 && driver.lane_enabled && (
                                        <img
                                            src={carImageUrl(driver.car_picture)}
                                            alt="Car"
                                            className="car-thumbnail"
                                            onError={onCarImgError}
                                        />
                                    )}
                                </td>
                                <td className="col-name">{driver.driver_name}</td>
                                <td className="col-raced">{driver.completed_races}</td>
                            </tr>
                        ))}
                        </tbody>
                    </table>
                </div>

                <div className="nr-col nr-col-others">
                    <h1>Other Drivers</h1>
                    <div className="others-scroll">
                        <table className="nr-table">
                            <thead>
                                <tr>
                                    <th className="col-name">Driver</th>
                                    <th className="col-raced">Raced</th>
                                </tr>
                            </thead>
                            <tbody>
                            {otherDrivers.map(driver => (
                                <tr key={driver.id}>
                                    <td className="col-name">{driver.driver_name}</td>
                                    <td className="col-raced">{driver.completed_races}</td>
                                </tr>
                            ))}
                            </tbody>
                        </table>
                    </div>
                </div>

            </div>
        </div>
    );
}

export default NextRace;
