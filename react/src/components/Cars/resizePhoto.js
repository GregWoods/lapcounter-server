// Shrink a photo in the browser before uploading it, so a phone's 4-12 MB picture goes to
// the Pi as a few hundred KB JPEG. Nothing on the Pi has to resize images, and the race
// screens (which show dozens of cars) never load a full-size photo.
const MAX_EDGE = 1200;
const QUALITY = 0.85;

export async function resizePhoto(file) {
    const bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' });
    try {
        const scale = Math.min(1, MAX_EDGE / Math.max(bitmap.width, bitmap.height));
        const canvas = document.createElement('canvas');
        canvas.width = Math.round(bitmap.width * scale);
        canvas.height = Math.round(bitmap.height * scale);
        canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', QUALITY));
        if (!blob) throw new Error('Could not read that photo');
        return blob;
    } finally {
        bitmap.close();
    }
}
