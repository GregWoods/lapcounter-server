import { useEffect, useRef, useState } from 'react';

// A flat chequered flag filling whatever box it is put in, landscape card foot or portrait
// column. The squares are always whole and square: what doesn't divide is left in the black
// frame around them.
function layout(width, height, minFrame) {
    const w = width - 2 * minFrame;
    const h = height - 2 * minFrame;
    if (w <= 0 || h <= 0) return null;
    // 3 to 5 squares across the shorter side, whichever leaves the least over.
    const best = [3, 4, 5].map(n => {
        const size = Math.floor(Math.min(w, h) / n);
        const cols = Math.floor(w / size);
        const rows = Math.floor(h / size);
        return { size, cols, rows, over: w * h - cols * rows * size * size };
    }).filter(o => o.size > 0).sort((a, b) => a.over - b.over)[0];
    if (!best) return null;
    const { size, cols, rows } = best;
    return {
        width, height, size,
        x: Math.round((width - cols * size) / 2),
        y: Math.round((height - rows * size) / 2),
        squares: Array.from({ length: cols * rows }, (_, i) => ({ col: i % cols, row: Math.floor(i / cols) }))
            .filter(({ col, row }) => (col + row) % 2 === 0),
    };
}

export default function FlatFlag() {
    const ref = useRef(null);
    const [flag, setFlag] = useState(null);

    useEffect(() => {
        const box = ref.current;
        const measure = () => {
            // The card's rounded corners would clip the corner squares without a frame
            // at least this deep.
            const card = box.closest('.drivercard');
            const radius = card ? parseFloat(getComputedStyle(card).borderBottomRightRadius) || 0 : 0;
            setFlag(layout(box.clientWidth, box.clientHeight, Math.ceil(radius * 0.3) + 1));
        };
        const observer = new ResizeObserver(measure);
        observer.observe(box);
        return () => observer.disconnect();
    }, []);

    return (
        <div ref={ref} className="flatflag" role="img" aria-label="Finished">
            {flag && (
                <svg width={flag.width} height={flag.height} shapeRendering="crispEdges">
                    {flag.squares.map(({ col, row }) => (
                        <rect key={`${col}-${row}`} x={flag.x + col * flag.size} y={flag.y + row * flag.size}
                            width={flag.size} height={flag.size} fill="#fff" />
                    ))}
                </svg>
            )}
        </div>
    );
}
