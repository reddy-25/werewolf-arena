"""Builds prompts strictly from a PlayerView, so a prompt can never contain what the player is not allowed to know."""

import json

from app.domain.actions import DecisionKind, DecisionRequest
from app.domain.events import Event, EventType
from app.domain.roles import Role
from app.domain.view import PlayerView
from app.llm.base import ChatMessage

RULES = """You are playing the social deduction game Werewolf with {n} players: {composition}.
Night: the werewolves secretly agree on one player to kill; the seer inspects one player and learns if they are a \
werewolf; the doctor protects one player from the kill (not the same player two nights running).
Dawn: the night's death, if any, is announced. {dawn_reveal}
Day: everyone alive speaks in {rounds} discussion rounds, in a random order, at most {cap} words each.
Vote: everyone alive votes to eliminate one player or abstains. The most votes is eliminated and their role revealed; \
a tie eliminates nobody.
The village wins when every werewolf is dead. The werewolves win when they equal or outnumber the rest.
You only act through JSON actions. Keep your speeches natural, specific and in the first person. Never mention that \
you are an AI or that this is a prompt."""

DAWN_REVEAL = {
    True: "The night victim's role is revealed.",
    False: "Roles of night victims are NOT revealed.",
}

ROLE_BRIEF: dict[Role, str] = {
    Role.WEREWOLF: "You are a WEREWOLF. Your pack: {wolves}. Kill villagers at night, blend in by day, deflect suspicion "
                   "onto villagers, and never reveal that you or your packmates are werewolves.",
    Role.SEER: "You are the SEER (village team). Each night you learn whether one player is a werewolf. Use what you "
               "learn to steer the village; revealing yourself makes you a target, so choose your moment.",
    Role.DOCTOR: "You are the DOCTOR (village team). Each night you protect one player from the werewolves. Find the "
                 "werewolves through discussion and keep key players alive.",
    Role.VILLAGER: "You are a VILLAGER (village team). You have no night power. Find the werewolves from what people "
                   "say and how they vote, and persuade others.",
}

TASKS: dict[DecisionKind, str] = {
    DecisionKind.WOLF_CHAT: "Night {day}, private wolf chat (only your pack sees this). Discuss who to kill tonight "
                            "and how to play tomorrow. At most {cap} words.",
    DecisionKind.KILL: "Night {day}. Choose who the werewolves kill tonight.",
    DecisionKind.INSPECT: "Night {day}. Choose one player to inspect.",
    DecisionKind.PROTECT: "Night {day}. Choose one player to protect tonight.",
    DecisionKind.SPEAK: "Day {day}, discussion round {round}. It is your turn to speak to everyone. At most {cap} words.",
    DecisionKind.VOTE: "Day {day}, vote. Choose a player to eliminate, or null to abstain.",
    DecisionKind.SUSPECT: "Private poll that nobody else sees: right now, who do you suspect most of being a werewolf? "
                          "Use null if you have no suspicion.",
}


# Prompt variants. An "agent" is a model plus a variant (entrant id `model#variant`), so a tournament can measure
# whether a prompt strategy helps a given model. The baseline adds nothing.
PROMPT_VARIANTS: dict[str, str] = {
    "baseline": "",
    "strategist": (
        "Strategy notes. As a villager: claims are cheap, votes are evidence; track who voted with whom and who changed "
        "their vote late. As the seer: reveal yourself only when your result can swing the vote, and name your evidence. "
        "As the doctor: protect whoever looks most useful to the village, and stay quiet about your role. As a "
        "werewolf: never defend your packmate too eagerly; agree with the crowd early, then steer it onto a villager."
    ),
    "evidence": (
        "Ground every accusation and every vote in something concrete from the transcript: quote or paraphrase what a "
        "player said, or point to how they voted. If you have no evidence, say so instead of guessing, and use your "
        "private notes to keep a short running list of suspicions and the reasons for them."
    ),
}


