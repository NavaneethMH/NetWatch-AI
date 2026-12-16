"""Alert Schemas (Phase 8)"""
from typing import Optional, List
from pydantic import BaseModel, Field

class AlertEvidence(BaseModel):
    label: str
    value: str

class AlertItem(BaseModel):
    id: int
    title: str = Field(..., description="Readable name of the alert type")
    category: str = Field(..., description="threat, connectivity, host or monitoring")
    explanation: str = Field("", description="What the alert means")
    common_causes: List[str] = Field(default_factory=list, description="Harmless or usual reasons for it")
    evidence: List[AlertEvidence] = Field(default_factory=list, description="The numbers behind the alert")
    alert_id: str
    type: str
    severity: str
    status: str
    source: str
    message: str
    metric_name: str
    observed_value: Optional[float] = None
    threshold_value: Optional[float] = None
    opened_at: float
    opened_at_utc: str
    acknowledged_at: Optional[float] = None
    acknowledged_at_utc: Optional[str] = None
    resolved_at: Optional[float] = None
    resolved_at_utc: Optional[str] = None
    last_seen_at: float
    last_seen_at_utc: str
    occurrence_count: int

class AlertListResponse(BaseModel):
    total: int
    count: int
    items: List[AlertItem]

class AlertSummary(BaseModel):
    total_active: int
    open_count: int
    acknowledged_count: int
    critical_count: int
    warning_count: int
    medium_count: int = 0
    info_count: int

class AlertDayCount(BaseModel):
    date: str = Field(..., description="Local calendar day, YYYY-MM-DD")
    critical: int = 0
    warning: int = 0
    medium: int = 0
    info: int = 0

class AlertTrendResponse(BaseModel):
    days: int
    items: List[AlertDayCount]

class AlertAcknowledgeResponse(BaseModel):
    success: bool
    message: str
    alert: AlertItem
