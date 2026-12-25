from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, field_validator, model_validator

from .config import STATES

Degree = Literal["B.Sc.", "B.Eng.", "B.A.", "LL.B.", "M.Sc.", "M.Eng.", "M.A.", "Staatsexamen", "Diplom", "Zertifikat"]
LecturerRole = Literal["responsible", "lecturer", "examiner", "second_examiner", "tutor"]
TopicKind = Literal["module_handbook", "lecture_material", "exercise_sheet", "practice_exam", "past_exam", "memory_protocol",
                    "exam_info", "student_material", "indirect", "other_institution", "prerequisite", "insufficient", "excluded"]
# "local:<sha>" steht für eigene Dateien des Nutzers (./research doc import), sonst immer eine Webadresse.
Source = HttpUrl | Annotated[str, StringConstraints(pattern=r"^local:[0-9a-f]{16}$")]
Text300 = Field(min_length=3, max_length=300, description="Wörtlicher kurzer Auszug aus der Quelle")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Evidence(Strict):
    fields: list[str] = Field(min_length=1, description="Felder, die dieses Zitat belegt")
    source: Source
    page: int | None = Field(None, ge=1, description="Physische PDF-Seite ab 1")
    quote: str = Text300


class Record(Strict):
    evidence: list[Evidence] = Field(min_length=1)
    notes: str | None = None

    @model_validator(mode="after")
    def _fields_exist(self):
        for e in self.evidence:
            for f in e.fields:
                if f not in type(self).model_fields or f in ("evidence", "type"):
                    raise ValueError(f"evidence.fields: unbekanntes Feld '{f}'")
                if getattr(self, f) in (None, [], ""):
                    raise ValueError(f"evidence.fields: '{f}' ist belegt, hat aber keinen Wert")
        return self


class University(Record):
    type: Literal["university"]
    short_name: str | None = None
    aliases: list[str] | None = None
    kind: Literal["universitaet", "technische_universitaet", "haw", "technische_hochschule", "duale_hochschule",
                  "fernhochschule", "paedagogische_hochschule", "kunsthochschule", "sonstige"] | None = None
    sponsorship: Literal["staatlich", "privat", "kirchlich"] | None = None
    state: str | None = None
    city: str | None = None
    locations: list[str] | None = None
    domain: str | None = None
    website: str | None = None
    faculties: list[str] | None = None

    @field_validator("state")
    @classmethod
    def _state(cls, v):
        if v is not None and v not in STATES:
            raise ValueError(f"Bundesland muss eines sein von: {', '.join(STATES)}")
        return v


class Program(Record):
    type: Literal["program"]
    name: str = Field(min_length=2, description="Studiengang ohne Abschluss, z. B. 'Informatik'")
    degree: Degree
    abbreviation: str | None = Field(None, description="Kürzel der Hochschule, z. B. 'IF'")
    faculty: str | None = None
    priority: Literal[1, 2, 3] | None = None
    duration_semesters: int | None = Field(None, ge=2, le=14)
    url: str | None = None


class Regulation(Record):
    type: Literal["regulation"]
    title: str
    program: str | None = None
    issued: str | None = Field(None, description="Ausfertigungsdatum JJJJ-MM-TT")
    valid_from: str | None = Field(None, description="z. B. 'WiSe 2021/22'")
    status: Literal["current", "expiring", "historic", "unknown"] | None = None


class ModuleProgram(Strict):
    name: str
    degree: Degree
    semester: int | None = Field(None, ge=1, le=12)
    mandatory: bool | None = None


class Module(Record):
    """Stammdaten eines Moduls. Von mehreren Studiengängen genutzte Module nur EINMAL anlegen."""
    type: Literal["module"]
    name: str = Field(min_length=3)
    code: str | None = None
    aliases: list[str] | None = None
    faculty: str | None = None
    programs: list[ModuleProgram] | None = None


class ModuleVersion(Record):
    """Ein Stand des Moduls. Jeder Stand (SPO, Handbuch) ist ein eigener Eintrag."""
    type: Literal["module_version"]
    module: str = Field(description="Code oder Name des Moduls")
    version: str = Field(description="z. B. 'SoSe 2026'")
    regulation: str | None = None
    ects: float | None = Field(None, gt=0, le=40)
    sws: float | None = Field(None, gt=0, le=20)
    workload_h: int | None = Field(None, gt=0, le=1200)
    language: str | None = None
    goals: str | None = Field(None, description="Lernziele knapp in eigenen Worten")
    contents: list[str] | None = Field(None, description="Inhalte als einzelne Begriffe, nah am Dokument")
    prerequisites: str | None = None
    exam_form: str | None = None
    exam_duration_min: int | None = Field(None, ge=10, le=480)
    aids: str | None = None
    responsible: list[str] | None = Field(None, description="Modulverantwortliche")
    lecturers: list[str] | None = Field(None, description="Ausdrücklich als Lehrende genannt")
    literature: list[str] | None = None


class Lecturer(Record):
    type: Literal["lecturer"]
    name: str = Field(min_length=3, description="Vor- und Nachname ohne Titel")
    academic_title: str | None = None
    role: str | None = Field(None, description="z. B. Professur, Lehrbeauftragte")
    faculty: str | None = None
    teaching_areas: list[str] | None = None
    profile_url: str | None = None
    active: bool | None = None


