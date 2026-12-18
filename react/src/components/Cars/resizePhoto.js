// Shrink a photo in the browser before uploading it, so a phone's 4-12 MB picture goes to
// the Pi as a few hundred KB JPEG. Nothing on the Pi has to resize images, and the race
// screens (which show dozens of cars) never load a full-size photo.
const MAX_EDGE = 1200;
const QUALITY = 0.85;
const UNREADABLE = "Couldn't read that photo. Try a JPEG or PNG (on an iPhone, set Camera > Formats to Most Compatible).";

// createImageBitmap where it exists (and applies the photo's rotation); an <img> otherwise,
// for older Safari. Current browsers rotate an <img> by its EXIF too.
async function decode(file) {
    if (typeof createImageBitmap === 'function') {
        try {
            return await createImageBitmap(file, { imageOrientation: 'from-image' });
        } catch { /* fall back to <img> */ }
    }
    const url = URL.createObjectURL(file);
    try {
        const img = new Image();
        img.src = url;
        await img.decode();
        return img;
    } finally {
        URL.revokeObjectURL(url);
    }
}

export async function resizePhoto(file) {
    let image;
    try {
        image = await decode(file);
    } catch {
        throw new Error(UNREADABLE);
    }
    try {
        const width = image.width || image.naturalWidth;
        const height = image.height || image.naturalHeight;
        const scale = Math.min(1, MAX_EDGE / Math.max(width, height));
        const canvas = document.createElement('canvas');
        canvas.width = Math.round(width * scale);
        canvas.height = Math.round(height * scale);
        canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
        const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', QUALITY));
        if (!blob) throw new Error(UNREADABLE);
        return blob;
    } finally {
        image.close?.();
    }
}
