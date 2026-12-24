// The chequered flag of a finished driver: 5 by 4 squares of 8 units in a black frame,
// all in one drawing so that they scale as one and stay square at any size.
const SQUARES = [...Array(20).keys()]
    .map(i => ({ col: i % 5, row: Math.floor(i / 5) }))
    .filter(({ col, row }) => (col + row) % 2 === 0);

const FRAME = 3;

export default function Flag() {
    return (
        <svg className="flag" viewBox={`0 0 ${40 + 2 * FRAME} ${32 + 2 * FRAME}`} shapeRendering="crispEdges" role="img" aria-label="Finished">
            <rect width={40 + 2 * FRAME} height={32 + 2 * FRAME} />
            {SQUARES.map(({ col, row }) => (
                <rect key={`${col}-${row}`} x={FRAME + col * 8} y={FRAME + row * 8} width="8" height="8" fill="#fff" />
            ))}
        </svg>
    );
}
