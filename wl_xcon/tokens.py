"""**A run's token bank: an exact count, every change a row** (XC-289; the token economy design's §5,
§7 and §10, approved by the PI 2026-12-19; the reward structure plan's Task 15).

- **The bank is the run's** (§5, the session's call): a whole number, zero as a run of a task
  declaring tokens starts (`task.Tokens`), ended with the run, whether the session ends or a person
  switches task; its unspent tokens are then lost (`end_run`, `lost_at_end`; the PI's rule, item T5),
  and the daily floor covers the fluid. `taskd.Session` keeps one per run and hands it to the rig
  (`welfare.Rig.bank`, a kiosk lane's `kiosk._Charged.bank`), whose `token` passes a `Token`'s count
  here on the frame its edge is taken.
- **Every change is a row** (`Row`): its kind (`KINDS`), its count, signed, its reason (`ACTION` for
  a `Token`, an outcome's value or `condition:<name>` for the task's rules, a person's for a hand
  token, the run's stop for a loss at its end), the frame it happened on (`None`, between trials) and
  who, for a person. **A change the task's rules or the maximum did not take is a `refused` row**
  beside what was taken, so the record keeps what was asked: a gain past the maximum balance, and,
  where the task allows no debt, a loss past zero (§5, §7). Every row but a refused one sums to the
  balance.
- **The trial line's tokens** (`as_line`; §10): the balance at the trial's start and end and the
  trial's changes in order -- everything since the boundary (`begin_trial`), so a hand token given
  between trials is no line's and each line's end is the next line's start plus the hand tokens
  between them.
- **A spell at or below zero is warned** (`end_trial`, `debt_warning`; item T7): once a spell, when
  the balance has ended the set number of trials in a row at or below zero. A warning, never a
  refusal.

**Every number is a setting's** (the PI, 2026-11-07): the maximum balance and the debt warning's
trials are the task settings `tokens:max_balance` and `tokens:debt_warn_trials` (the plan's Call 1;
item T9), and an outcome's or a condition's count the reward settings `reward:tokens:gain:<key>` and
`reward:tokens:loss:<key>`, each the declaration's number where the values in force give none, read
at each trial's boundary.

**Off the welfare list** (the token design's §12): it counts and moves no fluid. What pays fluid for
tokens is the exchange (the plan's Task 16, items T1 and T3), through the trial's size table. **In a
frame** it is one comparison and, for a change, one `Row` appended: bounded per `Token` action taken,
never per frame, as a reward's paid entry is (the controller's ruling F33).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from wl_xcon.actor import Actor, to_map_or_none
from wl_xcon.geometry import on_circle_deg
from wl_xcon.task import (
    TOKENS_DEBT_WARN_TRIALS, TOKENS_LOOK_DIRECTION, TOKENS_LOOK_ECCENTRICITY, TOKENS_LOOK_SHAPE,
    TOKENS_LOOK_SIZE, TOKENS_LOOK_SPACING, TOKENS_MAX_BALANCE, Appearance, Disc, Polar, Square,
    Stimulus, TokenLook, Tokens,
)

#: **The kinds of row** (the token design's §5).
GAIN = "gain"
LOSS = "loss"
EXCHANGE = "exchange"
HAND_GIVE = "hand_give"
HAND_TAKE = "hand_take"
LOST_AT_END = "lost_at_end"
REFUSED = "refused"
KINDS = (GAIN, LOSS, EXCHANGE, HAND_GIVE, HAND_TAKE, LOST_AT_END, REFUSED)

#: **A `Token` action's reason** (`welfare.Rig.token`, which writes it as the literal it is, so the
#: welfare-listed file imports nothing of this one).
ACTION = "action"
#: The key prefix a condition's gain or loss is declared under (`task.Tokens`; ruling F16).
CONDITION = "condition:"
#: **What joins an outcome to a condition in an explicit key** (the PI's ruling R-C, 2026-12-21: "a
#: task may name other outcomes explicitly"): `"<outcome>@condition:<name>"`, that outcome's gain or
#: loss in that condition alone.
AT = "@"
#: **The kiosk's two ends, on which no condition's tokens move** (the PI's ruling R-C): a trial the
#: framework ended because another animal was confirmed or its animal left (`task.Outcome.
#: ANIMAL_CHANGED`, `LEFT`), which counts for neither animal.
NO_CONDITION_TOKENS = frozenset({"animal_changed", "left"})

#: **The task settings** (the plan's Call 1; item T9 and the token design's §7): the most the balance
#: holds, and after how many trials in a row at or below zero the console warns.
#: Each is the console's box of a task declaring tokens (`task.token_settings`).
MAX_BALANCE = TOKENS_MAX_BALANCE
DEBT_WARN_TRIALS = TOKENS_DEBT_WARN_TRIALS
#: **The reward settings an outcome's or a condition's count is the default of** (the plan's Call 1):
#: `reward:tokens:gain:<key>` and `reward:tokens:loss:<key>`, each a whole number from 1.
GAIN_SETTING = "reward:tokens:gain:"
LOSS_SETTING = "reward:tokens:loss:"


@dataclass(frozen=True, slots=True)
class Row:
    """**One change of the bank** (§5): `kind` one of `KINDS`; `count`, signed, a gain or a hand give
    above 0, a loss, a hand take or the tokens lost below, and for `refused` the part not taken, of
    the sign asked; `reason`; `frame`, the frame it happened on, `None` between trials; `by`, the
    person, for a hand token; `spent` and `kept`, for an exchange (the plan's Task 16)."""

    kind: str
    count: int
    reason: str
    frame: int | None
    by: Actor | None
    spent: int = 0
    kept: int = 0

    def as_record(self) -> dict:
        """The row as a trial line's change (§10): its kind, count, reason and frame, who where a
        person made it, and, for an exchange, the tokens spent and kept."""
        held: dict = {"kind": self.kind, "count": self.count, "reason": self.reason,
                      "frame": self.frame}
        if self.by is not None:
            held["by"] = to_map_or_none(self.by)
        if self.kind == EXCHANGE:
            held["spent"], held["kept"] = self.spent, self.kept
        return held


def _whole(name: str, value: object, low: int) -> int:
    """A setting's value as a whole number from `low`: an `int`, or a float of one, as the wire
    carries 5 as 5.0 (`link._setting`); refused otherwise, naming the setting."""
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or value != value or value in (float("inf"), float("-inf"))
            or value != int(value) or int(value) < low):
        raise ValueError(f"setting {name!r} is {value!r}, and it is a whole number from {low}")
    return int(value)


