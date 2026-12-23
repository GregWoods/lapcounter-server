// A flat chequered flag filling the foot of a finished driver's card: 7 by 4 squares in
// landscape, 4 by 7 in the tall portrait column (CSS picks). No frame: it runs to the
// edges and the card's rounded corners crop it. Stretched to the box, which is close to
// 7:4 in both, so the squares come out square without any being cut off.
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
            <Chequers cols={7} rows={4} className="flatflag-wide" />
            <Chequers cols={4} rows={7} className="flatflag-tall" />
        </div>
    );
}
