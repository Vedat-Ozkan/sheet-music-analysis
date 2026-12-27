import xml.etree.ElementTree as ET

RIGHT_HAND_VOICES = {"1", "2", "3", "4"}
LEFT_HAND_VOICES = {"5", "6", "7", "8"}


def put_each_voice_on_the_staff_of_its_hand(root: ET.Element) -> bool:
    moved = False
    for part in root.findall("part"):
        notes = [note for note in part.iter("note") if note.find("staff") is not None]
        if {note.findtext("staff") for note in notes} != {"1", "2"} or not LEFT_HAND_VOICES & {note.findtext("voice") for note in notes}:
            continue
        for note in notes:
            staff, voice = note.find("staff"), note.findtext("voice")
            own = "1" if voice in RIGHT_HAND_VOICES else "2" if voice in LEFT_HAND_VOICES else staff.text
            moved |= staff.text != own
            staff.text = own
    return moved
