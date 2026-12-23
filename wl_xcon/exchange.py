"""**The token exchange: tokens into fluid, through the trial's size table** (XC-289; the token economy
design's §5, §6 and §10, its welfare items T1 and T3, approved by the PI 2026-12-19; the reward
structure plan's Task 16).

**Welfare-critical, to be listed whole** (the plan's Task 20): it is how tokens reach fluid. Kept
small; everything it pays is the table's (`sizes.Table.exchange`, item T2), charged by the rig as any
reward is (`welfare.Rig.exchange`, `welfare.Welfare.deliver`; a kiosk lane's through
`kiosk.Kiosk.charge`), so an exchange is held to its size's maximum and the animal's limits by the
same code a reward is, and never goes around it.

- **What one exchange does** (`exchange`, item T1): at a balance of 0 or below, nothing, and no row.
  Otherwise the table's entry for the balance -- a balance it holds no entry for is refused
  (`Exceeded`) with nothing spent or charged -- then **the bank's `exchange` row first** (the tokens
  spent and kept), and the caller's durable record of it (`written`: in a session, a synced
  `controls.jsonl` row; the controller's ruling F8), **then the reward commanded**. So a stop
  between them leaves the tokens spent and the reward charged at most once, never paid again; a
  resume charges a row whose trial has no line as given (the token design's §10;
  `resume.bank_carried`).
- **When the loop exchanges** (`due`, `at_boundary`, item T3): after every N completed trials of the
  run, counted by the task's counting table (`EveryN`, its N the reward setting
  `reward:tokens:every`), and after a block's last trial (`EndOfBlock`); at the boundary after that
  trial, before its line is written, so the line's `rewards` and `fluid_ml` hold it once, `why`
  `"exchange"`. One exchange a boundary, its reason naming every trigger met. The next trial waits
  for the pour (`taskd.Session._await_pour`, at the next boundary). `FullRow` and `CashOut`, in a
  trial, are the Rust engine's (the plan's Call 5): refused at load on the Python loop.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from wl_xcon.bounds import Exceeded
from wl_xcon.task import EndOfBlock, EveryN

if TYPE_CHECKING:
    from wl_xcon.sizes import Entry, Table
    from wl_xcon.tokens import Bank, Row

#: **The every-N count's reward setting** (the plan's Call 1), as `sizes.EVERY` names it.
EVERY = "reward:tokens:every"
#: **An exchange row's reason, by its trigger** (the token design's §10).
EVERY_N = "every {n} trials"
END_OF_BLOCK = "end of block"


def exchange(bank: Bank, rig: Any, table: Table, frame: int | None, *, reason: str = "exchange",
             written: Callable[[Row, Entry], None] | None = None) -> Entry | None:
    """**Exchange the bank's balance** (item T1): `None` at a balance of 0 or below, nothing written.
    Otherwise `table`'s exchange entry for the balance (`Exceeded` where it holds none, or where it
    pays nothing -- the final review's M-8 -- nothing spent or charged), the bank's row spending the entry's tokens on `frame` for `reason`, `written` given
    the row and the entry to record it durably, and only then the reward, through `rig.exchange`
    (`welfare.Rig.exchange`, a kiosk lane's `kiosk._Charged.exchange`). Returns the entry paid."""
    balance = bank.balance
    if balance <= 0:
        return None
    entry = table.exchange.get(balance)
    if entry is None:
        raise Exceeded(f"a balance of {balance} tokens has no exchange entry in this trial's table, "
                       f"so nothing is exchanged; nothing was spent, charged or given")
    if not entry.ml > 0.0:
        # **Never tokens for nothing** (the final review's M-8): a size of 0 mL, or a per-token
        # amount that rounds down to no whole dose.
        raise Exceeded(f"a balance of {balance} tokens exchanges for {entry.size}, which pays "
                       f"nothing ({entry.ml:g} mL"
                       + ("" if entry.doses is None else f", {entry.doses} doses")
                       + "), so nothing is exchanged; nothing was spent, charged or given")
    row = bank.spend(entry.spent, frame, reason)
    if written is not None:
        written(row, entry)
    return rig.exchange(balance)


#: **A pay-out's reason** (`pay_out`): who clicked it.
PAID_OUT = "paid out by {by}"


def pay_out(bank: Bank, rig: Any, bounds: Any, by: object, *,
            written: Callable[[Row, Entry], None] | None = None) -> Entry:
    """**A person's pay-out of the bank's balance** (the PI, 2026-12-20): refused (`Exceeded`, nothing
    spent, charged or given) at a balance of 0 or below, with no table in force on the rig
    (`rig.table`, the last trial's after a run), with no exchange entry for the balance, or with an
    entry past its size's maximum (`bounds.check_amount`, the animal's limit); otherwise one
    exchange (`exchange`) for the reason `PAID_OUT`, its row written first, then the reward. Returns
    the entry paid."""
    balance = bank.balance
    if balance <= 0:
        raise Exceeded(f"a pay-out exchanges the tokens held, and the balance is {balance}, so "
                       f"there is nothing to pay; nothing was spent, charged or given")
    table = rig.table
    entry = None if table is None else table.exchange.get(balance)
    if entry is None:
        raise Exceeded(f"a balance of {balance} tokens has no exchange entry in the last trial's "
                       f"table, so nothing is paid out; nothing was spent, charged or given")
    bounds.check_amount(entry.size, entry.ml)
    return exchange(bank, rig, table, None, reason=PAID_OUT.format(by=by), written=written)


def due(triggers: tuple, settings: Mapping[str, object], completed: int, counted: bool,
        block_ended: bool) -> str | None:
    """**Whether this boundary exchanges, and why** (item T3): every N completed trials -- `counted`,
    the trial just played counted toward its condition, the run's `completed`th, a multiple of N, N
    the setting `reward:tokens:every` in `settings` or the trigger's own -- and the end of a block
    (`block_ended`). The reason, both joined where both are met, or `None`."""
    said = []
    for trigger in triggers:
        if isinstance(trigger, EveryN) and counted:
            n = int(settings.get(EVERY, trigger.n))
            if n >= 1 and completed % n == 0:
                said.append(EVERY_N.format(n=n))
        elif isinstance(trigger, EndOfBlock) and block_ended:
            said.append(END_OF_BLOCK)
    return " and ".join(said) or None


def at_boundary(session: Any, trigger: str) -> Entry | None:
    """**The boundary's exchange** (item T3): the session's bank exchanged at the trial's table
    through its rig, for `trigger` (`due`), at no frame, its row written and synced by the session
    (`taskd.Session._exchange_row`) before the reward is commanded. Called by the session's loop after
    the triggering trial and before its line, so its line holds it."""
    return exchange(session.bank, session.rig, session.table, None, reason=trigger,
                    written=session._exchange_row)
