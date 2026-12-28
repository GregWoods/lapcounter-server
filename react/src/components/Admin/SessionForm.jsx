import { useState } from 'react';
import './Admin.css';

// Race types offered in the session form. 'Points' = Finishing Position (race ends on
// laps, scored by position); 'FastestLap' = Fastest Lap (race ends on time, personal best).
const RACE_TYPES = ['Points', 'FastestLap'];
const SESSION_TYPE_LABELS = { Points: 'Finishing Position', FastestLap: 'Fastest Lap', Championship: 'Championship' };

const DEFAULT_LAPS = 20;
const DEFAULT_MINUTES = 5;
const DEFAULT_RACES_PER_DRIVER = 3;
const DEFAULT_MAX_SIT_OUTS = 2;
const DEFAULT_MIN_LAP_TIME = 3;
const DEFAULT_YELLOW_GRACE_SECONDS = 5;
const DEFAULT_YELLOW_LAP_PENALTY_LAPS = 1;
const DEFAULT_POINTS = '10, 8, 6, 4, 3, 2';

const DEFAULT_SAFETY_CAR_POWER_PCT = 40;

// An empty box is null (not yet filled in), a typed 0 stays 0.
const intOrNull = (value) => (value === '' ? null : parseInt(value, 10));

function parsePoints(str) {
    if (!str) return '';
    try {
        const parsed = JSON.parse(str);
        return Array.isArray(parsed) ? parsed.join(', ') : str;
    } catch {
        return str;
    }
}

function serializePoints(str) {
    if (!str || !str.trim()) return null;
    const nums = str.split(',').map(s => parseInt(s.trim(), 10)).filter(n => !isNaN(n));
    return JSON.stringify(nums);
}

