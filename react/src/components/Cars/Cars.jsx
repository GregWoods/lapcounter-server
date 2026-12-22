import { useRef, useState } from 'react';
import { useLoaderData, Link } from 'react-router-dom';
import { House, LogOut, Camera } from 'lucide-react';
import { useAdminAuth } from '../../contexts/adminAuth';
import { carImageUrl, onCarImgError } from '../CarPicker/carImages.js';
import { resizePhoto } from './resizePhoto.js';
import '../Admin/Admin.css';
import './Cars.css';
import { API_URL } from '../../endpoints.js';

// The car catalogue (#147). Cars are the operator's own, so a fresh install has none: they
// are added here, with a photo, and then put on lanes per session (tap the car in RaceControl's lineup).

const EMPTY_CAR = {
    name: '', car_model_id: null, tyre_id: null, magnet: false, weight_added: 0,
    modifications_notes: '', chip_hardware_id: null, chip_firmware_id: null,
};

async function errorText(res, fallback) {
    const body = await res.json().catch(() => ({}));
    return typeof body.detail === 'string' ? body.detail : fallback;
}

function IdSelect({ value, options, onChange, placeholder = 'Not set' }) {
    return (
        <select value={value ?? ''} onChange={e => onChange(e.target.value ? Number(e.target.value) : null)}>
            <option value="">{placeholder}</option>
            {options.map(o => <option key={o.id} value={o.id}>{o.name}</option>)}
        </select>
    );
}

function CarForm({ initial, options, onSave, onCancel }) {
    const [form, setForm] = useState({ ...EMPTY_CAR, ...initial });
    const [saving, setSaving] = useState(false);
    const [error, setError] = useState(null);
    const set = (field, value) => setForm(f => ({ ...f, [field]: value }));

    const models = options.models.map(m => ({
        id: m.id, name: [m.make, m.name].filter(Boolean).join(' ') + (m.category ? ` (${m.category})` : ''),
    }));

    const handleSubmit = async (e) => {
        e.preventDefault();
        setSaving(true);
        setError(null);
        try {
            await onSave({
                name: form.name, car_model_id: form.car_model_id, tyre_id: form.tyre_id,
                magnet: form.magnet, weight_added: Number(form.weight_added) || 0,
                modifications_notes: form.modifications_notes || null,
                chip_hardware_id: form.chip_hardware_id, chip_firmware_id: form.chip_firmware_id,
            });
        } catch (err) {
            setError(err.message);
            setSaving(false);
        }
    };

    return (
        <form className="admin-form" onSubmit={handleSubmit}>
            <div className="admin-form-row">
                <label>Name</label>
                <input value={form.name} onChange={e => set('name', e.target.value)} placeholder="Green Porsche" required />
            </div>
            <div className="admin-form-row">
                <label>Model</label>
                <IdSelect value={form.car_model_id} options={models} onChange={v => set('car_model_id', v)} />
            </div>
            <div className="admin-form-row">
                <label>Tyres</label>
                <IdSelect value={form.tyre_id} options={options.tyres} onChange={v => set('tyre_id', v)} />
            </div>
            <div className="admin-form-row">
                <label>Chip</label>
                <IdSelect value={form.chip_hardware_id} options={options.chip_hardwares} onChange={v => set('chip_hardware_id', v)} />
            </div>
            <div className="admin-form-row">
                <label>Chip firmware</label>
                <IdSelect value={form.chip_firmware_id} options={options.chip_firmwares} onChange={v => set('chip_firmware_id', v)} />
            </div>
            <div className="admin-form-row">
                <label>Magnet</label>
                <input type="checkbox" checked={!!form.magnet} onChange={e => set('magnet', e.target.checked)} />
            </div>
            <div className="admin-form-row">
                <label>Weight added (g)</label>
                <input type="number" min="0" step="0.1" className="admin-input-narrow"
                    value={form.weight_added ?? 0} onChange={e => set('weight_added', e.target.value)} />
            </div>
            <div className="admin-form-row">
                <label>Notes</label>
                <input value={form.modifications_notes || ''} onChange={e => set('modifications_notes', e.target.value)}
                    placeholder="Modifications, quirks…" />
            </div>
            {error && <p className="admin-error">{error}</p>}
            <div className="admin-form-actions">
                <button type="submit" className="admin-btn-primary" disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>
                <button type="button" className="admin-btn-ghost" onClick={onCancel}>Cancel</button>
            </div>
        </form>
    );
}

