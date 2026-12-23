"""Gym settings: the values the manager edits in the admin app, stored in
the ``settings`` table (decisions 0014, 0016).

``GymSettings`` is the one place a setting is defined: its key, type,
default and validation. The table only holds values; a key with no row
uses the default here. Deployment config (paths, timezone, hostname) is a
different thing and lives in ``app.core.config``.

Settings are read from the database on every request, not cached, so a
change saved in the admin app reaches the public app straight away.
"""

import json
import re
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    StringConstraints,
    ValidationError,
)
from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app.core.activity_log import Action, Target, record
from app.core.clock import utc_now
from app.core.models import Setting, StaffUser

# A plain ASCII address: dot-atom characters before the "@", letters,
# digits and hyphens in each part of the domain. Stricter than the email
# standard on purpose: commas, angle brackets, quotes, spaces and control
# characters would change the meaning of a To: header (an extra recipient,
# an injected header) once the report is emailed (milestone 5).
_EMAIL = re.compile(
    r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
    r"@[A-Za-z0-9](-*[A-Za-z0-9])*(\.[A-Za-z0-9](-*[A-Za-z0-9])*)+"
)


def check_email(value: str) -> str:
    """A tidied, usable address, or ``ValueError``."""
    value = value.strip()
    if len(value) > 254 or not _EMAIL.fullmatch(value):
        raise ValueError("not an email address")
    return value


def _no_duplicates(values: tuple[str, ...]) -> tuple[str, ...]:
    lowered = [value.lower() for value in values]
    if len(set(lowered)) != len(lowered):
        raise ValueError("the same address is listed twice")
    return values


Email = Annotated[StrictStr, AfterValidator(check_email)]


class GymSettings(BaseModel):
    """Every gym setting, with its default. A new setting is a new field
    here; it needs no migration. Removing or renaming one does: see the
    /migration skill."""

    # Unknown keys are an error, and nothing may change a loaded instance.
    # The Strict* types mean a stored "5" is not silently read as the
    # number 5, nor true as 1.
    model_config = ConfigDict(extra="forbid", frozen=True)

    # Shown in page titles and the report. Not set until first-run setup.
    # Surrounding spaces are trimmed first, so "   " counts as empty.
    gym_name: (
        Annotated[
            str,
            StringConstraints(
                strict=True, strip_whitespace=True, min_length=1, max_length=100
            ),
        ]
        | None
    ) = None

    # Gets the monthly report first, to check and approve.
    manager_email: Email | None = None

    # Get the report after the manager approves it.
    report_recipients: Annotated[tuple[Email, ...], AfterValidator(_no_duplicates)] = ()

    # Minutes without activity before the admin app locks a manager's
    # session (design doc: "Staff login and lock screen"). The name predates
    # the per-role split; renaming it would need a data migration.
    lock_screen_minutes: Annotated[StrictInt, Field(ge=1, le=60)] = 5

    # The same for instructors: longer, since they mostly watch the desk
    # screen and check people in. At most 12 hours, the longest any session
    # lasts anyway (staff_sessions.MAX_SESSION_AGE).
    instructor_lock_screen_minutes: Annotated[StrictInt, Field(ge=1, le=720)] = 60

    # Temporary (requested change 8): staff may enter customers' existing
    # paper punch cards (app.core.paper_cards), and the phone's plan page
    # sends their owners to the desk. Turned on at the launch, off once the
    # old cards are in; removing it needs a migration (see above).
    paper_cards: StrictBool = False


class InvalidStoredSettingError(RuntimeError):
    """The settings table holds a row the code can't use: an unknown key,
    text that isn't JSON, or a value that fails validation. Raised instead
    of falling back to a default, so a bad value is noticed and fixed."""


def load_gym_settings(db: Session) -> GymSettings:
    """The current gym settings: stored values, defaults for the rest.

    Raises ``InvalidStoredSettingError`` if any row is unusable. Every
    page uses this one, except the settings screen, which uses
    ``load_gym_settings_for_editing`` so a bad row can be repaired.
    """
    settings, problems = load_gym_settings_for_editing(db)
    if problems:
        raise InvalidStoredSettingError("invalid stored settings: " + _join(problems))
    return settings


def load_gym_settings_for_editing(
    db: Session,
) -> tuple[GymSettings, dict[str, str]]:
    """The settings, plus what's wrong with any stored row, for the
    settings screen only.

    A row that's unusable doesn't stop the load: its setting shows the
    default, and ``problems`` says why (keyed like
    ``InvalidSettingsChangeError.problems``), so the screen can show the
    error next to the field and the manager can save a good value over it.
    """
    values: dict[str, object] = {}
    problems: dict[str, str] = {}
    # populate_existing: update_gym_settings writes with a plain INSERT,
    # which doesn't refresh Setting objects this session already holds, so
    # a load after a save in the same request must re-read every row.
    query = select(Setting).execution_options(populate_existing=True)
    for row in db.scalars(query):
        if row.key not in GymSettings.model_fields:
            # Usually a setting removed from the code without a migration
            # deleting its row.
            problems[row.key] = "unknown setting"
            continue
        try:
            value = json.loads(row.value)
        except json.JSONDecodeError:
            # No exception chaining: JSONDecodeError keeps the whole stored
            # text, and these errors end up in logs.
            problems[row.key] = "not valid JSON"
            continue
        # Each row on its own, so one bad row doesn't hide the good ones.
        try:
            GymSettings.model_validate({row.key: value})
        except ValidationError as error:
            problems.update(_problems(error))
            continue
        values[row.key] = value

    return GymSettings.model_validate(values), problems