def debt_sentence(animal: str, trials: int) -> str:
    """**The debt warning** (item T7): "<animal>'s token balance has been at or below zero for <N>
    trials"."""
    return (f"{animal}'s token balance has been at or below zero for {trials} "
            f"{'trial' if trials == 1 else 'trials'}")


class Bank:
    """**One run's token bank** (§5): `balance`, the exact count; `rows`, every change in order;
    `start`, the balance as the trial in flight (or the last) started. Built as the run starts, at
    zero, by the task's declaration (`tokens`) and the values in force (`settings`)."""

    def __init__(self, tokens: Tokens, settings: Mapping[str, object]) -> None:
        self.tokens = tokens
        self.balance = 0
        self.rows: list[Row] = []
        self.start = 0
        #: Where the trial in flight's changes begin in `rows` (`begin_trial`).
        self._from = 0
        #: Trials in a row that ended at or below zero, and whether this spell has been warned.
        self.at_or_below = 0
        self._warned = False
        self._ended = False
        #: **Held for a pay-out** (`hold`): the run has ended, and its tokens wait for a person's
        #: click, which spends them (`spend`), or are lost (`end_run`).
        self.held = False
        #: **Trials since the last exchange** (the console's; the plan's Task 18): counted as each
        #: trial's line is written (`end_trial`), 0 after a trial whose boundary exchanged
        #: (`spend`), from the run's start -- or, for a run that goes on after its process stopped,
        #: from its restart.
        self.since_exchange = 0
        self._exchanged = False
        self.settle(settings)

    def settle(self, settings: Mapping[str, object]) -> None:
        """**The numbers in force**, between trials: the maximum balance, the debt warning's trials,
        and each outcome's and condition's gain and loss, each its setting's value in `settings`
        where one is given, else the declaration's. A value not whole from 1 is refused, naming
        it, before the trial."""
        tokens = self.tokens
        self.max_balance = _whole(MAX_BALANCE, settings.get(MAX_BALANCE, tokens.max_balance), 1)
        self.debt_warn_trials = _whole(
            DEBT_WARN_TRIALS, settings.get(DEBT_WARN_TRIALS, tokens.debt_warn_trials), 1)
        self.gain = {key: _whole(GAIN_SETTING + key, settings.get(GAIN_SETTING + key, count), 1)
                     for key, count in tokens.gain.items()}
        self.loss = {key: _whole(LOSS_SETTING + key, settings.get(LOSS_SETTING + key, count), 1)
                     for key, count in tokens.loss.items()}

    def begin_trial(self, settings: Mapping[str, object]) -> int:
        """**A trial starts, at its boundary**: the numbers in force read (`settle`), the balance kept
        as its start, and its changes counted from here (`trial_changes`). Returns the start."""
        self.settle(settings)
        self.start = self.balance
        self._from = len(self.rows)
        self._exchanged = False
        return self.start

    def change(self, count: int, frame: int | None, reason: str, by: Actor | None = None) -> int:
        """**Gain (`count` above 0) or lose (below) tokens**, on `frame` (`None` between trials), for
        `reason`, by `by` for a person. A gain past the maximum balance takes the balance to it, a
        loss past zero where the task allows no debt takes it to zero, and the rest is a `refused`
        row. Returns the count taken."""
        if self._ended or self.held:
            raise RuntimeError(f"this run's token bank has ended, so {count} tokens for {reason!r} "
                               f"are kept by no bank")
        if isinstance(count, bool) or not isinstance(count, int):
            raise TypeError(f"a token count is a whole number, not {count!r}")
        if count == 0:
            return 0
        if count > 0:
            taken = min(count, max(self.max_balance - self.balance, 0))
        elif self.tokens.debt:
            taken = count
        else:
            taken = -min(-count, max(self.balance, 0))
        if taken:
            if by is None:
                kind = GAIN if taken > 0 else LOSS
            else:
                kind = HAND_GIVE if taken > 0 else HAND_TAKE
            self.rows.append(Row(kind, taken, reason, frame, by))
            self.balance += taken
        if taken != count:
            self.rows.append(Row(REFUSED, count - taken, reason, frame, by))
        return taken

    def spend(self, spent: int, frame: int | None, reason: str) -> Row:
        """**An exchange's row** (the token design's §6 and §10; the plan's Task 16): `spent` tokens,
        whole and from 1 to the balance, taken out for `reason` (what triggered it), on `frame`
        (`None` at a boundary), the row saying how many were spent and kept. Written by
        `exchange.exchange` before the reward it pays is commanded."""
        if self._ended:
            raise RuntimeError(f"this run's token bank has ended, so no exchange is made from it")
        if isinstance(spent, bool) or not isinstance(spent, int) or not 1 <= spent <= self.balance:
            raise ValueError(f"an exchange spends a whole number of tokens from 1 to the balance, "
                             f"{self.balance}, not {spent!r}")
        row = Row(EXCHANGE, -spent, reason, frame, None, spent=spent, kept=self.balance - spent)
        self.rows.append(row)
        self.balance -= spent
        self._exchanged = True
        self.since_exchange = 0
        return row

    def restore(self, balance: int) -> None:
        """**A run that goes on after its process stopped starts at `balance`** (the token design's
        §10, item T6; `resume.bank_carried`): read from its record, never zero, before its first
        trial. Not a change of the bank, so no row: the record it is read from holds them."""
        if self.rows or self._ended:
            raise RuntimeError("a bank's balance is restored only before its run's first change")
        if isinstance(balance, bool) or not isinstance(balance, int):
            raise TypeError(f"a token balance is a whole number, not {balance!r}")
        self.balance = self.start = balance

    def outcome(self, outcome: str | None, condition: str, frame: int, *, right: bool,
                wrong: bool) -> None:
        """**The task's rules, at the trial's end** (§7), on its last `frame`, each change with its
        key as the reason: the gain and the loss its outcome's value names; then its condition's
        (`condition:<name>`) **gain only on a trial its counting table counts right** (`right`) **and
        its loss only on one it counts wrong** (`wrong`; the PI's ruling R-C, 2026-12-21), so a
        trial the table owes or a break before the stimulus moves none; then those of an explicit
        `"<outcome>@condition:<name>"`, the task naming that outcome in that condition. **No
        condition's tokens on the kiosk's `animal_changed` or `left`** (`NO_CONDITION_TOKENS`). A
        trial that reached no outcome (a hang) gains and loses nothing."""
        if outcome is None:
            return
        self._apply(outcome, frame, True, True)
        if outcome in NO_CONDITION_TOKENS:
            return
        self._apply(CONDITION + condition, frame, right, wrong)
        self._apply(outcome + AT + CONDITION + condition, frame, True, True)

    def _apply(self, key: str, frame: int, gains: bool, loses: bool) -> None:
        """`key`'s gain, where `gains`, and its loss, where `loses`, as the rules declare them."""
        if gains and key in self.gain:
            self.change(self.gain[key], frame, key)
        if loses and key in self.loss:
            self.change(-self.loss[key], frame, key)

    def trial_changes(self) -> tuple[Row, ...]:
        """The trial's changes, in order: every row since its boundary (`begin_trial`)."""
        return tuple(self.rows[self._from:])

    def as_line(self) -> dict:
        """**The trial line's `tokens`** (§10): its start and end balances and its changes."""
        return {"start": self.start, "end": self.balance,
                "changes": [row.as_record() for row in self.trial_changes()]}

    def end_trial(self) -> bool:
        """**Count the trial toward a debt spell**, once its line is written: one more in a row at or
        below zero, or the spell over. True on the trial a spell reaches the debt warning's trials
        (`debt_warn_trials`, in force), once a spell (item T7). **And one more trial since the last
        exchange** (`since_exchange`), or none where this trial's boundary exchanged."""
        self.since_exchange = 0 if self._exchanged else self.since_exchange + 1
        if self.balance > 0:
            self.at_or_below, self._warned = 0, False
            return False
        self.at_or_below += 1
        if self._warned or self.at_or_below < self.debt_warn_trials:
            return False
        self._warned = True
        return True

    @property
    def debt_trials(self) -> int | None:
        """**The debt warning, while it stands** (item T7; the console's, the plan's Task 18): the
        trials in a row the balance has ended at or below zero, once the spell has been warned
        (`end_trial`); `None` otherwise."""
        return self.at_or_below if self._warned else None

    def debt_warning(self, animal: str) -> str:
        """The debt warning's sentence for `animal`, at the trials in force."""
        return debt_sentence(animal, self.debt_warn_trials)

    def hold(self) -> None:
        """**The run has ended with its tokens held for a pay-out** (the PI, 2026-12-20: "paying
        early should be explicitly clicked by the experimenter, not done auto"): no rule, `Token`
        or hand token changes it again, and the tokens wait for a person's *pay out held tokens*
        (`exchange.pay_out`, which spends them through `spend`) or are lost (`end_run`) when the
        next run starts or the session ends. Not a change of the bank, so no row."""
        if self._ended or self.held:
            raise RuntimeError("this run's token bank has already ended")
        self.held = True

    def end_run(self, why: str) -> Row | None:
        """**The run ends** (item T5): the tokens left are lost, a `lost_at_end` row of minus the
        balance with `why`, the run's stop, as its reason, and the balance zero; no fluid is paid for
        them. `None` where nothing is left. The bank takes no change after."""
        if self._ended:
            raise RuntimeError("this run's token bank has already ended")
        self._ended = True
        self.held = False
        if self.balance <= 0:
            return None
        row = Row(LOST_AT_END, -self.balance, why, None, None)
        self.rows.append(row)
        self.balance = 0
        return row


