import { useState, useCallback } from 'react';

// Every Layer 1 publishes its own retained status on layer1_status/<name> (#116), so
// two can run side by side (BLE for power, GPIO for timing) without one overwriting the
// other's. This collects them: feed `onLayer1Status` to MqttSubscriber's
// onLayer1StatusMessage. A cleared topic (empty retained message, e.g. deploy.ps1
// forgetting a Layer 1 it stopped on purpose) removes that Layer 1.
//
// `timingSource` is race_state.timing_source: the Layer 1 whose crossings count. With it,
// only that one and any Layer 1 that controls power decide Track offline; without it
// (null: one Layer 1, or no race yet), every Layer 1 does.
//
// ⚠️ Branch on capabilities and on/offline only, never on the name (CLAUDE.md "Layer 1
// capability advertising"). The name is only the key, and the timing source, which is
// the operator's choice of device (#116).
export default function useLayer1Status(timingSource = null) {
    // null until the first message: "unknown", which callers treat as "no capabilities".
    const [statuses, setStatuses] = useState(null);
    const onLayer1Status = useCallback((name, status) => {
        setStatuses(prev => {
            const next = { ...(prev ?? {}) };
            if (status) next[name] = status;
            else delete next[name];
            return next;
        });
    }, []);
    return { ...summarizeLayer1(statuses, timingSource), statuses, onLayer1Status };
}

const isOnline = s => s.online !== false && s.powerbase_connected !== false;

// What the Admin session form calls each Layer 1 that can time laps. Display only.
const TIMER_LABELS = { ble: 'Powerbase (BLE)', gpio: 'Finish-line sensors (GPIO)' };

// trackOnline: every Layer 1 that matters is up. A dead one is a lost link, which stops
// the race (Greg, 2026-10-25): `online` false is its Last Will, and BLE also says
// powerbase_connected false when the powerbase link is down (power can't be cut then).
// A Layer 1 that says neither is online. With a timing source, a Layer 1 that neither
// counts laps nor controls power doesn't matter (#116).
// capabilities: what the attached hardware can do between them.
// errors: why a Layer 1 isn't working, as codes (see utils/layer1Errors.js; BLE only, #118).
// timers: the online Layer 1s that can time laps, finest timing_resolution_ms first, the
// same order lapdata picks a default from.
export function summarizeLayer1(statuses, timingSource = null) {
    const entries = Object.entries(statuses ?? {});
    const matters = ([name, s]) => !timingSource || name === timingSource
        || (s.capabilities ?? []).includes('power_control');
    const relevant = entries.filter(matters).map(([, s]) => s);
    const all = entries.map(([, s]) => s);
    return {
        seen: statuses != null,
        trackOnline: relevant.every(isOnline),
        capabilities: [...new Set(all.flatMap(s => s.capabilities ?? []))],
        errors: relevant.filter(s => s.online !== false && s.error).map(s => s.error),
        timers: entries
            .filter(([, s]) => s.online !== false && (s.capabilities ?? []).includes('lap_timing'))
            .sort(([a, s], [b, t]) => ((s.timing_resolution_ms ?? Infinity) - (t.timing_resolution_ms ?? Infinity))
                || a.localeCompare(b))
            .map(([name, s]) => ({ name, label: TIMER_LABELS[name] ?? name, resolutionMs: s.timing_resolution_ms })),
    };
}