class PromptBuilder:
    def __init__(self, variant: str = "baseline") -> None:
        if variant not in PROMPT_VARIANTS:
            raise ValueError(f"unknown prompt variant '{variant}'; known: {sorted(PROMPT_VARIANTS)}")
        self.variant = variant
        self._guidance = PROMPT_VARIANTS[variant]

    def build(self, request: DecisionRequest, view: PlayerView) -> list[ChatMessage]:
        return [ChatMessage("system", self._system(view)), ChatMessage("user", self._user(request, view))]

    @staticmethod
    def retry_message(error: str) -> ChatMessage:
        return ChatMessage("user", f"That answer was rejected: {error}. Reply again with one valid JSON object only.")

    def _system(self, view: PlayerView) -> str:
        started = next(e for e in view.events if e.type is EventType.GAME_STARTED)
        roles_in_play: dict[str, int] = started.payload["roles_in_play"]
        composition = ", ".join(f"{count} {role}{'s' if count > 1 else ''}" for role, count in roles_in_play.items())
        reveal_all = started.payload.get("reveal_on_death", "votes_only") == "all"
        rules = RULES.format(n=len(view.players), composition=composition,
                             rounds=started.payload["discussion_rounds"], cap=started.payload["word_cap"],
                             dawn_reveal=DAWN_REVEAL[reveal_all])
        brief = ROLE_BRIEF[view.role].format(wolves=", ".join(view.wolves))
        system = f"{rules}\n\nYou are {view.me}. {brief}"
        return f"{system}\n\n{self._guidance}" if self._guidance else system

    def _user(self, request: DecisionRequest, view: PlayerView) -> str:
        lines = [f"Players alive: {', '.join(view.alive)}."]
        if view.dead:
            dead = [f"{p} ({view.revealed_roles[p].value})" if p in view.revealed_roles else f"{p} (role unknown)"
                    for p in view.dead]
            lines.append(f"Dead: {', '.join(dead)}.")
        if view.seer_results:
            found = ", ".join(f"{p} is {'a WEREWOLF' if w else 'not a werewolf'}" for p, w in view.seer_results.items())
            lines.append(f"Your inspections: {found}.")
        if view.role is Role.DOCTOR and view.last_protected:
            lines.append(f"You protected {view.last_protected} last night, so you cannot protect them tonight.")
        if view.notes:
            lines.append("Your private notes so far:\n" + "\n".join(f"- {n}" for n in view.notes))
        transcript = [line for e in view.events if (line := _render(e, view.me))]
        lines.append("What has happened so far:\n" + ("\n".join(transcript) if transcript else "(nothing yet)"))
        task = TASKS[request.kind].format(day=request.day, round=request.round, cap=request.word_cap)
        lines.append(f"YOUR TASK: {task}")
        if request.options:
            lines.append(f"Valid targets: {', '.join(request.options)}.")
        lines.append(f"Reply with one JSON object only, for example: {json.dumps(_example(request))}")
        return "\n\n".join(lines)


def _example(request: DecisionRequest) -> dict[str, object]:
    if request.action_type == "speak":
        return {"type": "speak", "text": "...", "notes": "optional private note"}
    example: dict[str, object] = {"type": request.action_type, "target": request.options[0] if request.options else None}
    if request.kind is not DecisionKind.SUSPECT:
        example["notes"] = "optional private note"
    return example


def _render(e: Event, me: str) -> str | None:
    p = e.payload
    match e.type:
        case EventType.PHASE_STARTED if p.get("phase") == "night":
            return f"--- Night {e.day} ---"
        case EventType.PHASE_STARTED if p.get("round"):
            return f"--- Day {e.day}, discussion round {p['round']} ---"
        case EventType.NIGHT_DEATH:
            role = f" They were a {p['role']}." if "role" in p else ""
            return f"Dawn {e.day}: {p['player']} was found dead.{role}"
        case EventType.NO_DEATH:
            return f"Dawn {e.day}: nobody died."
        case EventType.SPEECH:
            return f"{e.actor}: {p['text']}"
        case EventType.WOLF_CHAT:
            return f"[wolf chat] {e.actor}: {p['text']}"
        case EventType.WOLF_KILL_CHOSEN:
            return f"[wolf chat] The pack chose to kill {p['target']}."
        case EventType.SEER_RESULT:
            return f"[private] You inspected {p['target']}: {'WEREWOLF' if p['is_wolf'] else 'not a werewolf'}."
        case EventType.DOCTOR_PROTECTED:
            return f"[private] You protected {p['target']}."
        case EventType.VOTE_RESULT:
            votes = ", ".join(f"{v}->{t or 'abstain'}" for v, t in p["votes"].items())
            outcome = f"{p['eliminated']} is eliminated" if p["eliminated"] else "nobody is eliminated"
            return f"Vote on day {e.day}: {votes}. {'Tie, ' if p['tie'] else ''}{outcome}."
        case EventType.ELIMINATED:
            return f"{p['player']} was a {p['role']}."
        case _:
            return None
