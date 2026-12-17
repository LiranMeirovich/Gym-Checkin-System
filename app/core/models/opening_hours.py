"""The gym's opening hours and the week's picture of them (requested
change 6).

- ``opening_hours``: the regular week, one row per weekday and shift
  (morning, evening) that is open. A missing row is a closed shift.
- ``opening_hours_changes``: the hours for one date (a holiday, a shorter
  evening), one row per date and shift it changes; empty times close the
  shift that day. A shift without a change keeps its regular hours, and
  after the date the regular hours apply again by themselves.
- ``opening_hours_picture``: the week's hours as a picture staff upload,
  a single row replaced by each new upload.

Times are minutes after midnight, Israel time. A server command fills the
hours (``app/opening_hours.py``) and the admin app uploads the picture;
both write the change to the activity log, so these rows are updated in
place: the hours decide only whether a check-in may happen, never what a
report counts.
"""

from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, Enum, ForeignKey, Integer, LargeBinary
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship

from app.core.clock import utc_now
from app.core.models.base import Base
from app.core.models.doctor_notes import IMAGE_MAX_BYTES
from app.core.models.staff import StaffUser

MINUTES_IN_A_DAY = 24 * 60


class Shift(StrEnum):
    """A day's two shifts. The values are what the database stores."""

    MORNING = "morning"
    EVENING = "evening"


def _shift_column() -> Mapped[Shift]:
    return mapped_column(
        Enum(
            Shift,
            name="shift",
            native_enum=False,
            create_constraint=True,
            length=10,
            values_callable=lambda shifts: [s.value for s in shifts],
        ),
        primary_key=True,
    )


# Opens before it closes, both within the day (a shift never runs past
# midnight).
_TIMES_IN_ORDER = (
    f"opens_minute >= 0 AND opens_minute < closes_minute"
    f" AND closes_minute <= {MINUTES_IN_A_DAY}"
)


class OpeningHours(Base):
    __tablename__ = "opening_hours"
    __table_args__ = (
        # Python's date.weekday(): 0 is Monday, 6 is Sunday.
        CheckConstraint("weekday BETWEEN 0 AND 6", name="weekday_in_range"),
        CheckConstraint(_TIMES_IN_ORDER, name="times_in_order"),
    )

    weekday: Mapped[int] = mapped_column(Integer, primary_key=True)
    shift: Mapped[Shift] = _shift_column()
    opens_minute: Mapped[int] = mapped_column(Integer)
    closes_minute: Mapped[int] = mapped_column(Integer)


class OpeningHoursChange(Base):
    __tablename__ = "opening_hours_changes"
    __table_args__ = (
        # Both empty (closed that day) or both set, in order. The IS NOT
        # NULLs matter: a comparison with NULL is NULL, which a CHECK passes.
        CheckConstraint(
            "(opens_minute IS NULL AND closes_minute IS NULL)"
            " OR (opens_minute IS NOT NULL AND closes_minute IS NOT NULL"
            f" AND {_TIMES_IN_ORDER})",
            name="closed_or_times_in_order",
        ),
    )

    day: Mapped[date] = mapped_column(primary_key=True)
    shift: Mapped[Shift] = _shift_column()
    # Both None: the shift is closed on ``day``.
    opens_minute: Mapped[int | None] = mapped_column(Integer)
    closes_minute: Mapped[int | None] = mapped_column(Integer)


class OpeningHoursPicture(Base):
    __tablename__ = "opening_hours_picture"
    __table_args__ = (
        # One picture at most: a new upload replaces it.
        CheckConstraint("id = 1", name="single_row"),
        # Always a JPEG: the upload is re-encoded. "IS", not "=", as for
        # doctor's notes: substr() of an empty blob is NULL.
        CheckConstraint(
            "typeof(image) = 'blob'"
            f" AND length(image) <= {IMAGE_MAX_BYTES}"
            " AND substr(image, 1, 3) IS X'FFD8FF'",
            name="image_is_a_jpeg",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Deferred: asking whether there is one never loads it.
    image: Mapped[bytes] = deferred(mapped_column(LargeBinary, nullable=False))
    # Who uploaded it, and when.
    staff_user_id: Mapped[int] = mapped_column(ForeignKey("staff_users.id"))
    uploaded_at: Mapped[datetime] = mapped_column(default=utc_now)

    staff: Mapped[StaffUser] = relationship()
