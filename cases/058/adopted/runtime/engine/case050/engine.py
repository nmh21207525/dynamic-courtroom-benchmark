"""Attach case 050 to the pinned shared source engine."""

from hashlib import sha256

from ..case_service_v1.engine import SourceEngine
from .court import Court
from .trial import Trial


class SubscriptionEngine(SourceEngine):
    def __init__(self, world, state, journal, **kwargs):
        entry = world.registration
        path = world.case / entry["extension"]
        if sha256(path.read_bytes()).hexdigest() != entry["extension_sha256"]:
            raise ValueError("Registered case extension checksum mismatch.")
        super().__init__(world, state, journal, **kwargs)
        previous = self.court.s
        self.court = Court(world.case)
        if state.d.get("case_extension"):
            self.court.s = previous
            self.court.rebind()

    def configure_profile(self, profile):
        super().configure_profile(profile)
        previous = self.trial
        self.trial = Trial(self)
        for field in ("documents", "laws", "history", "rejections"):
            setattr(self.trial, field, getattr(previous, field))