class HeldAfterRestart:
    """**Tokens a run held for a pay-out, restored after the process stopped between runs** (XC-823;
    the reward structure plan's Task 18; `resume.held_after`): the count its end row held, less any
    pay-out since, waiting as a held `Bank`'s do for a person's *pay out held tokens*
    (`exchange.pay_out`, through the exchange entries the end row recorded) or to be lost, a
    `tokens_lost` row, when the next run starts or the session closes (`taskd.Session._lose_held`).
    So earned tokens are never dropped unrecorded. What a held `Bank` gives those two: its
    `balance`, `held`, `spend` and `end_run`; it takes no other change."""

    def __init__(self, balance: int, *, killed: bool = False) -> None:
        if isinstance(balance, bool) or not isinstance(balance, int) or balance < 1:
            raise ValueError(f"tokens held are a whole number from 1, not {balance!r}")
        self.balance = balance
        self.held = True
        #: **Whether they were the bank of a run killed mid-run** (the final review's I-1;
        #: `resume.held_killed`): no end row recorded their exchange entries, so they are carried
        #: by a run that goes on from it, or lost, never paid out (XC-870).
        self.killed = killed
        self.rows: list[Row] = []
        self._ended = False

    def spend(self, spent: int, frame: int | None, reason: str) -> Row:
        """A pay-out's row, as `Bank.spend` writes one."""
        if self._ended:
            raise RuntimeError("these held tokens have already ended")
        if isinstance(spent, bool) or not isinstance(spent, int) or not 1 <= spent <= self.balance:
            raise ValueError(f"an exchange spends a whole number of tokens from 1 to the balance, "
                             f"{self.balance}, not {spent!r}")
        row = Row(EXCHANGE, -spent, reason, frame, None, spent=spent, kept=self.balance - spent)
        self.rows.append(row)
        self.balance -= spent
        return row

    def end_run(self, why: str) -> Row | None:
        """The tokens left are lost, as `Bank.end_run` loses them."""
        if self._ended:
            raise RuntimeError("these held tokens have already ended")
        self._ended = True
        self.held = False
        if self.balance <= 0:
            return None
        row = Row(LOST_AT_END, -self.balance, why, None, None)
        self.rows.append(row)
        self.balance = 0
        return row


