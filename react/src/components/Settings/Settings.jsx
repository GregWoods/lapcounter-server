import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowLeft } from 'lucide-react';
import { API_URL } from '../../endpoints.js';
import '../Admin/Admin.css';
import TrackHardware from './TrackHardware.jsx';

// Installation-wide settings: stored once, not per meeting.
export default function Settings() {
    const [form, setForm] = useState(null);
    const [status, setStatus] = useState('');

    useEffect(() => {
        fetch(`${API_URL}/settings`)
            .then(r => r.json())
            .then(setForm)
            .catch(() => setStatus('Could not load settings'));
    }, []);

    const set = (key) => (e) => setForm({ ...form, [key]: e.target.value });

    // Wi-Fi and the meeting link are saved separately, so a problem with one can't lose the other.
    // The powerbase isn't sent: Track hardware saves it, and this page's copy may be stale.
    const save = async (e) => {
        e.preventDefault();
        setStatus('Saving…');
        const { wifi_ssid, wifi_security, wifi_password } = form;
        let url = form.public_base_url.trim();
        if (url && !/^https?:\/\//i.test(url)) {
            // No scheme typed: if it's the address this page is on, match it (so HTTPS stays HTTPS).
            const samePage = url.split('/')[0].toLowerCase() === window.location.host;
            url = `${samePage ? window.location.protocol : 'http:'}//${url}`;
        }
        const parts = [
            ['WiFi', { wifi_ssid, wifi_security, wifi_password }],
            ['Meeting link', { public_base_url: url }],
        ];
        const failures = [];
        for (const [name, changes] of parts) {
            try {
                const res = await fetch(`${API_URL}/settings`, {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(changes),
                });
                const body = await res.json().catch(() => ({}));
                if (res.ok) {
                    // Take back only what was just saved, so a rejected value stays in its box.
                    setForm(f => ({ ...f, ...Object.fromEntries(Object.keys(changes).map(k => [k, body[k]])) }));
                } else {
                    failures.push(`${name} not saved: ${body.detail || 'Save failed'}`);
                }
            } catch {
                failures.push(`${name} not saved: could not reach the server`);
            }
        }
        setStatus(failures.length ? failures.join('. ') : 'Saved');
    };

    return (
        <div className="admin-page">
            <div className="admin-header">
                <h1 className="admin-title">Settings</h1>
                <Link to="/meetings" className="admin-btn-ghost admin-btn-sm" style={{ textDecoration: 'none' }}><ArrowLeft size={16} /> All Meetings</Link>
            </div>
            {form && (
                <div className="admin-card">
                    <form className="admin-form" onSubmit={save}>
                        <h2 className="admin-card-title">WiFi (Welcome page QR code)</h2>
                        <div className="admin-form-row">
                            <label>Network name (SSID)</label>
                            <input value={form.wifi_ssid} onChange={set('wifi_ssid')} />
                        </div>
                        <div className="admin-form-row">
                            <label>Security</label>
                            <select value={form.wifi_security} onChange={set('wifi_security')}>
                                <option value="WPA">WPA / WPA2 / WPA3</option>
                                <option value="WEP">WEP</option>
                                <option value="nopass">Open (no password)</option>
                            </select>
                        </div>
                        {form.wifi_security !== 'nopass' && (
                            <div className="admin-form-row">
                                <label>Password</label>
                                <input value={form.wifi_password} onChange={set('wifi_password')} />
                            </div>
                        )}
                        <p className="admin-form-hint">Leave the network name blank to hide the WiFi QR code. The password is shown to anyone who opens the Welcome page.</p>
                        <h2 className="admin-card-title">Meeting link</h2>
                        <div className="admin-form-row">
                            <label>Public base URL (optional)</label>
                            <input
                                value={form.public_base_url}
                                onChange={set('public_base_url')}
                                placeholder={form.detected_base_url || 'http://192.168.8.3:8088'}
                            />
                        </div>
                        <p className="admin-form-hint">Used for the meeting QR code. Left blank, it uses the Pi&apos;s HTTPS name if it has one, else the address the page was loaded from.</p>
                        <div className="admin-form-actions">
                            <span className="admin-form-hint" role="status" style={status.includes('not saved') ? { color: '#ff6b6b', fontWeight: 700 } : undefined}>{status}</span>
                            <button type="submit" className="admin-btn-primary">Save</button>
                        </div>
                    </form>
                </div>
            )}
            <TrackHardware />
        </div>
    );
}
