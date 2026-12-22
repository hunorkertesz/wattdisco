"""What the screens send to the routes."""


from pydantic import BaseModel


class MainSensors(BaseModel):
    power: str | None = None
    hr: str | None = None


class Smoothing(BaseModel):
    value: str


class SettingsIn(BaseModel):
    ftp: int | None = None  # left out: unchanged
    weight_kg: float | None = None
    auto_pause: bool | None = None
    sound: bool | None = None
    units: str | None = None
    setup_done: bool | None = None
    favourites: list[str] | None = None
    hr_method: str | None = None
    max_hr: int | None = None
    lthr: int | None = None
    ftp_source: str | None = None  # where a new FTP came from: "ramp", "20min", "best20"; else by hand
    ride_id: str | None = None  # the ride it came from


class NotesIn(BaseModel):
    rpe: int | None = None  # how hard it felt, 1 (very easy) to 10 (all out)
    note: str = ""


class StravaOptions(BaseModel):
    auto_upload: bool | None = None
    sport_type: str | None = None
    private: bool | None = None


class RideStartIn(BaseModel):
    workout_id: str | None = None
    mode: str | None = None
    smoothing: str | None = None
    power_source: str | None = None
    ease: bool = False  # ERG eases big target changes in instead of a step
    wait_for_pedal: bool = False  # the workout clock starts with the first pedal strokes
    difficulty: float | None = None  # a climb: share of the uphill gradient the trainer simulates


class RolesIn(BaseModel):
    roles: list[str]


class DemoIn(BaseModel):
    on: bool


class UpdateIn(BaseModel):
    on: bool


class AutoConnectIn(BaseModel):
    enabled: bool


class ReferenceIn(BaseModel):
    kind: str
    id: str


class WorkoutIn(BaseModel):
    name: str
    category: str | None = None
    phases: list[dict]
    test: str | None = None  # FTP test type, kept when a test is copied
    mode: str | None = None  # suggested mode


class WorkoutTextIn(BaseModel):
    text: str = ""  # a workout typed as text (core/workout_text.py)
    phases: list[dict] | None = None  # or phases to write out as text


class WorkoutFileIn(BaseModel):
    filename: str
    text: str  # the file's contents; workout files are small text or XML


class PlanIn(BaseModel):
    plan: str
    days: int | None = None  # days per week; None: as the plan is written
    minutes: int | None = None  # session length; None: as written
    weekdays: list[int] | None = None  # training days, 0 Monday to 6 Sunday; None: no dates
    event: str | None = None  # YYYY-MM-DD the plan should lead up to


class PlanOptionsIn(BaseModel):
    days: int | None = None
    minutes: int | None = None


class PlanDatesIn(BaseModel):
    weekdays: list[int] | None = None


class PlanAdjustIn(BaseModel):
    how: str  # easier, harder, keep, back


class OwnPlanIn(BaseModel):
    name: str
    about: str = ""
    weeks: list[dict]


class UploadIn(BaseModel):
    name: str
    description: str = ""
    sport_type: str = "VirtualRide"
    private: bool = True
    allow_sim: bool = False  # simulated rides need an explicit yes
