"""Versioned parameter definitions and cloned research configurations."""

from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal, Self
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

Status = Literal[
    "OWNER",
    "APPROVED",
    "ENGINEERING_DEFAULT",
    "RESEARCH_CANDIDATE",
    "PROPOSED",
    "OPEN",
    "SUPERSEDED",
    "VERIFIED",
    "UNVERIFIED",
]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Value = Decimal | str | bool | int


class Immutable(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class Parameter(Immutable):
    key: Label
    type: Literal["decimal", "integer", "boolean", "choice"]
    unit: Label
    default: Value | None = None
    min: Decimal | None = None
    max: Decimal | None = None
    step: Decimal | None = None
    enum: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    scope: Label
    mutable: bool
    research_only: bool
    provenance: Label
    status: Status
    approval: Label | None = None
    hypothesis_id: Label | None = None
    schema_version: int = 1

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.schema_version < 1:
            raise ValueError("Invalid schema version")
        if self.status == "OPEN" and self.default is not None:
            raise ValueError("OPEN parameters cannot have defaults")
        if self.status == "APPROVED" and not self.approval:
            raise ValueError("APPROVED parameters need an approval reference")
        if (self.research_only or self.status == "RESEARCH_CANDIDATE") and not self.hypothesis_id:
            raise ValueError("Research parameters need a hypothesis")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("Inverted bounds")
        if self.step is not None and self.step <= 0:
            raise ValueError("Step must be positive")
        if self.type == "choice" and (not self.enum or len(set(self.enum)) != len(self.enum)):
            raise ValueError("Choices must be nonempty and unique")
        if self.default is not None:
            self.validate_value(self.default)
            object.__setattr__(self, "default", self.normalized(self.default))
        return self

    def validate_value(self, value: Value) -> None:
        if self.type == "boolean":
            if type(value) is not bool:
                raise ValueError("Expected boolean")
        elif self.type == "choice":
            if not isinstance(value, str) or value not in self.enum:
                raise ValueError("Unknown choice")
        else:
            if isinstance(value, bool):
                raise ValueError("Expected a numeric value")
            try:
                number = Decimal(value)
            except InvalidOperation as exc:
                raise ValueError("Expected a numeric value") from exc
            if not number.is_finite() or (
                self.type == "integer" and number != number.to_integral_value()
            ):
                raise ValueError("Invalid numeric value")
            if (self.min is not None and number < self.min) or (
                self.max is not None and number > self.max
            ):
                raise ValueError("Value outside bounds")
            if self.step is not None and (number - (self.min or Decimal(0))) % self.step:
                raise ValueError("Value is off step")

    def normalized(self, value: Value) -> Value:
        if self.type in {"decimal", "integer"} and not isinstance(value, bool):
            return Decimal(value)
        return value


class Setting(Immutable):
    key: Label
    value: Value


class StrategyVersion(Immutable):
    id: UUID
    parent_id: UUID | None = None
    active: bool = False
    parameters: tuple[Parameter, ...]
    settings: tuple[Setting, ...] = ()

    @model_validator(mode="after")
    def validate_settings(self) -> Self:
        definitions = {parameter.key: parameter for parameter in self.parameters}
        if len(definitions) != len(self.parameters):
            raise ValueError("Duplicate definitions")
        configured = {setting.key: setting.value for setting in self.settings}
        if len(configured) != len(self.settings):
            raise ValueError("Duplicate settings")
        for parameter in self.parameters:
            if (
                set(parameter.dependencies) - definitions.keys()
                or parameter.key in parameter.dependencies
            ):
                raise ValueError("Invalid parameter dependencies")
        pending = {key: set(rule.dependencies) for key, rule in definitions.items()}
        while pending:
            ready = {key for key, requirements in pending.items() if not requirements}
            if not ready:
                raise ValueError("Circular parameter dependencies")
            pending = {
                key: requirements - ready
                for key, requirements in pending.items()
                if key not in ready
            }
        for key, value in configured.items():
            rule = definitions.get(key)
            if rule is None or rule.status == "OPEN" or (self.active and rule.research_only):
                raise ValueError(f"Setting is unavailable: {key}")
            rule.validate_value(value)
        normalized = tuple(
            Setting(key=record.key, value=definitions[record.key].normalized(record.value))
            for record in self.settings
        )
        object.__setattr__(self, "settings", normalized)
        return self

    def values(self) -> dict[str, Value | None]:
        overrides = {setting.key: setting.value for setting in self.settings}
        return {rule.key: overrides.get(rule.key, rule.default) for rule in self.parameters}

    def clone(self, updates: dict[str, Value]) -> "StrategyVersion":
        mutable = {rule.key for rule in self.parameters if rule.mutable}
        if updates.keys() - mutable:
            raise ValueError("Only mutable settings can be cloned with changes")
        merged = {setting.key: setting.value for setting in self.settings} | updates
        return StrategyVersion(
            id=uuid4(),
            parent_id=self.id,
            parameters=self.parameters,
            settings=tuple(Setting(key=key, value=value) for key, value in sorted(merged.items())),
        )

    def diff(self, other: "StrategyVersion") -> dict[str, tuple[Value | None, Value | None]]:
        a, b = self.values(), other.values()
        return {
            key: (a.get(key), b.get(key))
            for key in sorted(a.keys() | b.keys())
            if a.get(key) != b.get(key)
        }