class OfferingLecturer(Strict):
    name: str
    role: LecturerRole


class Offering(Record):
    """Durchführung in einem Semester: wer lehrt oder prüft, wie wird geprüft."""
    type: Literal["offering"]
    module: str
    semester: str
    programs: list[str] | None = Field(None, description="Studiengangskürzel oder -namen laut Quelle")
    lecturers: list[OfferingLecturer] | None = None
    exam_form: str | None = None
    exam_duration_min: int | None = Field(None, ge=10, le=480)
    aids: str | None = None


class QuestionTopic(Strict):
    topic: str = Field(description="ID aus catalog/mathematics_topics.json")
    role: Literal["main", "secondary", "prerequisite"] = "main"


class Question(Strict):
    number: str = Field(description="z. B. '2b'")
    description: str = Field(max_length=300, description="Aufgabentyp in EIGENEN Worten, kein Aufgabentext, keine Zahlenwerte")
    topics: list[QuestionTopic] = Field(min_length=1)
    points: float | None = Field(None, ge=0)
    difficulty: Literal[1, 2, 3] | None = None
    minutes: int | None = Field(None, ge=1, le=240)
    task_types: list[Literal["calculation", "proof", "understanding", "multiple_choice", "transfer"]] | None = None
    methods: list[str] | None = None
    page: int | None = Field(None, ge=1)


class Exam(Record):
    type: Literal["exam"]
    module: str
    title: str = Field(min_length=3)
    exam_type: Literal["past_exam", "official_practice_exam", "exercise_exam", "memory_protocol", "student_material"]
    lecturer: str | None = None
    semester: str | None = None
    programs: list[str] | None = None
    duration_min: int | None = Field(None, ge=10, le=480)
    points: float | None = Field(None, gt=0)
    aids: str | None = None
    access: Literal["public", "login", "third_party", "unknown"] | None = None
    questions: list[Question] | None = None


class TopicItem(Strict):
    topic: str = Field(description="ID aus catalog/mathematics_topics.json (Unterthema)")
    quote: str = Text300
    page: int | None = Field(None, ge=1)
    emphasis: Literal[1, 2, 3] | None = Field(None, description="Umfang im Material: 1 Rand, 2 normal, 3 Schwerpunkt; nur wenn erkennbar")
    occurrences: int | None = Field(None, ge=1, description="Anzahl Aufgaben zum Thema in diesem Dokument")
    note: str | None = None


class Topics(Strict):
    """Themennachweise aus EINER Quelle."""
    type: Literal["topics"]
    module: str
    source: Source
    kind: TopicKind
    lecturer: str | None = Field(None, description="Nur wenn das Material nachweislich von dieser Person stammt")
    semester: str | None = None
    items: list[TopicItem] = Field(min_length=1)


class ExamDate(Record):
    """Ein Prüfungstermin. Unbekanntes weglassen, nie aus früheren Semestern schließen. Gemeinsame Klausur mehrerer Studiengänge: EIN Eintrag."""
    type: Literal["exam_date"]
    title: str = Field(min_length=3, description="Bezeichnung laut Prüfungsplan")
    code: str | None = Field(None, description="Modul- oder Fachnummer laut Plan")
    semester: str
    date: str | None = Field(None, pattern=r"^20\d\d-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$", description="JJJJ-MM-TT")
    start_time: str | None = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="Ortszeit HH:MM")
    end_time: str | None = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    duration_min: int | None = Field(None, ge=10, le=480)
    exam_form: str | None = None
    attempt: Literal["first", "retake"] | None = Field(None, description="Nur wenn die Quelle es ausdrücklich sagt")
    aids: str | None = None
    room: str | None = None
    registration_deadline: str | None = Field(None, pattern=r"^20\d\d-\d\d-\d\d$")
    programs: list[str] | None = None
    examiners: list[str] | None = None
    second_examiners: list[str] | None = None
    regulation: str | None = None
    faculty: str | None = None
    published: str | None = Field(None, pattern=r"^20\d\d-\d\d-\d\d$", description="Stand des Plans")
    status: Literal["confirmed", "provisional", "postponed", "cancelled", "not_published", "not_public"] = "confirmed"

    @model_validator(mode="after")
    def _date_needed(self):
        if self.date is None and self.status in ("confirmed", "provisional"):
            raise ValueError("Ohne Datum nur Status not_published, not_public, postponed oder cancelled")
        return self


class Conflict(Strict):
    type: Literal["conflict"]
    description: str = Field(min_length=20)
    module: str | None = None
    status: Literal["open", "resolved"] = "open"
    resolution: str | None = None


class Payload(Strict):
    university: str = Field(description="Slug aus './research uni list'")
    records: list[dict] = Field(min_length=1)


KINDS = {"university": University, "program": Program, "regulation": Regulation, "module": Module, "module_version": ModuleVersion,
         "lecturer": Lecturer, "offering": Offering, "exam": Exam, "topics": Topics, "exam_date": ExamDate, "conflict": Conflict}
