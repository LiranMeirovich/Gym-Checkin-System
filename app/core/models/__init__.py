"""Table models. Each area of the schema gets its own module here; import
every model module in this file so ``Base.metadata`` (and Alembic) sees all
tables."""

from app.core.models.activity_log import ActivityLogEntry
from app.core.models.base import Base, MonthColumn, UTCDateTime
from app.core.models.checkins import (
    CheckIn,
    CheckInCancellation,
    CheckInMethod,
    not_cancelled,
)
from app.core.models.customer_groups import CustomerGroup, CustomerGroupChange
from app.core.models.customers import Customer
from app.core.models.doctor_notes import DoctorNote, ImageType
from app.core.models.guest_hosts import GuestHost
from app.core.models.health_form_acceptances import HealthFormAcceptance
from app.core.models.health_forms import HealthForm
from app.core.models.opening_hours import (
    OpeningHours,
    OpeningHoursChange,
    OpeningHoursPicture,
    Shift,
)
from app.core.models.parent_forms import ParentForm, ParentFormEmail
from app.core.models.phone_links import DeviceSession, LinkCode
from app.core.models.plan_choices import ChosenBy, PlanChoice
from app.core.models.prices import Plan, Price
from app.core.models.punch_cards import (
    CARD_ENTRIES,
    PunchCard,
    PunchCardPartner,
    PunchCardPartnerRemoval,
)
from app.core.models.report_deliveries import (
    DeliveryKind,
    EmailOutcome,
    ReportDelivery,
)
from app.core.models.report_edits import ReportEdit
from app.core.models.reports import Report
from app.core.models.settings import Setting
from app.core.models.staff import StaffUser
from app.core.models.staff_sessions import StaffSession

__all__ = [
    "CARD_ENTRIES",
    "ActivityLogEntry",
    "Base",
    "CheckIn",
    "CheckInCancellation",
    "CheckInMethod",
    "ChosenBy",
    "Customer",
    "CustomerGroup",
    "CustomerGroupChange",
    "DeliveryKind",
    "DeviceSession",
    "DoctorNote",
    "EmailOutcome",
    "GuestHost",
    "HealthForm",
    "HealthFormAcceptance",
    "ImageType",
    "LinkCode",
    "MonthColumn",
    "OpeningHours",
    "OpeningHoursChange",
    "OpeningHoursPicture",
    "ParentForm",
    "ParentFormEmail",
    "Plan",
    "PlanChoice",
    "Price",
    "PunchCard",
    "PunchCardPartner",
    "PunchCardPartnerRemoval",
    "Report",
    "ReportDelivery",
    "ReportEdit",
    "Setting",
    "Shift",
    "StaffSession",
    "StaffUser",
    "UTCDateTime",
    "not_cancelled",
]