// readOnly shows a started session's settings as saved: every field disabled, no Save.
// timers: the online Layer 1s that can time laps (useLayer1Status), finest first.
export default function SessionForm({ initial, meetingId, onSave, onCancel, hasPowerControl, previousYellowGraceSeconds, timers = [], readOnly = false }) {
    const [form, setForm] = useState(() => ({
        session_type: initial?.session_type ?? 'Points',
        end_condition_info: initial?.end_condition_info ?? DEFAULT_LAPS,
        // Both nullable on purpose (no automatic end / no sit-out limit), so a saved
        // null must stay null rather than being replaced by a new session's default.
        races_per_driver: initial ? initial.races_per_driver : DEFAULT_RACES_PER_DRIVER,
        max_sit_outs: initial ? initial.max_sit_outs : DEFAULT_MAX_SIT_OUTS,
        // A new session starts from the meeting's previous session's value, else the default.
        yellow_grace_seconds: initial?.yellow_grace_seconds ?? previousYellowGraceSeconds ?? DEFAULT_YELLOW_GRACE_SECONDS,
        safety_car_power_pct: initial?.safety_car_power_pct ?? DEFAULT_SAFETY_CAR_POWER_PCT,
        yellow_lap_penalty_laps: initial?.yellow_lap_penalty_laps ?? DEFAULT_YELLOW_LAP_PENALTY_LAPS,
        start_grid: initial?.start_grid ?? 'BehindLine',
        min_lap_time: initial?.min_lap_time ?? DEFAULT_MIN_LAP_TIME,
        // A new session with two Layer 1s running picks the finest one (Greg, 2026-12-12:
        // GPIO); a saved null stays null, which lapdata resolves the same way.
        timing_source: initial ? (initial.timing_source ?? null)
            : (timers.length > 1 ? timers[0].name : null),
        // A session with none saved gets the default. A started one shows what it has.
        scoring_points: parsePoints(initial?.scoring_points) || (readOnly ? '' : DEFAULT_POINTS),
    }));
    const [saving, setSaving] = useState(false);
    const [error, setError] = useState(null);

    const set = (field, value) => setForm(f => ({ ...f, [field]: value }));

    const isFastestLap = form.session_type === 'FastestLap';
    // Two yellow flags, each its own RaceControl button (#73): the Dash Window, on any
    // Layer 1, and the Safety Car, only with power control (a reduced power is the whole
    // point of it). The lap penalty is what stands in for a power cut, so it is only for a
    // Layer 1 without one. Editing follows the Layer 1 running now; viewing shows what the
    // session was saved with: a lap penalty that is switched on.
    const showSafetyCar = hasPowerControl;
    // Which Layer 1 counts laps (#116): a choice only when two that can time laps are
    // online. Viewing a started session shows a choice that was made.
    const showTimingSource = readOnly ? !!form.timing_source : timers.length > 1;
    const showLapPenalty = readOnly
        ? form.yellow_lap_penalty_laps > 0
        : !hasPowerControl;
    // Null means no sit-out limit — the "Sit-out penalty" toggle is just a friendlier
    // face on that same nullability, rather than a separate field.
    const sitOutPenaltyEnabled = form.max_sit_outs != null;
    const handleSitOutPenaltyToggle = (checked) => {
        set('max_sit_outs', checked ? (initial?.max_sit_outs ?? DEFAULT_MAX_SIT_OUTS) : null);
    };

    const handleSessionTypeChange = (newType) => {
        setForm(f => ({
            ...f,
            session_type: newType,
            end_condition_info: newType === 'FastestLap' ? DEFAULT_MINUTES : DEFAULT_LAPS,
        }));
    };

    const handleSubmit = async (e) => {
        e.preventDefault();
        setSaving(true);
        setError(null);
        const payload = {
            meeting_id: meetingId,
            session_type: form.session_type,
            // 'Laps' for Finishing Position races, 'Time' for Fastest Lap races.
            end_condition: isFastestLap ? 'Time' : 'Laps',
            end_condition_info: form.end_condition_info || null,
            races_per_driver: form.races_per_driver || null,
            max_sit_outs: form.max_sit_outs || null,
            // 0 is a real Dash Window (the race stops at once), so only an empty box falls
            // back to the default.
            yellow_grace_seconds: form.yellow_grace_seconds ?? DEFAULT_YELLOW_GRACE_SECONDS,
            safety_car_power_pct: form.safety_car_power_pct || DEFAULT_SAFETY_CAR_POWER_PCT,
            // Only without power control, where it stands in for a power cut, and only in a
            // Finishing Position session (there is no yellow flag in Fastest Lap).
            yellow_lap_penalty_laps: (!hasPowerControl && !isFastestLap)
                ? (form.yellow_lap_penalty_laps || DEFAULT_YELLOW_LAP_PENALTY_LAPS) : 0,
            start_grid: form.start_grid,
            min_lap_time: form.min_lap_time || DEFAULT_MIN_LAP_TIME,
            timing_source: form.timing_source || null,
            scoring_method: isFastestLap ? 'FastestLap' : 'PositionPoints',
            scoring_points: isFastestLap ? null : serializePoints(form.scoring_points?.trim() ? form.scoring_points : DEFAULT_POINTS),
        };
        try {
            await onSave(payload);
        } catch (err) {
            setError(err.message);
            setSaving(false);
        }
    };

    return (
        <form className="admin-form admin-session-form" onSubmit={handleSubmit}>
            {/* A disabled fieldset disables every control inside it, so no field can be missed. */}
            <fieldset className="admin-form-fieldset" disabled={readOnly}>
            <div className="admin-form-row">
                <label>Race type</label>
                <select value={form.session_type} onChange={e => handleSessionTypeChange(e.target.value)}>
                    {RACE_TYPES.map(t => <option key={t} value={t}>{SESSION_TYPE_LABELS[t]}</option>)}
                </select>
            </div>
            <div className="admin-form-row">
                <label>{isFastestLap ? 'Duration' : 'Race laps'}</label>
                <div className="admin-form-inline-value">
                    <input
                        className="admin-input-narrow"
                        type="number"
                        value={form.end_condition_info || ''}
                        onChange={e => set('end_condition_info', parseInt(e.target.value) || null)}
                        min="1"
                    />
                    <span className="admin-form-unit">{isFastestLap ? 'min' : 'laps'}</span>
                </div>
            </div>
            {!isFastestLap && (
                <div className="admin-form-row">
                    <label>Points scoring</label>
                    <input
                        value={form.scoring_points || ''}
                        onChange={e => set('scoring_points', e.target.value)}
                    />
                </div>
            )}
            <div className="admin-form-row">
                <label>Races per driver</label>
                <input
                    className="admin-input-narrow"
                    type="number"
                    value={form.races_per_driver || ''}
                    onChange={e => set('races_per_driver', parseInt(e.target.value) || null)}
                    min="1"
                />
            </div>
            <div className="admin-form-row">
                <label>Sit-out penalty</label>
                <label className="admin-toggle">
                    <input
                        type="checkbox"
                        checked={sitOutPenaltyEnabled}
                        onChange={e => handleSitOutPenaltyToggle(e.target.checked)}
                    />
                    <span className="admin-toggle-track"><span className="admin-toggle-thumb" /></span>
                </label>
            </div>
            {sitOutPenaltyEnabled && (
                <div className="admin-form-field-group">
                    <div className="admin-form-row">
                        <label>Max sit-outs</label>
                        <input
                            className="admin-input-narrow"
                            type="number"
                            value={form.max_sit_outs || ''}
                            onChange={e => set('max_sit_outs', parseInt(e.target.value) || null)}
                            min="1"
                        />
                    </div>
                    <p className="admin-form-hint">Driver is disqualified from the session after this many sit-outs.</p>
                </div>
            )}
            <div className="admin-form-row">
                <label>Start grid</label>
                <select value={form.start_grid} onChange={e => set('start_grid', e.target.value)}>
                    <option value="BehindLine">Behind the finish line</option>
                    <option value="InFrontOfLine">In front of the finish line</option>
                </select>
            </div>
            <div className="admin-form-field-group">
                <div className="admin-form-row">
                    <label>Minimum lap time</label>
                    <div className="admin-form-inline-value">
                        <input
                            className="admin-input-narrow"
                            type="number"
                            value={form.min_lap_time ?? ''}
                            onChange={e => set('min_lap_time', parseFloat(e.target.value) || null)}
                            min="0.1"
                            step="0.1"
                        />
                        <span className="admin-form-unit">s</span>
                    </div>
                </div>
                <p className="admin-form-hint">Crossings closer together than this are ignored as false triggers. Set below your fastest genuine lap.</p>
            </div>
            {showTimingSource && (
                <div className="admin-form-field-group">
                    <div className="admin-form-row">
                        <label>Count laps from</label>
                        <select value={form.timing_source ?? ''} onChange={e => set('timing_source', e.target.value || null)}>
                            <option value="">Automatic{timers[0] ? ` (${timers[0].label})` : ''}</option>
                            {timers.map(t => <option key={t.name} value={t.name}>{t.label}</option>)}
                            {/* A saved choice that isn't running now still shows as itself. */}
                            {form.timing_source && !timers.some(t => t.name === form.timing_source) && (
                                <option value={form.timing_source}>{form.timing_source} (not running)</option>
                            )}
                        </select>
                    </div>
                    <p className="admin-form-hint">Both are running. Laps count from this one only; the other&apos;s crossings are recorded for comparison. If it goes offline, the race pauses.</p>
                </div>
            )}
            {/* No yellow flag in a Fastest Lap race (#73), so nothing to set. */}
            {!isFastestLap && (
            <div className="admin-form-section">
                <h4 className="admin-form-section-title">Yellow Flag</h4>
                <div className="admin-form-field-group">
                    <div className="admin-form-row">
                        <label>Dash Window</label>
                        <div className="admin-form-inline-value">
                            <input
                                className="admin-input-narrow"
                                type="number"
                                value={form.yellow_grace_seconds ?? ''}
                                onChange={e => set('yellow_grace_seconds', intOrNull(e.target.value))}
                                min="0"
                            />
                            <span className="admin-form-unit">s</span>
                        </div>
                    </div>
                    <p className="admin-form-hint">
                        Yellow Flag - Dash Window: cars still on track race on at full power for this
                        long, then the race stops and laps stop counting.
                    </p>
                </div>
                {showSafetyCar && (
                    <div className="admin-form-field-group">
                        <div className="admin-form-row">
                            <label>Safety Car power</label>
                            <div className="admin-form-inline-value">
                                <input
                                    className="admin-input-narrow"
                                    type="number"
                                    value={form.safety_car_power_pct ?? ''}
                                    onChange={e => set('safety_car_power_pct', intOrNull(e.target.value))}
                                    min="1"
                                    max="100"
                                />
                                <span className="admin-form-unit">%</span>
                            </div>
                        </div>
                        <p className="admin-form-hint">
                            Yellow Flag - Safety Car: every car runs at this power, with no overtaking,
                            until you resume. Laps still count.
                        </p>
                    </div>
                )}
                {showLapPenalty && (
                    <div className="admin-form-field-group">
                        <div className="admin-form-row">
                            <label>Penalty</label>
                            <div className="admin-form-inline-value">
                                <input
                                    className="admin-input-narrow"
                                    type="number"
                                    value={form.yellow_lap_penalty_laps || ''}
                                    onChange={e => set('yellow_lap_penalty_laps', parseInt(e.target.value) || null)}
                                    min="1"
                                />
                                <span className="admin-form-unit">laps</span>
                            </div>
                        </div>
                        <p className="admin-form-hint">Taken off a driver who crosses the line after the Dash Window ends, once per yellow flag. Their later laps don&apos;t count either.</p>
                    </div>
                )}
            </div>
            )}
            </fieldset>
            {error && <p className="admin-error">{error}</p>}
            <div className="admin-form-actions">
                {readOnly ? (
                    <button type="button" className="admin-btn-ghost" onClick={onCancel}>Close</button>
                ) : (
                    <>
                        <button type="button" className="admin-btn-ghost" onClick={onCancel}>Cancel</button>
                        <button type="submit" className="admin-btn-primary" disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>
                    </>
                )}
            </div>
        </form>
    );
}