# --- The row of tokens on the screen (the token design's §8; the plan's Task 18) ---------------

#: **The name the row of tokens is shown under** (`run.TokenShow`): one a task's stimulus may not
#: take (`check`'s `bad-tokens`), with a ':' no window or array object is named by.
TOKEN_ROW = "tokens:row"


@dataclass(frozen=True, slots=True)
class TokenRow(Appearance):
    """**The row of tokens the trial loop draws, never a task's** (the token design's §8: "the engine
    draws the count from the bank"): `n` tokens, each a `looks` (a `Disc` or a `Square`), `spacing`
    degrees of true visual angle apart, center to center -- **the first at the stimulus's own place,
    the rest rightward along its local horizontal** (`geometry.on_circle_deg`, as an `Array`'s ring
    is placed), so a token gained adds one at the right and none moves. Each token's place, and its
    size there, is computed at its own place on the screen, never from a mean pixels-per-degree (the
    PI, 2026-10-19): `screen` draws each as an item at its own position (`positions`)."""

    n: int = 0
    spacing: float = 1.0
    looks: Appearance = field(default_factory=Disc)

    def positions(self, at: "tuple[float, float]") -> "list[tuple[float, float]]":
        """Each token's center, in the per-axis degrees `at` is given in, for a row whose first
        token is at `at`."""
        return [on_circle_deg(at[0], at[1], self.spacing * index, 0.0) for index in range(self.n)]


