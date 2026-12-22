"""What the app says about each built-in workout."""

import re

from wattdisco.core.workout_notes import NOTES
from wattdisco.core.workouts import BUILTIN, builtin_spec, describe


def test_every_built_in_workout_is_explained():
    assert set(NOTES) == set(BUILTIN)
    for workout_id, note in NOTES.items():
        assert list(note) == ["trains", "feel", "how", "easier"], workout_id
        for text in note.values():
            assert 5 < len(text) <= 200 and text[0].isupper() and text.endswith("."), (workout_id, text)


def test_a_fitted_workout_keeps_its_explanation_and_the_text_makes_no_medical_claim():
    assert builtin_spec("sweet-spot-4x8--45m")["about"] == NOTES["sweet-spot-4x8"]
    assert describe(BUILTIN["vo2-4x4"], 250) == describe({k: v for k, v in BUILTIN["vo2-4x4"].items() if k != "about"}, 250)
    assert not re.search(r"\b(cure|heal|treat|prevent|diagnos|disease)", str(NOTES), re.I)
