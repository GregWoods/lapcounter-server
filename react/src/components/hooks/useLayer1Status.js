import { useState, useCallback } from 'react';

// Every Layer 1 publishes its own retained status on layer1_status/<name> (#116), so
// two can run side by side (BLE for power, GPIO for timing) without one overwriting the
// other's. This collects them: feed `onLayer1Status` to MqttSubscriber's
// onLayer1StatusMessage. A cleared topic (empty retained message, e.g. deploy.ps1
// forgetting a Layer 1 it stopped on purpose) removes that Layer 1.
//
// ⚠️ Branch on capabilities and on/offline only, never on the name (CLAUDE.md "Layer 1
// capability advertising"). The name is only the key.
export default function useLayer1Status() {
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
    return { ...summarizeLayer1(statuses), statuses, onLayer1Status };
}

// trackOnline: every Layer 1 we know of is up. A dead one is a lost link, which stops
// the race (Greg, 2026-10-25): `online` false is its Last Will, and BLE also says
// powerbase_connected false when the powerbase link is down (power can't be cut then).
// A Layer 1 that says neither is online.
// capabilities: what the attached hardware can do between them.
// errors: why a Layer 1 isn't working, as codes (see utils/layer1Errors.js; BLE only, #118).
export function summarizeLayer1(statuses) {
    const all = Object.values(statuses ?? {});
    return {
        seen: statuses != null,
        trackOnline: all.every(s => s.online !== false && s.powerbase_connected !== false),
        capabilities: [...new Set(all.flatMap(s => s.capabilities ?? []))],
        errors: all.filter(s => s.online !== false && s.error).map(s => s.error),
    };
}
