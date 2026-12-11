"""Looting: read storages, search for a base with enough loot, attack, come home."""

import logging
import re
import time

from .. import config
from ..core import vision
from ..core.context import BotError
from ..core.control import control
from ..states import go_home
from . import attack, clan, storage

log = logging.getLogger("bot")


def watched(settings):
    w = settings["loot"]["watch"]
    return [r for r in config.RESOURCES if w.get(r)] or ["elixir"]


def home_resources(bot, account=None):
    """Current gold/elixir/dark on the home screen (None where unreadable). With an account,
    also refreshes its measured storage capacity from the resource bars."""
    frame = bot.shot()
    res = {r: bot.read_number(f"home.{r}", frame=frame) for r in config.RESOURCES}
    if account is not None:
        storage.update_capacity(account, frame, res)
    return res


def fullness(bot, account, res):
    """{resource: (value, full_at, is_full)} for the watched resources."""
    out = {}
    for r in watched(bot.settings):
        cap = config.full_at(bot.settings, account, r)
        v = res.get(r)
        out[r] = (v, cap, bool(cap and v is not None and v >= cap))
    return out


def is_full(bot, account, res):
    f = fullness(bot, account, res)
    flags = [full for _, _, full in f.values()]
    rule = bot.settings["loot"]["full_rule"]
    return (all(flags) if rule == "all" else any(flags)), f


def min_loot(settings, account=None):
    """The loot a base needs: by the attacking account's Town Hall ("Base choice per Town Hall",
    like completeid.py: more for a higher Town Hall), else the same minimum for all."""
    lo = settings["loot"]
    table = lo.get("min_loot_th") or {}
    th = str((account or {}).get("th") or "")
    if lo.get("min_loot_mode", "th") == "th" and th in table:
        return table[th]
    return lo["min_loot"]


def loot_is_good(settings, loot, account=None):
    """Is the scouted base worth attacking?"""
    mins = min_loot(settings, account)
    checks = [(loot.get(r) or 0) >= mins.get(r, 0) for r in watched(settings) if mins.get(r, 0) > 0]
    if not checks:
        return True
    return all(checks) if settings["loot"]["min_loot_rule"] == "all" else any(checks)


SEARCH_GOLD = 5_000       # less gold than this: no search (Find a Match / Next cost gold; never gems)


class NoGold(BotError):
    """Too little gold to search for a base."""


def collect_gold(bot):
    """Tap the full gold collectors' bubbles (and the elixir / dark ones) on the village (zoomed out:
    the bubbles' pictures are taken that way)."""
    bot.device.zoom_out()
    control.sleep(0.5)
    f = bot.shot()
    full = (0, 0, f.shape[1], f.shape[0])
    tapped = 0
    for key in ("village/bubble_gold", "village/bubble_elixir", "village/bubble_dark"):
        if vision.templates.has(key):
            for m in vision.find_all(f, key, region=full)[:2]:
                bot.tap_match(m, jitter=2)
                bot.sleep(0.5)
                tapped += 1
    return tapped


def start_search(bot):
    if not go_home(bot):
        raise BotError("Not on the home village")
    gold = bot.read_number("home.gold")
    if gold is not None and gold < SEARCH_GOLD:
        if collect_gold(bot):
            bot.sleep(1.0)
            gold = bot.read_number("home.gold")
        if gold is not None and gold < SEARCH_GOLD:
            raise NoGold(f"only {gold:,} gold: not enough to search a base")
    if bot.settings["loot"].get("zoom_out", True):
        bot.device.zoom_out()
        control.sleep(0.3)
    bot.tap_point("home.attack")
    if not bot.tap_template("attack_menu/find_match", timeout=8, after=1.0):
        raise BotError("Attack menu did not open")
    if not bot.tap_template("army/attack_button", timeout=8, after=0.5):
        bot.save_error("no-army-attack")
        raise BotError("Army 'Attack!' button not found (army not ready?)")


SCOUT_VALUE_WIDTH = 150
SCOUT_OCR_MIN_CONFIDENCE = 0.75


