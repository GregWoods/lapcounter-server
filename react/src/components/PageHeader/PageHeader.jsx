import './PageHeader.css';
import { Link } from 'react-router-dom';
import { House } from 'lucide-react';
import { useGuestBase } from '../utils/meetingPaths';

// Compact page header: home icon + title, for /currentrace.
function PageHeader({ title }) {
    const base = useGuestBase();
    return (
        <div className="page-header">
            <Link to={base || '/'} className="page-header-home" aria-label="Home"><House /></Link>
            <h1>{title}</h1>
        </div>
    );
}

export default PageHeader;
