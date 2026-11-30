"""Modelos de datos compartidos (sin dependencias de Discord)."""
from __future__ import annotations

import enum
from dataclasses import asdict, dataclass, field, fields
from typing import Any


class AfkAction(str, enum.Enum):
    WARN = "warn"
    MOVE = "move"
    DISCONNECT = "disconnect"

    @property
    def label(self) -> str:
        return {"warn": "Advertir", "move": "Mover", "disconnect": "Desconectar"}[self.value]


class CheckReason(str, enum.Enum):
    INACTIVITY = "inactividad"
    ALONE = "solo"
    MANUAL = "manual"

    @property
    def label(self) -> str:
        return {
            "inactividad": "Sin señales de actividad",
            "solo": "Solo en el canal",
            "manual": "Comprobación manual",
        }[self.value]


class CheckStatus(str, enum.Enum):
    PENDING = "pending"
    PASSED = "passed"
    FAILED = "failed"
    CANCELLED = "cancelled"          # el usuario salió del canal / dejó de estar monitorizado
    UNDELIVERABLE = "undeliverable"  # no se pudo entregar el aviso -> nunca se sanciona
    ABORTED = "aborted"              # reinicio o caída de conexión -> nunca se sanciona

    @property
    def label(self) -> str:
        return {
            "pending": "Pendiente",
            "passed": "Superada",
            "failed": "Fallida",
            "cancelled": "Cancelada",
            "undeliverable": "No entregada",
            "aborted": "Anulada (reinicio/caída)",
        }[self.value]


@dataclass
class GuildConfig:
    """Configuración por servidor. Se guarda como JSON en SQLite.

    Los tiempos se expresan en segundos internamente; la interfaz usa minutos.
    """

    enabled: bool = False
    inactivity_seconds: int = 30 * 60          # sin señales de actividad -> indicio de AFK
    min_interval_seconds: int = 30 * 60        # intervalo aleatorio mínimo entre comprobaciones
    max_interval_seconds: int = 60 * 60        # intervalo aleatorio máximo
    response_seconds: int = 90                 # tiempo para completar el desafío
    reminder_seconds: int = 30                 # segundo aviso cuando queden N segundos
    # --- Voice CAPTCHA ---
    voice_enabled: bool = True                 # el bot entra al canal y dicta el desafío
    cycles_min: int = 2
    cycles_max: int = 4
    voice_volume: int = 100                    # % (25-150)
    second_warning_enabled: bool = True
    farewell_enabled: bool = True
    button_fallback_enabled: bool = True       # botón «Sigo aquí» como alternativa accesible
    simulation_mode: bool = False              # registra pero NO aplica acciones reales
    # --- Objetivos ---
    target_mode: str = "all"                   # all = todos menos excluidos · list = sólo la lista
    target_user_ids: list[int] = field(default_factory=list)
    spoken_names: dict[str, str] = field(default_factory=dict)  # id -> nombre hablado
    alone_enabled: bool = True
    alone_seconds: int = 15 * 60
    action: str = AfkAction.DISCONNECT.value
    move_channel_id: int | None = None         # destino si action == move
    monitored_channel_ids: list[int] = field(default_factory=list)  # vacío = todos
    excluded_channel_ids: list[int] = field(default_factory=list)
    excluded_role_ids: list[int] = field(default_factory=list)
    excluded_user_ids: list[int] = field(default_factory=list)      # whitelist
    admin_role_ids: list[int] = field(default_factory=list)
    log_channel_id: int | None = None
    fallback_channel_id: int | None = None     # canal alternativo si los DM fallan
    prefer_dm: bool = True
    recidivism_enabled: bool = True
    recidivism_factor: float = 0.5             # el intervalo se multiplica por factor^nivel
    recidivism_min_interval_seconds: int = 10 * 60
    recidivism_reset_hours: int = 72
    recidivism_max_level: int = 3

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "GuildConfig":
        cfg = cls()
        if not data:
            return cfg
        known = {f.name for f in fields(cls)}
        for key, value in data.items():
            if key in known:
                setattr(cfg, key, value)
        cfg.normalize()
        return cfg

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def normalize(self) -> None:
        """Corrige valores fuera de rango para que nunca se rompa la lógica."""
        self.response_seconds = max(30, min(int(self.response_seconds), 900))
        self.reminder_seconds = max(0, min(int(self.reminder_seconds), self.response_seconds - 10))
        self.cycles_min = max(2, min(int(self.cycles_min), 4))
        self.cycles_max = max(self.cycles_min, min(int(self.cycles_max), 4))
        self.voice_volume = max(25, min(int(self.voice_volume), 150))
        if self.target_mode not in ("all", "list"):
            self.target_mode = "all"
        self.min_interval_seconds = max(5 * 60, int(self.min_interval_seconds))
        self.max_interval_seconds = max(self.min_interval_seconds, int(self.max_interval_seconds))
        self.inactivity_seconds = max(5 * 60, int(self.inactivity_seconds))
        self.alone_seconds = max(60, int(self.alone_seconds))
        self.recidivism_factor = max(0.1, min(float(self.recidivism_factor), 1.0))
        self.recidivism_min_interval_seconds = max(5 * 60, int(self.recidivism_min_interval_seconds))
        self.recidivism_reset_hours = max(1, int(self.recidivism_reset_hours))
        self.recidivism_max_level = max(1, min(int(self.recidivism_max_level), 10))
        if self.action not in {a.value for a in AfkAction}:
            self.action = AfkAction.DISCONNECT.value


@dataclass
class UserRecord:
    guild_id: int
    user_id: int
    level: int = 0
    last_infraction_at: float | None = None
    checks_passed: int = 0
    checks_failed: int = 0
    disconnects: int = 0


@dataclass
class CheckRecord:
    id: int
    guild_id: int
    user_id: int
    channel_id: int
    reason: str
    status: str
    created_at: float
    deadline_at: float
    resolved_at: float | None = None
    delivery: str | None = None
    message_channel_id: int | None = None
    message_id: int | None = None
    action: str | None = None
    level: int = 0
    connected_seconds: int = 0
    cycles: int = 0
    method: str | None = None  # voz | botón