def _read_scout_number(frame, region):
    """Read the loot digits without the adjacent temporary-boost icon or multiplier."""
    x, y, width, height = region
    number_region = (x, y, min(width, SCOUT_VALUE_WIDTH), height)
    value = vision.digits.read(frame, number_region)
    if value is not None:
        return value

    text, confidence = vision.text_reader.read_line(frame, number_region)
    if confidence < SCOUT_OCR_MIN_CONFIDENCE:
        return None
    text = re.sub(r"[\W_]*\d+\s*x\s*$", "", text.strip(), flags=re.IGNORECASE)
    digits = re.sub(r"\D", "", text)
    return int(digits) if digits else None


def stable_loot(bot, max_wait=2.0):
    """The scouted loot, read until two reads 0.25 s apart agree: the numbers count up for a
    moment when a base appears, so a single early read could be too low. OCR fallback reads only
    the number, excluding the temporary loot-boost icon and its multiplier."""
    end = time.monotonic() + max_wait
    prev = None
    while True:
        frame = bot.shot()
        loot = {r: _read_scout_number(frame, bot.layout.region(f"scout.{r}")) for r in config.RESOURCES}
        if prev is not None and loot == prev and loot.get("gold") is not None:
            return loot
        if time.monotonic() > end:
            # Still changing or unreadable: one last careful read, including the OCR fallback.
            frame = bot.shot()
            return {r: _read_scout_number(frame, bot.layout.region(f"scout.{r}"))
                    for r in config.RESOURCES}
        prev = loot
        control.sleep(0.25)


def search(bot, account=None):
    """Press Next until a base meets the loot minimum. Returns the loot dict or None."""
    max_searches = bot.settings["loot"]["max_searches"]
    for n in range(1, max_searches + 1):
        key, _ = bot.wait_any(["scout/next", "scout/end_battle"], timeout=30)
        if key == "scout/end_battle" and not bot.wait("scout/next", timeout=4):
            # a base is shown but no Next: the gold for the next search is not there -> attack this one
            loot = stable_loot(bot)
            log.info("Search %d: %s -> attack (no gold left for Next)", n, _fmt(loot))
            return loot
        if key is None:
            bot.save_error("no-scout")
            raise BotError("Scouting screen did not appear")
        loot = stable_loot(bot)
        bot.stats["searches"] += 1
        bot.status(action=f"Searching #{n}", loot=loot)
        if loot_is_good(bot.settings, loot, account):
            log.info("Search %d: %s -> attack", n, _fmt(loot))
            return loot
        log.debug("Search %d: %s -> next", n, _fmt(loot))
        bot.tap_point("scout.next")
        control.sleep(0.5)
    log.info("No base found in %d searches", max_searches)
    return None


def attack_once(bot, account=None, resources_before=None):
    """One full attack from the home village back to the home village.
    Returns the scouted loot, or None if no good base was found."""
    start_search(bot)
    loot = search(bot, account)
    if loot is None:
        go_home(bot)
        return None
    plan = attack.get_plan(bot.settings["loot"]["attack_plan"])
    bot.status(action="Attacking")
    started = time.monotonic()
    attack.deploy(bot, plan)
    started = getattr(bot, "deploy_started", None) or started    # from the first unit (deploying counts)
    attack.finish_battle(bot, bot.settings["loot"]["battle_seconds"], started)
    bot.stats["attacks"] += 1
    if not go_home(bot, timeout=90):          # results -> reward chest -> home
        raise BotError("Did not get home after the battle")
    after = home_resources(bot, account)
    changes = _record_resource_change(bot, resources_before or {}, after)
    if changes:
        log.info("%s: attack net resource change: %s", account["name"] if account else "Current account",
                 _fmt(changes))
    return loot


def _record_resource_change(bot, before, after):
    """Accumulate measurable home-storage changes for completed attacks."""
    changes = {}
    totals = bot.stats["loot"]
    for resource in config.RESOURCES:
        start, end = before.get(resource), after.get(resource)
        if start is None or end is None:
            continue
        change = end - start
        totals[resource] += change
        changes[resource] = change
    return changes


