"""Bind the registered case to the unchanged source service, journal and exports."""

from hashlib import sha256

from ..case_service_v1.engine import SourceEngine
from .court import Court
from .trial import Trial


class LibelEngine(SourceEngine):
    def __init__(self, world, state, journal, **kwargs):
        entry = world.registration
        actual = sha256((world.case / entry["extension"]).read_bytes()).hexdigest()
        if actual != entry["extension_sha256"]:
            raise ValueError("Registered case extension checksum mismatch.")
        super().__init__(world, state, journal, **kwargs)
        saved = state.d.get("case_extension")
        previous = self.court.s
        self.court = Court(world.case)
        if saved:
            self.court.s = previous
            self.court.rebind()

    def configure_profile(self, profile):
        super().configure_profile(profile)
        shared = self.trial
        self.trial = Trial(self)
        for field in ("documents", "laws", "history", "rejections"):
            setattr(self.trial, field, getattr(shared, field))
