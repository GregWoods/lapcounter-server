// A flat chequered flag filling the foot of a finished driver's card: 8 by 4 squares in
// landscape, 4 by 8 in the tall portrait column (CSS picks). No frame: it runs to the
// edges and the card's rounded corners crop it. An even count towards the next card
// (across in landscape, down in portrait) keeps neighbouring flags alternating. Stretched
// to the box, so the squares are nearly square and none is cut off.
function Chequers({ cols, rows, className }) {
    return (
        <svg className={className} viewBox={`0 0 ${cols} ${rows}`} preserveAspectRatio="none" shapeRendering="crispEdges">
            <rect width={cols} height={rows} fill="#fff" />
            {Array.from({ length: cols * rows }, (_, i) => ({ col: i % cols, row: Math.floor(i / cols) }))
                .filter(({ col, row }) => (col + row) % 2 === 1)
                .map(({ col, row }) => <rect key={`${col}-${row}`} x={col} y={row} width="1" height="1" />)}
        </svg>
    );
}

export default function FlatFlag() {
    return (
        <div className="flatflag" role="img" aria-label="Finished">
            <Chequers cols={8} rows={4} className="flatflag-wide" />
            <Chequers cols={4} rows={8} className="flatflag-tall" />
        </div>
    );
}
