"""The only ways a player can affect a game. Every action is validated by the engine against the pending request."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class DecisionKind(StrEnum):
    WOLF_CHAT = "wolf_chat"
    KILL = "kill"
    INSPECT = "inspect"
    PROTECT = "protect"
    SPEAK = "speak"
    SUSPECT = "suspect"
    VOTE = "vote"


class _Action(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    notes: str | None = Field(default=None, description="Optional private note to your future self (max 40 words).")


class Speak(_Action):
    type: Literal["speak"] = "speak"
    text: str


class Kill(_Action):
    type: Literal["kill"] = "kill"
    target: str


class Inspect(_Action):
    type: Literal["inspect"] = "inspect"
    target: str


class Protect(_Action):
    type: Literal["protect"] = "protect"
    target: str


class Vote(_Action):
    type: Literal["vote"] = "vote"
    target: str | None = Field(description="Player to eliminate, or null to abstain.")


class Suspect(_Action):
    type: Literal["suspect"] = "suspect"
    target: str | None = Field(description="Player you most suspect of being a werewolf, or null if nobody.")


Action = Annotated[Speak | Kill | Inspect | Protect | Vote | Suspect, Field(discriminator="type")]
ACTION_ADAPTER: TypeAdapter[Action] = TypeAdapter(Action)

EXPECTED_TYPE: dict[DecisionKind, str] = {
    DecisionKind.WOLF_CHAT: "speak",
    DecisionKind.SPEAK: "speak",
    DecisionKind.KILL: "kill",
    DecisionKind.INSPECT: "inspect",
    DecisionKind.PROTECT: "protect",
    DecisionKind.VOTE: "vote",
    DecisionKind.SUSPECT: "suspect",
}


@dataclass(frozen=True, slots=True)
class DecisionRequest:
    """What the engine is waiting for: one player, one kind of action, the legal targets."""

    player: str
    kind: DecisionKind
    day: int
    options: tuple[str, ...] = ()
    allow_none: bool = False
    word_cap: int | None = None
    round: int | None = None

    @property
    def action_type(self) -> str:
        return EXPECTED_TYPE[self.kind]

    def json_schema(self) -> dict[str, Any]:
        """A JSON schema narrowed to this request (targets as an enum), for providers with structured output."""
        props: dict[str, Any] = {"type": {"const": self.action_type}}
        required = ["type"]
        if self.action_type == "speak":
            props["text"] = {"type": "string", "description": f"At most {self.word_cap} words."}
            required.append("text")
        else:
            enum: list[Any] = list(self.options)
            target: dict[str, Any] = {"type": ["string", "null"] if self.allow_none else "string", "enum": enum}
            if self.allow_none:
                enum.append(None)
            props["target"] = target
            required.append("target")
        if self.kind is not DecisionKind.SUSPECT:
            props["notes"] = {"type": ["string", "null"], "description": "Private note to yourself, max 40 words."}
        return {"type": "object", "properties": props, "required": required, "additionalProperties": False}