def look_in_force(tokens: Tokens, values: Mapping[str, object]) -> TokenLook:
    """**The row's look for one trial** (the controller's ruling F18): each of its console settings
    (`task.TOKENS_LOOK`) in `values` where they give one, else the declaration's; the place, where
    either of its two settings is given, as `Polar(eccentricity, direction)`. Between trials."""
    look = tokens.look
    at = look.at
    if TOKENS_LOOK_ECCENTRICITY in values or TOKENS_LOOK_DIRECTION in values:
        if isinstance(at, Polar):
            eccentricity, direction = at.eccentricity, at.direction
        else:
            from wl_xcon.geometry import polar_of_deg

            eccentricity, direction = polar_of_deg(float(at[0]), float(at[1]))
        at = Polar(float(values.get(TOKENS_LOOK_ECCENTRICITY, eccentricity)),
                   float(values.get(TOKENS_LOOK_DIRECTION, direction)))
    return TokenLook(shape=str(values.get(TOKENS_LOOK_SHAPE, look.shape)), color=look.color, at=at,
                     size_deg=float(values.get(TOKENS_LOOK_SIZE, look.size_deg)),
                     spacing_deg=float(values.get(TOKENS_LOOK_SPACING, look.spacing_deg)))


def row(look: TokenLook, most: int) -> "tuple[Stimulus, ...]":
    """**One stimulus for each count the row can show, 0 to `most`** (the plan's Task 18; Call 8):
    built between trials, so a frame picks the one for the bank's balance, at or above 0, by index,
    and builds nothing. The stimulus for 0 draws no token."""
    shape = Disc if look.shape == "disc" else Square
    token = shape(size=look.size_deg, color=look.color)
    return tuple(Stimulus(TOKEN_ROW, at=look.at,
                          looks=TokenRow(n=count, spacing=look.spacing_deg, looks=token))
                 for count in range(most + 1))
