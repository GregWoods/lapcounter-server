import re
import pytest
from cars import delete_blockers, is_uploaded_photo, photo_filename, sniff_photo_type


def test_photo_type_comes_from_the_bytes_not_the_browser():
    assert sniff_photo_type(b'\xff\xd8\xff\xe0' + b'\0' * 20) == 'image/jpeg'
    assert sniff_photo_type(b'\x89PNG\r\n\x1a\n' + b'\0' * 20) == 'image/png'
    assert sniff_photo_type(b'RIFF\0\0\0\0WEBPVP8 ') == 'image/webp'
    assert sniff_photo_type(b'<html><script>') is None
    assert sniff_photo_type(b'') is None


def test_photo_filename_is_new_each_time_and_keeps_the_type():
    a = photo_filename(7, 'image/jpeg')
    b = photo_filename(7, 'image/jpeg')
    assert re.fullmatch(r'car-7-[0-9a-f]{8}\.jpg', a)
    assert a != b, "a new name per upload, so a cached old photo can't linger"
    assert photo_filename(7, 'image/png').endswith('.png')
    assert photo_filename(7, 'image/webp; charset=binary').endswith('.webp')


@pytest.mark.parametrize('content_type', ['image/gif', 'text/html', '', None, 'application/octet-stream'])
def test_photo_filename_refuses_other_types(content_type):
    with pytest.raises(ValueError):
        photo_filename(1, content_type)


def test_only_uploaded_photos_are_ever_deleted():
    assert is_uploaded_photo('car-3-abcd1234.jpg')
    assert not is_uploaded_photo('GT_Porsche_Green.jpg'), "built-in pictures are shared, never deleted"
    assert not is_uploaded_photo(None)
    assert not is_uploaded_photo('')
    assert not is_uploaded_photo('../car-3-abcd1234.jpg'), "nothing outside the media folder"
    assert not is_uploaded_photo('sub/car-3-abcd1234.jpg')


def test_a_car_nothing_refers_to_can_be_deleted():
    assert delete_blockers(0, 0, 0) == []


def test_a_car_that_raced_or_is_on_a_lane_cannot_be_deleted():
    assert delete_blockers(1, 0, 0) == ['it is in 1 race']
    assert delete_blockers(3, 2, 1) == [
        'it is in 3 races',
        'it is on a lane in 2 sessions',
        'it is in the car list of 1 meeting',
    ]
