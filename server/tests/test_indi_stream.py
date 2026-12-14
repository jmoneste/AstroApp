from xml.etree import ElementTree as ET

from astroapp.indi_stream import Frames


def test_invalid_message_does_not_discard_following_motion_update():
    invalid = b'<message device="LX200 OnStep" message="RA & DEC"/>'
    motion = (b'<setSwitchVector device="LX200 OnStep" name="TELESCOPE_MOTION_NS">'
              b'<oneSwitch name="MOTION_NORTH">Off</oneSwitch></setSwitchVector>')
    messages = Frames()
    frames = []
    wire = b'\n' + invalid + b'\r\n' + motion
    for offset in range(0, len(wire), 7):
        frames.extend(messages.feed(wire[offset:offset+7]))
    assert frames == [invalid, motion]
    assert ET.fromstring(frames[1])[0].text == "Off"


def test_large_blob_with_fragmented_end_tag():
    blob = b'<setBLOBVector device="camera"><oneBLOB>' + b'A' * 200000 + b'</oneBLOB></setBLOBVector>'
    messages = Frames()
    frames = []
    for offset in range(0, len(blob), 65536):
        frames.extend(messages.feed(blob[offset:offset+65536]))
    assert frames == [blob]


def test_rig_accepts_onstep_with_power_box():
    from astroapp.profiles import ConnectRig

    rig = ConnectRig(slots={"mount": 3, "power": 14}, discover_all=True)
    assert rig.slots == {"mount": 3, "power": 14}
