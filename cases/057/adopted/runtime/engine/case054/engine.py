"""Bind case 054 to the pinned common source service."""

from hashlib import sha256

from ..case_service_v1.engine import SourceEngine
from .court import Court
from .trial import Trial


class NoteExchangeEngine(SourceEngine):
    def __init__(self, world, state, journal, **kwargs):
        entry = world.registration
        extension = world.case / entry["extension"]
        if sha256(extension.read_bytes()).hexdigest() != entry["extension_sha256"]:
            raise ValueError("Registered extension fingerprint mismatch.")
        super().__init__(world, state, journal, **kwargs)
        restored = self.court.s
        self.court = Court(world.case)
        if state.d.get("case_extension"):
            self.court.s = restored
            self.court.rebind()

    def configure_profile(self, profile):
        super().configure_profile(profile)
        base = self.trial
        self.trial = Trial(self)
        for field in ("documents", "laws", "history", "rejections"):
            setattr(self.trial, field, getattr(base, field))
