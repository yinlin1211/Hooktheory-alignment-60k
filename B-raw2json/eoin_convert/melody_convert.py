"""Eoin 的 melody 转换流水线（从 hooktheory-scraper 复制），已修复转调边界 bug。
修复说明：map_inputs_to_key_context 原实现用 1-indexed raw beat 对比
0-indexed key 段（key_beats = int(key["beat"]) - 1），转调边界差 1 拍
导致用错调（例如 nLgaVQLbxYp beat=88 被分到 beat 89 开始的 A major）。
修复：event["beat"] - 1 与 key_change_beats 对比。
"""
import re
from typing import Any, Dict, Generator, Optional, Tuple
from eoin_convert.sheetsage_translate import TheorytabKey, TheorytabNote
def build_sd(note: str) -> Optional[str]:
    sharp_or_flat = get_sharp_or_flat(note)
    if sharp_or_flat is None:
        return None
    number = extract_sd_number(note)
    sd = sharp_or_flat + str(number)
    assert len(sd) <= 3, sd
    return sd
def extract_sd_number(note: str) -> int:
    sd = re.search(r"\d\d?", note)
    assert sd is not None, note
    return int(sd.group())
def get_sharp_or_flat(note: str) -> Optional[str]:
    notes = note.split("#")
    notes2 = note.split("b")
    if len(notes) > 1:
        return "#" * (len(notes) - 1)
    elif len(notes2) > 1:
        return "b" * (len(notes2) - 1)
    return ""
def get_cleaned_note(note: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    new_note = note
    required_fields = ["beat", "sd", "duration", "octave"]
    if not all(field in new_note for field in required_fields):
        return None
    if "isRest" not in new_note:
        new_note["isRest"] = False
    min_duration = None if new_note["isRest"] else 1e-8
    if min_duration is not None and new_note["duration"] < min_duration:
        return None
    sd = build_sd(new_note["sd"])
    if sd is None:
        return None
    new_note["sd"] = sd
    if new_note["isRest"]:
        return None
    if abs(note["octave"]) > 4:
        return None
    return new_note
def create_melody_note(note: Dict[str, Any], key: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    clean_note = get_cleaned_note(note)
    if clean_note is None:
        return None
    theory_tab_note = TheorytabNote(clean_note)
    tt_key = TheorytabKey(key)
    pitch_val, octave = theory_tab_note.as_note(tt_key)
    onset = note["beat"] - 1
    offset = onset + note["duration"]
    return {
        "onset": onset,
        "offset": offset,
        "octave": octave,
        "pitch_class": pitch_val,
    }
def map_inputs_to_key_context(
    inputs: list[Dict[str, Any]],
    key_change_beats: list[int],
    key_contexts: list[Dict[str, Any]],
) -> Generator[Tuple[Dict[str, Any], Dict[str, Any]], None, None]:
    if not key_change_beats:
        return
    key_idx = 0
    next_key_beat = key_change_beats[1] if len(key_change_beats) > 1 else float("inf")
    for event in inputs:
        if "beat" not in event:
            continue
        beat0 = float(event["beat"]) - 1.0
        while beat0 >= next_key_beat:
            key_idx += 1
            next_key_beat = (
                key_change_beats[key_idx + 1]
                if key_idx + 1 < len(key_change_beats)
                else float("inf")
            )
        yield event, key_contexts[key_idx]
def create_melody(
    notes: list[Dict[str, Any]],
    key_change_beats: list[int],
    keys: list[Dict[str, Any]],
) -> list[Dict[str, Any]]:
    assert len(keys) == len(key_change_beats)
    melody_notes = []
    for note_data, key in map_inputs_to_key_context(notes, key_change_beats, keys):
        note = create_melody_note(note_data, key)
        if note is not None:
            melody_notes.append(note)
    return melody_notes