class InvalidSettingsChangeError(ValueError):
    """A requested change was refused; nothing was written.

    ``problems`` maps each failing setting (``report_recipients.1`` for one
    item of a list) to what's wrong with it, for the settings screen to
    show next to the field.
    """

    def __init__(self, problems: dict[str, str]) -> None:
        super().__init__("invalid settings change: " + _join(problems))
        self.problems = problems


def check_gym_settings(changes: dict[str, object]) -> GymSettings:
    """Validate ``changes`` the way ``update_gym_settings`` does, without
    writing anything. Raises ``InvalidSettingsChangeError``. For a form
    that checks every field before it saves anything."""
    try:
        return GymSettings.model_validate(changes)
    except ValidationError as error:
        raise InvalidSettingsChangeError(_problems(error)) from None


def update_gym_settings(
    db: Session, changes: dict[str, object], *, by: StaffUser
) -> None:
    """Validate ``changes`` and write them, inside the caller's transaction.

    Values must already have their Python type: an ``int`` for minutes, a
    list of strings for recipients. The strict types refuse ``"10"``, so a
    route converts form fields first (and reports a bad number itself).

    All or nothing: if any change is invalid (or names an unknown setting),
    nothing is written and ``InvalidSettingsChangeError`` says why. A change
    to the value already stored is skipped, so ``updated_at`` only moves
    when something really changed. ``None`` clears an optional setting by
    deleting its row, so it goes back to following the default.

    Each change is validated on its own, not together with the rest of the
    stored settings, so a bad row written by hand can be fixed from the
    settings screen (see ``load_gym_settings_for_editing``). No rule spans
    two settings yet; one that does would need checking against the stored
    values here.

    The save is written to the activity log as one entry, with ``by`` as
    the actor and only the settings whose value really changed, each with
    the value in effect before (the default, if no row was stored) and
    after. A save that changes nothing writes no entry.
    """
    validated = check_gym_settings(changes)

    # mode="json" turns tuples into lists, so the stored text is plain JSON.
    new_values = validated.model_dump(mode="json", include=set(changes))
    stored = _stored_text(db, set(new_values))
    defaults = GymSettings().model_dump(mode="json", include=set(new_values))
    changed = [
        key
        for key, value in new_values.items()
        # A stored row is compared as text, the way the upsert below
        # compares it: in Python, True == 1 and 5.0 == 5, so comparing
        # decoded values would miss the repair of a broken row. With no
        # row, the default was in effect; writing that same value isn't a
        # change, even though it adds a row.
        if (stored[key] != _encode(value) if key in stored else value != defaults[key])
    ]
    cleared = [key for key, value in new_values.items() if value is None]
    if cleared:
        db.execute(delete(Setting).where(Setting.key.in_(cleared)))

    rows = [
        {"key": key, "value": _encode(value)}
        for key, value in new_values.items()
        if value is not None
    ]
    if rows:
        now = utc_now()
        # One statement, so two saves of a key that has no row yet can't
        # both try to insert it. The WHERE skips rows whose value is
        # already the same, which leaves their updated_at alone.
        statement = insert(Setting).values([{**row, "updated_at": now} for row in rows])
        db.execute(
            statement.on_conflict_do_update(
                index_elements=[Setting.key],
                set_={"value": statement.excluded.value, "updated_at": now},
                where=Setting.value != statement.excluded.value,
            )
        )

    if changed:
        record(
            db,
            by,
            Action.SETTINGS_UPDATE,
            Target.SETTINGS,
            before={
                key: _decode(stored[key]) if key in stored else defaults[key]
                for key in changed
            },
            after={key: new_values[key] for key in changed},
        )


def _stored_text(db: Session, keys: set[str]) -> dict[str, str]:
    """The stored text of each of ``keys`` that has a row."""
    # populate_existing, as in load_gym_settings_for_editing: an earlier
    # save in this transaction may have changed a row the session holds.
    query = (
        select(Setting)
        .where(Setting.key.in_(keys))
        .execution_options(populate_existing=True)
    )
    return {row.key: row.value for row in db.scalars(query)}


def _encode(value: object) -> str | None:
    """A value's stored text; ``None`` for a cleared setting, which has no
    row. ensure_ascii=False keeps Hebrew readable in a database browser."""
    return None if value is None else json.dumps(value, ensure_ascii=False)


def _decode(text: str) -> object:
    """A stored value, for the activity log. A row that isn't JSON (a broken
    hand edit) shows as its raw text, so the log says what was really
    there."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def _problems(error: ValidationError) -> dict[str, str]:
    """Which settings failed and why, without repeating the values: they
    can be email addresses, and these messages end up in logs."""
    return {
        ".".join(str(part) for part in problem["loc"]): problem["msg"]
        for problem in error.errors(include_input=False, include_url=False)
    }


def _join(problems: dict[str, str]) -> str:
    return "; ".join(f"{key}: {message}" for key, message in problems.items())
