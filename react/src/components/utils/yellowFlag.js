// After a yellow flag's Dash Window the race is Paused, and lapdata publishes the power
// the session gives the cars from then on (race_state.power_pct). Above 0 the cars keep
// circulating slowly: a Virtual Safety Car, not a stopped race. Only a Layer 1 that can
// actually limit power (the power_control capability) makes that true; without it the
// percentage is never enforced, so the race is simply paused.
export function isVirtualSafetyCar(raceState) {
    return raceState?.state === 'Paused'
        && (raceState.power_pct ?? 0) > 0
        && (raceState.capabilities ?? []).includes('power_control');
}
