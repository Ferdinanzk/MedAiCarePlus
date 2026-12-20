"""The people in view of a session's camera, when there are many (19 Dec 2026): whose faces a check matches, and whether
one of them alone is the patient.

Until then a frame with 4 or more faces was matched to nobody: at the presentation of 18 Dec the audience alone was
enough, and three searches ended "patient absent" with the patient in front of 小慈. Matching everyone on every check is
too slow (about 80 ms a face with ArcFace, two checks a second). So a check matches a few faces, and the session
remembers the places (boxes) where it matched the patient and where it looked at somebody else.
"""

from dataclasses import dataclass, field

from app.services.face_recognition_service import CROWD_MAX_FACES

ALWAYS_MATCHED = 3       # the biggest faces, whatever their size: what every check matched before
MATCHED_SEARCHING = 5    # a check while the patient's place is not known, or somebody was not looked at yet ...
MATCHED_FOLLOWING = 3    # ... and one that follows the patient among people it knows: no dearer than before
LOOKED_SECONDS = 6.0     # how long somebody looked at, and not the patient, counts as that at their place
DOUBLED_SECONDS = 3.0    # after two faces matched the patient, nobody is the patient for this long
ALONE_SECONDS = 5.0     # people who keep moving can't all be looked at: one face alone this long is the patient's

NEVER = float("-inf")


def _holds(box, place) -> bool:
    """Whether the middle of `place` lies inside `box` (both x, y, width, height)."""
    x, y = place[0] + place[2] / 2, place[1] + place[3] / 2
    return box[0] <= x <= box[0] + box[2] and box[1] <= y <= box[1] + box[3]


def near_faces(boxes, min_width: float) -> list[int]:
    """The indices of the faces that count, the biggest first: beyond the ALWAYS_MATCHED biggest, only those at least
    `min_width` wide. A smaller one (an audience further back) could not verify anybody."""
    order = sorted(range(len(boxes)), key=lambda i: boxes[i][2] * boxes[i][3], reverse=True)
    return order[:ALWAYS_MATCHED] + [i for i in order[ALWAYS_MATCHED:] if boxes[i][2] >= min_width]


@dataclass
class Room:
    """One camera session's memory of the people in view (boxes in pixels of its frames, times monotonic)."""
    patient: list = field(default_factory=list)   # where the patient's face last matched; two places: unclear which
    others: list = field(default_factory=list)    # [(place, when)] of the faces looked at that are not the patient's
    doubled_at: float = NEVER                     # when two faces last matched the patient at once
    alone_since: float | None = None              # since when every check matched one face, the patient's
    # What the last check found. doubled: two faces matched less than DOUBLED_SECONDS ago, so nobody is the patient.
    # settled: everybody else who counts was looked at, or one face matched alone for ALONE_SECONDS. all_matched:
    # every face in the frame was matched, also those too small to count: only then is the patient proven alone.
    doubled: bool = False
    settled: bool = True
    all_matched: bool = True

    def at_patients_place(self, box) -> bool:
        return any(_holds(box, place) for place in self.patient)

    def _looked_at(self, box) -> float:
        return max((at for place, at in self.others if _holds(box, place)), default=NEVER)

    def choose(self, boxes, min_width: float, everyone: bool = False) -> list[int]:
        """The faces to match on this check: at the patient's place first, then whoever was not looked at yet, then
        who was looked at longest ago; the biggest first among equals. `everyone` (the check that credits a dose):
        the small faces too, as many as can be matched at once."""
        near = near_faces(boxes, 0.0 if everyone else min_width)
        at_place = [i for i in near if self.at_patients_place(boxes[i])]
        others = sorted((i for i in near if i not in at_place), key=lambda i: self._looked_at(boxes[i]))   # stable
        following = at_place and not any(self._looked_at(boxes[i]) == NEVER for i in others)
        limit = CROWD_MAX_FACES if everyone else MATCHED_FOLLOWING if following else MATCHED_SEARCHING
        return (at_place + others)[:limit]

    def note(self, boxes, matched, targets, min_width: float, now: float) -> None:
        """What a check found: `boxes` of every face in the frame, `matched` of those it compared, `targets` of those
        within the patient's limit."""
        places = list(targets)
        if any(not _holds(box, other) for box in places for other in places):   # not one face found twice
            self.doubled_at = now
        self.doubled = now - self.doubled_at < DOUBLED_SECONDS
        self.alone_since = (self.alone_since or now) if places and not self.doubled else None
        if self.doubled:   # go on looking at both, also while one of the two turns away
            places += [box for box in boxes if box not in places and self.at_patients_place(box)]
        self.patient = places or self.patient
        near = [boxes[i] for i in near_faces(boxes, min_width)]
        # Each face takes over the place it holds, so people may sway; who left, or moved further, is forgotten.
        looked = [(box, now if box in matched else self._looked_at(box)) for box in near if box not in targets]
        self.others = [(box, at) for box, at in looked if now - at < LOOKED_SECONDS]
        self.all_matched = len(matched) >= len(boxes)
        self.settled = (all(self.at_patients_place(box) or now - at < LOOKED_SECONDS for box, at in looked)
                        or now - (self.alone_since or now) >= ALONE_SECONDS)
