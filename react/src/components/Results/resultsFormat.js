// Shared by the Results page (every session) and the session home page.

export function posClass(pos) {
    if (!pos) return 'pos-dns';
    if (pos === 1) return 'pos-first';
    if (pos === 2) return 'pos-second';
    if (pos === 3) return 'pos-third';
    return 'pos-other';
}

export function fmtLap(t) {
    if (t == null) return '–';
    const s = Number(t).toFixed(3);          // e.g. "4.523" or "12.523"
    const intLen = s.indexOf('.');
    // Pad single-digit seconds with a figure space (digit-width) so columns of
    // single- and double-digit lap times line up on the decimal point.
    return intLen < 2 ? '\u2007'.repeat(2 - intLen) + s : s;
}

export const SESSION_TYPE_LABELS = { Points: 'Points', FastestLap: 'Fastest Lap', Championship: 'Championship' };
