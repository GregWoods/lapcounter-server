export default function ViewToggle({ wideView, onToggle }) {
    return (
        <button className="view-toggle" onClick={onToggle} title={wideView ? 'Split view' : 'Wide view'}>
            {wideView ? (
                <svg width="20" height="16" viewBox="0 0 20 16" fill="currentColor">
                    <rect x="0" y="0" width="8" height="16" rx="1"/>
                    <rect x="12" y="0" width="8" height="16" rx="1"/>
                </svg>
            ) : (
                <svg width="20" height="16" viewBox="0 0 20 16" fill="currentColor">
                    <rect x="0" y="0" width="20" height="16" rx="1"/>
                </svg>
            )}
        </button>
    );
}