// The car's photo, which is also the button to replace it.
function CarPhoto({ car, onUploaded }) {
    const input = useRef(null);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState(null);

    const handleFile = async (e) => {
        const file = e.target.files?.[0];
        e.target.value = '';
        if (!file) return;
        setBusy(true);
        setError(null);
        try {
            const body = new FormData();
            body.append('photo', await resizePhoto(file), 'photo.jpg');
            const res = await fetch(`${API_URL}/cars/${car.id}/photo`, { method: 'PUT', body });
            if (!res.ok) throw new Error(await errorText(res, 'Upload failed'));
            onUploaded(await res.json());
        } catch (err) {
            setError(err.message);
        } finally {
            setBusy(false);
        }
    };

    return (
        <div className="cars-photo">
            <button type="button" className="cars-photo-button" onClick={() => input.current?.click()}
                disabled={busy} title={car.has_photo ? 'Change photo' : 'Add a photo'}>
                <img src={carImageUrl(car.picture)} alt={car.name} onError={onCarImgError} />
                <span className="cars-photo-overlay">
                    <Camera size={18} /> {busy ? 'Uploading…' : car.has_photo ? 'Change' : 'Add photo'}
                </span>
            </button>
            <input ref={input} type="file" accept="image/*" hidden onChange={handleFile} />
            {error && <p className="admin-error cars-photo-error">{error}</p>}
        </div>
    );
}

