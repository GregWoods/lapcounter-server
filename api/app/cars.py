"""The car catalogue behind the Cars page (#147): photo file handling and the rules for
deleting a car. Kept free of FastAPI and the database so the rules can be unit-tested;
main.py has the routes.

Cars are the operator's own, so none ship with the app: a fresh install has none until
they are added here (the demo data in database/sampledata.sql is only for dev).
"""
import os
import secrets

# Accepted photo types and the extension each is saved with. The Cars page resizes a photo
# to a JPEG in the browser before sending it, so in practice this is image/jpeg.
PHOTO_TYPES = {
    'image/jpeg': 'jpg',
    'image/png': 'png',
    'image/webp': 'webp',
}

# A phone photo resized by the Cars page is a few hundred KB; this only stops a mistake.
MAX_PHOTO_BYTES = 10 * 1024 * 1024

# Every uploaded photo's filename starts with this. The pictures that ship with the app
# (GT_Porsche_Green.jpg, ...) don't, which is how a replaced upload can be deleted without
# ever touching a built-in picture that other cars may share.
UPLOAD_PREFIX = 'car-'


def sniff_photo_type(data: bytes):
    """The image type ``data`` really is, from its first bytes, or None. The browser's
    stated content type is never trusted: whatever is saved is served as an image."""
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    return None


def photo_filename(car_id: int, content_type: str) -> str:
    """A new, unguessable filename for a car's photo, e.g. car-7-3f9a1c2b.jpg.

    New on every upload, never the old name, so a browser holding the previous photo in
    its cache can't keep showing it. Raises ValueError for a type we don't accept.
    """
    ext = PHOTO_TYPES.get((content_type or '').split(';')[0].strip().lower())
    if ext is None:
        raise ValueError("That isn't a photo we can use: send a JPEG, PNG or WebP")
    return f"{UPLOAD_PREFIX}{car_id}-{secrets.token_hex(4)}.{ext}"


def is_uploaded_photo(picture) -> bool:
    """True for a photo uploaded through the Cars page, which is safe to delete when it is
    replaced; False for a built-in picture or none."""
    return bool(picture) and os.path.basename(picture) == picture and picture.startswith(UPLOAD_PREFIX)


def delete_blockers(races: int, session_lanes: int, meeting_lanes: int) -> list:
    """Why a car can't be deleted: anything that still refers to it. Empty = deletable.

    A car in a race (run or queued) stays for the record, so it is retired instead; a car
    still on a lane must be taken off it first.
    """
    reasons = []
    if races:
        reasons.append(f"it is in {races} race{'s' if races != 1 else ''}")
    if session_lanes:
        reasons.append(f"it is on a lane in {session_lanes} session{'s' if session_lanes != 1 else ''}")
    if meeting_lanes:
        reasons.append(f"it is in the car list of {meeting_lanes} meeting{'s' if meeting_lanes != 1 else ''}")
    return reasons