def loot_until_full(bot, account, keep_going=False, between=None, max_attacks=None, check_army=True,
                    on_resources=None):
    """Attack until the account's watched storages are full.
    Returns "full", "limit" (max attacks reached), "stuck", "no_army" (no E-Dragon + Clone army) or
    "no_gold" (too little gold to search, even after collecting it).
    keep_going ("Loot current"): attack on even when full, until the attack limit or Stop.
    between(): called before each attack (the flow may visit another account's builders).
    check_army=False skips army validation and saved-recipe selection.
    on_resources(res): called after reading home resources; return True to reread them before continuing."""
    s = bot.settings["loot"]
    limit = s["max_attacks_per_account"] if max_attacks is None else max_attacks
    attacks = 0
    stuck = 0
    before = None
    while True:
        control.checkpoint()
        if not go_home(bot):
            raise BotError("Not on the home village")
        res = home_resources(bot, account)
        full, detail = is_full(bot, account, res)
        bot.status(account=account["name"], resources=res, fullness=detail)
        log.info("%s: %s", account["name"], _fmt_full(detail))
        if on_resources is not None and on_resources(res):
            before = None
            continue
        if full and not keep_going:
            return "full"
        if limit and attacks >= limit:
            return "limit"
        if before is not None and not keep_going:
            grew = any((res.get(r) or 0) > (before.get(r) or 0) for r in watched(bot.settings))
            stuck = 0 if grew else stuck + 1
            if stuck >= s.get("stuck_attacks", 2):
                log.info("%s: storages stopped growing -> treating as full", account["name"])
                return "stuck"
        before = res
        if between is not None and between():
            before = None                            # been away: the storages are read afresh
            continue
        if check_army and not ensure_army(bot, account):  # only now: the account really is going to attack
            return "no_army"
        try:
            if attack_once(bot, account, resources_before=res) is not None:
                attacks += 1
        except NoGold as e:
            log.warning("%s: %s - not looted now", account["name"], e)
            return "no_gold"


UNIT_NAMES = {"edrag": "E-Dragon", "clone": "Clone"}


def ensure_army(bot, account):
    """Before the first attack of a visit: the army must have the units you require (Attack settings,
    default E-Dragon + Clone). The army trained now is kept if it has them; else your recipe ("loot"),
    the recipe that worked on this account before, then every other saved recipe is tried, and the
    one that works is remembered for this account. Returns False if no army of the account has them:
    then it does not attack with a wrong army."""
    s = bot.settings["loot"]
    check = list(s.get("army_must_have", ["edrag", "clone"]) or [])
    name = s.get("army_recipe") or ""
    if account.get("_army_checked") is not None:
        return account["_army_checked"]
    if not check:                                       # nothing required: just use the recipe, if one is named
        if name:
            clan.use_recipe(bot, name)
        account["_army_checked"] = True
        return True
    want = " + ".join(UNIT_NAMES.get(u, u) for u in check)
    ok, used, seen = clan.army_with(bot, check, preferred=(name, account.get("army_recipe")))
    account["_army_checked"] = ok
    if ok:
        if used:
            log.info("%s: army set to recipe '%s' (%s)", account["name"], used, want)
            if used != account.get("army_recipe"):
                account["army_recipe"] = used               # this account's recipe: tried first next time
                config.save_accounts(bot.accounts)
        else:
            log.info("%s: the army is already %s", account["name"], want)
        return True
    log.warning("%s: no army with %s - none of its saved recipes (%s) has them. Save one in the game "
                "(e.g. named '%s'); no attacks on this account meanwhile.", account["name"], want,
                ", ".join(seen) or "none", name or "loot")
    bot.save_error("no-army")
    return False


def _fmt(d):
    return ", ".join(f"{k} {v:,}" if v is not None else f"{k} ?" for k, v in d.items())


def _fmt_full(detail):
    parts = []
    for r, (v, cap, full) in detail.items():
        vs = f"{v:,}" if v is not None else "?"
        cs = f"{cap:,}" if cap else "no limit set"
        parts.append(f"{r} {vs} / {cs}{' FULL' if full else ''}")
    return "; ".join(parts)
