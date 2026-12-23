import { useRef, useState, useLayoutEffect, useEffect } from 'react';

// The Results table layout: in landscape the rows flow into a second table beside the
// first, the two scrolling sideways together; wideView is one full-width table instead.
// renderTable(rows, scrollRef, startIndex) draws one of them.
export default function SplitColumns({ rows, wideView, renderTable }) {
    const colRef = useRef(null);
    const col1Ref = useRef(null);
    const col2Ref = useRef(null);
    const [splitAt, setSplitAt] = useState(rows.length);

    useLayoutEffect(() => {
        if (wideView) return;
        const measure = () => {
            const col = colRef.current;
            if (!col || !rows.length) return;
            // In portrait the columns are stacked and as tall as their rows, so there is
            // nothing to overflow: splitting there resizes the box, which re-measures, forever.
            if (window.matchMedia('(orientation: portrait)').matches) {
                setSplitAt(rows.length);
                return;
            }
            const thead = col.querySelector('thead');
            const firstRow = col.querySelector('tbody tr');
            if (!thead || !firstRow) return;
            const rowsPerCol = Math.floor(
                (col.clientHeight - thead.offsetHeight) / firstRow.offsetHeight
            );
            setSplitAt(Math.max(1, Math.min(rowsPerCol, rows.length)));
        };

        measure();
        const ro = new ResizeObserver(measure);
        if (colRef.current) ro.observe(colRef.current);
        return () => ro.disconnect();
    }, [rows.length, wideView]);

    useEffect(() => {
        if (wideView) return;
        const c1 = col1Ref.current;
        const c2 = col2Ref.current;
        if (!c1 || !c2) return;

        const syncing = { current: false };
        const onScroll1 = () => {
            if (syncing.current) return;
            syncing.current = true;
            c2.scrollLeft = c1.scrollLeft;
            requestAnimationFrame(() => { syncing.current = false; });
        };
        const onScroll2 = () => {
            if (syncing.current) return;
            syncing.current = true;
            c1.scrollLeft = c2.scrollLeft;
            requestAnimationFrame(() => { syncing.current = false; });
        };

        c1.addEventListener('scroll', onScroll1);
        c2.addEventListener('scroll', onScroll2);
        return () => {
            c1.removeEventListener('scroll', onScroll1);
            c2.removeEventListener('scroll', onScroll2);
        };
    }, [wideView]);

    // The frozen columns' `left` offsets must equal the widths of the columns before
    // them, or the sticky cells sit further right than their natural spot and cover the
    // next column. Widths depend on the root font size (which scales with viewport
    // width), so measure them rather than hardcoding pixels in the CSS.
    useLayoutEffect(() => {
        const syncStickyOffsets = () => {
            document.querySelectorAll('.results-table').forEach(table => {
                const headers = [...table.querySelectorAll('thead th')];
                const bodyRows = [...table.querySelectorAll('tbody tr')];
                let offset = 0;
                for (let i = 0; i < headers.length; i++) {
                    if (!headers[i].matches('.posn-col, .driver-col, .total-col, .avg-col, .raced-col')) break;
                    const left = `${offset}px`;
                    headers[i].style.left = left;
                    bodyRows.forEach(row => { if (row.children[i]) row.children[i].style.left = left; });
                    offset += headers[i].getBoundingClientRect().width;
                }
            });
        };
        syncStickyOffsets();
        window.addEventListener('resize', syncStickyOffsets);
        return () => window.removeEventListener('resize', syncStickyOffsets);
    });

    if (wideView) {
        return (
            <div className="results-columns results-columns--wide">
                {renderTable(rows, col1Ref, 0)}
            </div>
        );
    }
    const col2 = rows.slice(splitAt);
    return (
        <div className={`results-columns${col2.length === 0 ? ' results-columns--single' : ''}`} ref={colRef}>
            {renderTable(rows.slice(0, splitAt), col1Ref, 0)}
            {renderTable(col2, col2Ref, splitAt)}
        </div>
    );
}
