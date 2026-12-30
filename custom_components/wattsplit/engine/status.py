"""A plain-language health check of the whole setup.

Pure Python. It looks at what the user configured and what the engine sees now,
and says what is fine, what looks wrong and what to do next, so nobody has to
read entity attributes or logs to know whether WattSplit is set up well.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Texts by language; English is the fallback. {} are filled by ``build_status``.
TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "no_appliances": "No appliances yet. Add them on the integration page (Add appliance), or import them from the Energy dashboard in the options.",
        "slow_generation": "{sensor} reports every {slow:.0f} s while the grid meter reports every {fast:.0f} s. A house value built from both swings between readings. A local inverter integration reports faster.",
        "house_mismatch": "The house sensor says {house:.0f} W but grid + generation make {composed:.0f} W (a difference of {diff:.0f} W). One of them is late, wrongly signed or the wrong sensor.",
        "loads_above_house": "The load sensors add up to {loads:.0f} W, more than the house ({house:.0f} W). Load sensors that do not show direction (import or export) are not parts of the house total.",
        "untracked_high": "{share:.0f}% of the house power ({untracked:.0f} W) is not explained by any appliance. Answer the questions in Settings > Repairs and add the appliances you know.",
        "candidates": "{count} recurring loads are waiting to be identified. Answer the questions in Settings > Repairs (the three biggest are shown there).",
        "low_confidence": "Still learning: {names}. Their power gets more reliable after a few runs.",
        "base_load_pending": "The base load needs about an hour of data after a restart.",
        "no_check": "No appliance has its own meter or counter to check the estimates against, so the estimate error stays unknown.",
        "listening": "Listening for {minutes:.0f} min. Switch the appliance on, wait a few minutes, switch it off and press \"Finished listening\".",
        "all_good": "Nothing needs your attention.",
    },
    "pt": {
        "no_appliances": "Ainda não há aparelhos. Adicione na página da integração (Adicionar aparelho) ou importe do painel de Energia nas opções.",
        "slow_generation": "{sensor} atualiza a cada {slow:.0f} s e o medidor da rede a cada {fast:.0f} s. Um valor de casa montado com os dois oscila entre as leituras. Uma integração local do inversor atualiza mais rápido.",
        "house_mismatch": "O sensor da casa diz {house:.0f} W, mas rede + geração dão {composed:.0f} W (diferença de {diff:.0f} W). Um deles está atrasado, com sinal trocado ou é o sensor errado.",
        "loads_above_house": "Os sensores de carga somam {loads:.0f} W, mais que a casa ({house:.0f} W). Sensores de carga que não mostram o sentido (importa ou exporta) não são partes do total da casa.",
        "untracked_high": "{share:.0f}% da potência da casa ({untracked:.0f} W) não é explicada por nenhum aparelho. Responda as perguntas em Configurações > Reparos e cadastre os aparelhos que você conhece.",
        "candidates": "{count} cargas recorrentes esperam identificação. Responda as perguntas em Configurações > Reparos (as três maiores aparecem lá).",
        "low_confidence": "Ainda aprendendo: {names}. A potência fica mais confiável depois de algumas execuções.",
        "base_load_pending": "O consumo de base precisa de cerca de uma hora de dados depois de reiniciar.",
        "no_check": "Nenhum aparelho tem medidor ou contador próprio para conferir as estimativas, então o erro de estimativa fica desconhecido.",
        "listening": "Ouvindo há {minutes:.0f} min. Ligue o aparelho, espere alguns minutos, desligue e aperte \"Terminei de ouvir\".",
        "all_good": "Nada precisa da sua atenção.",
    },
}

# A generation sensor this many times slower than the grid meter is "slow".
SLOW_FACTOR = 2.0
# Disagreement between house and grid + generation that is worth a warning.
MISMATCH_MIN_W = 300.0
MISMATCH_SHARE = 0.15
UNTRACKED_MIN_W = 500.0
UNTRACKED_SHARE = 0.5
LOW_CONFIDENCE = 0.5


@dataclass(frozen=True, slots=True)
class ApplianceInfo:
    name: str
    metered: bool  # has its own power sensor
    confidence: float | None  # None: no estimate yet
    checkable: bool = False  # has a power sensor or an energy counter to compare with


@dataclass(frozen=True, slots=True)
class StatusInput:
    appliances: tuple[ApplianceInfo, ...]
    periods_s: dict[str, float | None]  # sensor -> real update period
    grid: tuple[str, ...] = ()
    generation: tuple[str, ...] = ()
    house_entity: str | None = None
    house_w: float | None = None
    composed_w: float | None = None  # grid + generation (+ battery), if all readable
    loads_w: float | None = None  # sum of the load sensors, if any
    untracked_w: float | None = None
    candidates: int = 0
    base_ready: bool = True
    listening_for_s: float | None = None


@dataclass(slots=True)
class Check:
    id: str
    level: str  # "ok" | "info" | "warning"
    message: str
    data: dict[str, float | str] = field(default_factory=dict)


@dataclass(slots=True)
class Status:
    state: str  # "ok" | "attention" | "setup"
    checks: list[Check]
    summary: dict[str, int | float | None]

    def as_attributes(self) -> dict:
        return {
            "summary": self.summary,
            "next_steps": [c.message for c in self.checks if c.level != "ok"],
            "checks": [
                {"id": c.id, "level": c.level, "message": c.message, **c.data}
                for c in self.checks
            ],
        }


def build_status(data: StatusInput, language: str = "en") -> Status:
    texts = TEXTS.get(language.split("-")[0].lower(), TEXTS["en"])
    checks: list[Check] = []

    def add(id_: str, level: str, **values) -> None:
        checks.append(
            Check(
                id_,
                level,
                texts[id_].format(**values),
                {k: round(v, 1) if isinstance(v, float) else v for k, v in values.items()},
            )
        )

    if data.listening_for_s is not None:
        add("listening", "info", minutes=data.listening_for_s / 60)

    if not data.appliances:
        add("no_appliances", "warning")

    fast_periods = [p for g in data.grid if (p := data.periods_s.get(g))]
    if fast_periods:
        fast = max(fast_periods)  # the slowest grid meter sets the pace
        for sensor in data.generation:
            slow = data.periods_s.get(sensor)
            if slow and slow > SLOW_FACTOR * fast:
                add("slow_generation", "warning", sensor=sensor, slow=slow, fast=fast)

    if data.house_entity and data.house_w is not None and data.composed_w is not None:
        diff = abs(data.house_w - data.composed_w)
        if diff > max(MISMATCH_MIN_W, MISMATCH_SHARE * max(data.house_w, data.composed_w)):
            add(
                "house_mismatch",
                "warning",
                house=data.house_w,
                composed=data.composed_w,
                diff=diff,
            )

    if (
        data.loads_w is not None
        and data.house_w is not None
        and data.loads_w > 1.15 * data.house_w + MISMATCH_MIN_W
    ):
        add("loads_above_house", "info", loads=data.loads_w, house=data.house_w)

    if (
        data.untracked_w is not None
        and data.house_w
        and data.untracked_w > UNTRACKED_MIN_W
        and data.untracked_w / data.house_w > UNTRACKED_SHARE
    ):
        add(
            "untracked_high",
            "warning" if data.appliances else "info",
            share=100 * data.untracked_w / data.house_w,
            untracked=data.untracked_w,
        )

    if data.candidates:
        add("candidates", "info", count=data.candidates)

    learning = [
        a.name
        for a in data.appliances
        if not a.metered and a.confidence is not None and a.confidence < LOW_CONFIDENCE
    ]
    if learning:
        add("low_confidence", "info", names=", ".join(learning))

    if not data.base_ready:
        add("base_load_pending", "info")

    if data.appliances and not any(a.checkable for a in data.appliances):
        add("no_check", "info")

    if not any(c.level != "ok" for c in checks):
        add("all_good", "ok")

    # What to do first: warnings, then hints (the order they were found in within each).
    checks.sort(
        key=lambda c: (c.id != "listening", {"warning": 0, "info": 1}.get(c.level, 2))
    )

    state = "ok"
    if not data.appliances:
        state = "setup"
    elif any(c.level == "warning" for c in checks):
        state = "attention"

    summary = {
        "appliances": len(data.appliances),
        "metered": sum(a.metered for a in data.appliances),
        "estimated": sum(not a.metered for a in data.appliances),
        "still_learning": len(learning),
        "discovered_loads": data.candidates,
        "untracked_share_pct": (
            round(100 * data.untracked_w / data.house_w)
            if data.untracked_w is not None and data.house_w
            else None
        ),
    }
    return Status(state, checks, summary)