const Cars = () => {
    const { logout } = useAdminAuth();
    const loaded = useLoaderData();
    const [cars, setCars] = useState(loaded.cars);
    const options = loaded.options;
    const [newOpen, setNewOpen] = useState(false);
    const [editingId, setEditingId] = useState(null);
    const [confirmDeleteId, setConfirmDeleteId] = useState(null);
    const [error, setError] = useState(null);

    const reload = async () => {
        try {
            const res = await fetch(`${API_URL}/cars`);
            if (res.ok) setCars(await res.json());
        } catch {
            setError("Couldn't reach the server to refresh the list.");
        }
    };
    const replace = (car) => setCars(cs => cs.map(c => c.id === car.id ? car : c));

    const handleCreate = async (form) => {
        const res = await fetch(`${API_URL}/cars`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(form),
        });
        if (!res.ok) throw new Error(await errorText(res, 'Failed to create car'));
        await reload();
        setNewOpen(false);
    };

    const patch = async (id, fields) => {
        const res = await fetch(`${API_URL}/cars/${id}`, {
            method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(fields),
        });
        if (!res.ok) throw new Error(await errorText(res, 'Failed to save car'));
        replace(await res.json());
    };

    const handleUpdate = async (id, form) => {
        await patch(id, form);
        setEditingId(null);
    };

    const setRetired = async (car, retired) => {
        setError(null);
        try { await patch(car.id, { retired }); } catch (err) { setError(err.message); }
    };

    const handleDelete = async (id) => {
        setError(null);
        setConfirmDeleteId(null);
        try {
            const res = await fetch(`${API_URL}/cars/${id}`, { method: 'DELETE' });
            if (!res.ok) { setError(await errorText(res, 'Failed to delete car')); return; }
        } catch {
            setError("Couldn't reach the server: the car wasn't deleted.");
            return;
        }
        await reload();
    };

    const modelName = (id) => {
        const m = options.models.find(x => x.id === id);
        return m ? [m.make, m.name].filter(Boolean).join(' ') : null;
    };

    const active = cars.filter(c => !c.retired);
    const retired = cars.filter(c => c.retired);

    const renderCar = (car) => (
        <div key={car.id} className={`admin-card cars-card${car.retired ? ' cars-card--retired' : ''}`}>
            {editingId === car.id ? (
                <>
                    <h2 className="admin-card-title">Edit Car</h2>
                    <CarForm initial={car} options={options}
                        onSave={(form) => handleUpdate(car.id, form)} onCancel={() => setEditingId(null)} />
                </>
            ) : (
                <div className="cars-row">
                    <CarPhoto car={car} onUploaded={replace} />
                    <div className="cars-info">
                        <span className="admin-meeting-name">
                            {car.name}
                            {car.retired && <span className="admin-session-state--finished admin-active-badge">Retired</span>}
                        </span>
                        <span className="admin-meeting-meta">
                            {[modelName(car.car_model_id), car.magnet ? 'Magnet' : null,
                              car.weight_added ? `+${car.weight_added} g` : null].filter(Boolean).join(' · ') || ' '}
                        </span>
                        {car.modifications_notes && <span className="admin-meeting-meta">{car.modifications_notes}</span>}
                    </div>
                    <div className="cars-actions">
                        {confirmDeleteId === car.id ? (
                            <>
                                <span className="cars-confirm">Delete?</span>
                                <button className="admin-btn-primary admin-btn-sm" onClick={() => handleDelete(car.id)}>Yes</button>
                                <button className="admin-btn-ghost admin-btn-sm" onClick={() => setConfirmDeleteId(null)}>No</button>
                            </>
                        ) : (
                            <>
                                <button className="admin-btn-ghost admin-btn-sm"
                                    onClick={() => { setEditingId(car.id); setNewOpen(false); setConfirmDeleteId(null); }}>Edit</button>
                                <button className="admin-btn-ghost admin-btn-sm" onClick={() => setRetired(car, !car.retired)}
                                    title={car.retired ? 'Offer this car in the car pickers again' : 'Keep it for the record, but stop offering it'}>
                                    {car.retired ? 'Un-retire' : 'Retire'}
                                </button>
                                {/* A car that has raced, or is on a lane, is kept: retire it instead. */}
                                {car.delete_blockers.length === 0 && (
                                    <button className="admin-btn-ghost admin-btn-sm" onClick={() => setConfirmDeleteId(car.id)}>Delete</button>
                                )}
                            </>
                        )}
                    </div>
                </div>
            )}
        </div>
    );

    return (
        <div className="admin-page">
            <div className="admin-header">
                <div className="admin-header-left">
                    <Link to="/meetings" className="home-icon-link"><House /></Link>
                    <h1 className="admin-title">Cars</h1>
                </div>
                <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
                    <button className="admin-btn-ghost admin-btn-sm" onClick={logout} title="Lock admin">
                        <LogOut size={16} />
                    </button>
                    <button className={newOpen ? 'admin-btn-ghost' : 'admin-btn-primary'}
                        onClick={() => { setNewOpen(v => !v); setEditingId(null); }}>
                        {newOpen ? 'Cancel' : '+ New Car'}
                    </button>
                </div>
            </div>

            {error && <p className="admin-error">{error}</p>}

            {newOpen && (
                <div className="admin-card">
                    <h2 className="admin-card-title">New Car</h2>
                    <CarForm options={options} onSave={handleCreate} onCancel={() => setNewOpen(false)} />
                    <p className="admin-form-hint">Add its photo once it&rsquo;s saved.</p>
                </div>
            )}

            {cars.length === 0 && !newOpen && (
                <p className="admin-empty">No cars yet. Add your cars here, then put them on lanes by tapping a car in Race Control&apos;s lineup.</p>
            )}

            {active.map(renderCar)}
            {retired.length > 0 && <h2 className="admin-sessions-title cars-retired-title">Retired</h2>}
            {retired.map(renderCar)}
        </div>
    );
};

export default Cars;
