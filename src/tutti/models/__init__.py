# SPDX-License-Identifier: AGPL-3.0-or-later
"""SQLAlchemy models of Tutti.

Importing this package registers every table on ``Base.metadata``, which Alembic and the
tests rely on.
"""

from tutti.models.account import (
    Account,
    AccountExport,
    AccountState,
    AccountUsage,
    DownloadDaily,
    ExportState,
    QuotaMetric,
    QuotaProfile,
    UsageDaily,
    UsageEvent,
    account_owners,
)
from tutti.models.base import Base
from tutti.models.catalog import (
    Piece,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    ScoreSetComment,
    ScoreSetLineupEntry,
    ScoreSetStatus,
)
from tutti.models.folder_export import FolderExport, FolderExportFormat, FolderExportStatus
from tutti.models.group import (
    ASSIGNABLE_ROLES,
    Group,
    GroupRole,
    MemberInstrument,
    Membership,
    Role,
    RoleAuditEntry,
    RolePermission,
    membership_roles,
)
from tutti.models.history import ObjectEvent
from tutti.models.import_job import (
    ImportJob,
    ImportJobStatus,
    ImportPage,
    ImportPart,
    PageTextSource,
)
from tutti.models.instrument import Instrument, InstrumentSynonym
from tutti.models.inventory import (
    AttachmentKind,
    InventoryAttachment,
    InventoryCategory,
    InventoryCount,
    InventoryCountEntry,
    InventoryItem,
    InventoryMaintenance,
    InventoryShare,
    InventorySyncEntry,
    ItemCondition,
    MaintenanceKind,
    MaintenanceStatus,
    ReportKind,
    ShareLevel,
)
from tutti.models.link import ObjectLink
from tutti.models.loan import Loan, RecipientKind
from tutti.models.loan_terms import LoanTerms
from tutti.models.setlist import (
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    SetlistSortMode,
    SetlistStatus,
)
from tutti.models.sync import SyncDeletion
from tutti.models.user import OnboardingState, User
from tutti.models.value_list import ValueList

__all__ = [
    "ASSIGNABLE_ROLES",
    "Account",
    "AccountExport",
    "AccountState",
    "AccountUsage",
    "AttachmentKind",
    "DownloadDaily",
    "UsageDaily",
    "QuotaMetric",
    "QuotaProfile",
    "UsageEvent",
    "ExportState",
    "account_owners",
    "Base",
    "Group",
    "GroupRole",
    "FolderExport",
    "FolderExportFormat",
    "FolderExportStatus",
    "ImportJob",
    "ImportJobStatus",
    "ImportPage",
    "ImportPart",
    "Instrument",
    "InstrumentSynonym",
    "InventoryCategory",
    "InventoryCount",
    "InventoryCountEntry",
    "InventoryItem",
    "InventoryAttachment",
    "InventoryMaintenance",
    "InventoryShare",
    "InventorySyncEntry",
    "ItemCondition",
    "MaintenanceKind",
    "MaintenanceStatus",
    "ReportKind",
    "ShareLevel",
    "Loan",
    "LoanTerms",
    "MemberInstrument",
    "Membership",
    "ObjectEvent",
    "ObjectLink",
    "OnboardingState",
    "PageTextSource",
    "Piece",
    "RecipientKind",
    "Role",
    "RoleAuditEntry",
    "RolePermission",
    "ScoreFile",
    "ScoreFileRole",
    "ScoreSet",
    "ScoreSetComment",
    "ScoreSetLineupEntry",
    "ScoreSetStatus",
    "Setlist",
    "SetlistEntry",
    "SetlistEntryKind",
    "SetlistKind",
    "SetlistSortMode",
    "SetlistStatus",
    "SyncDeletion",
    "User",
    "ValueList",
    "membership_roles",
]
