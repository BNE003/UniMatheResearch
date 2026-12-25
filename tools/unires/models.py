from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

from .config import STATES


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Evidence(Strict):
    fields: list[str] = Field(min_length=1, description="Felder, die dieses Zitat belegt")
    source: HttpUrl
    page: int | None = Field(None, ge=1, description="PDF-Seite (physisch, ab 1)")
    quote: str = Field(min_length=3, max_length=300, description="Wörtlicher kurzer Auszug")


class Record(Strict):
    evidence: list[Evidence] = Field(min_length=1)
    version: str | None = Field(None, description="Stand, z. B. 'WiSe 2026/27'")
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
    kind: Literal["universitaet", "haw", "technische_hochschule", "duale_hochschule", "paedagogische_hochschule", "kunsthochschule", "sonstige"] | None = None
    sponsorship: Literal["staatlich", "privat", "kirchlich"] | None = None
    state: str | None = None
    city: str | None = None
    website: str | None = None

    @field_validator("state")
    @classmethod
    def _state(cls, v):
        if v is not None and v not in STATES:
            raise ValueError(f"Bundesland muss eines sein von: {', '.join(STATES)}")
        return v


class Professor(Record):
    type: Literal["professor"]
    name: str = Field(min_length=3, description="Vor- und Nachname ohne Titel")
    academic_title: str | None = None
    role: str | None = Field(None, description="z. B. Professur, Lehrbeauftragte, wissenschaftliche Mitarbeit, Honorarprofessur")
    faculty: str | None = None
    teaching_areas: list[str] | None = None
    profile_url: str | None = None
    active: bool | None = None


class Module(Record):
    type: Literal["module"]
    name: str = Field(min_length=3)
    code: str | None = None
    program: str = Field(min_length=2, description="Studiengang")
    degree: str | None = None
    faculty: str | None = None
    recommended_semester: int | None = Field(None, ge=1, le=12)
    ects: float | None = Field(None, gt=0, le=40)
    topics: list[str] | None = None
    app_topics: list[str] | None = Field(None, description="IDs aus config/app_topics.json")
    exam_form: str | None = None
    exam_duration_min: int | None = Field(None, ge=10, le=480)
    aids: str | None = Field(None, description="Zugelassene Hilfsmittel")
    lecturers: list[str] | None = Field(None, description="Ausdrücklich als Dozent/Lehrende genannt")
    responsible: list[str] | None = Field(None, description="Modulverantwortliche")


class Exam(Record):
    type: Literal["exam"]
    title: str = Field(min_length=3)
    kind: Literal["altklausur", "probeklausur", "pruefungsplan", "hilfsmittelplan", "uebung", "formelsammlung"]
    module: str | None = None
    program: str | None = None
    examiner: str | None = None
    duration_min: int | None = Field(None, ge=10, le=480)
    points: float | None = Field(None, gt=0)
    aids: str | None = None
    topics: list[str] | None = None
    app_topics: list[str] | None = None
    structure: list[str] | None = Field(None, description="Aufbau in eigenen Worten, KEINE Aufgabentexte")
    access: Literal["public", "login", "unknown"] | None = None
    url: str | None = None


class Payload(Strict):
    university: str = Field(description="Slug aus './research uni list'")
    records: list[dict] = Field(min_length=1)


KINDS = {"university": University, "professor": Professor, "module": Module, "exam": Exam}
